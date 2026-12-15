#!/usr/bin/env python3
"""Build the Colorado Creative Club.

Merges hand-curated events (data/curated.json) with live calendar feeds
(data/sources.json), keeps the Denver / Front Range ones, and writes:

  site/index.html           the web page (from web/page.html)
  site/events.json          data for the web page
  site/calendar.ics         the full subscribable calendar
  site/calendar-<cat>.ics   one feed per category
  site/feeds/*.ics          one feed for every mix of categories

Standard library only. Usage:
  python3 build.py [--site-url https://example.com/] [--offline]
"""
import argparse
import calendar
import datetime as dt
import html
import itertools
import json
import re
import shutil
import unicodedata
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
SITE = ROOT / "site"
CACHE = DATA / "cache"
TZ = "America/Denver"
DENVER = ZoneInfo(TZ)
NAME = "Colorado Creative Club"
SHORT_NAME = "Colorado Creative Club"
LONG_RUN_DAYS = 7  # all-day events longer than this show only on opening day in calendar feeds
ENTRY_PREFIX = "(CCC)* "  # put on every subscribed entry so it is clear which calendar it came from

CATEGORIES = {
    "ad": "Advertising & agencies",
    "design": "Design, UX & AI",
    "art": "Gallery openings & drawing nights",
    "film": "Film, photo & video",
    "music": "Music industry & production",
    "meetups": "Talks & meetups",
    "fests": "Festivals & big events",
}
REGIONS = {"denver": "Denver metro", "frontrange": "Boulder & up the Front Range"}
DAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


# ---------------------------------------------------------------- ICS reading

def unfold(text):
    return re.sub(r"\r?\n[ \t]", "", text).splitlines()


def unescape(value):
    value = value.replace("\\n", "\n").replace("\\N", "\n")
    return re.sub(r"\\([,;\\])", r"\1", value)


def strip_html(value):
    value = re.sub(r"<[^>]+>", " ", value)
    value = html.unescape(value)
    return re.sub(r"\s+", " ", value).strip()


def parse_ics_date(name_params, value):
    """Return (iso string, all_day bool). Times are kept as Denver local."""
    value = value.strip()
    if "VALUE=DATE" in name_params or re.fullmatch(r"\d{8}", value):
        d = dt.datetime.strptime(value[:8], "%Y%m%d").date()
        return d.isoformat(), True
    if value.endswith("Z"):
        t = dt.datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=dt.timezone.utc)
        return t.astimezone(DENVER).strftime("%Y-%m-%dT%H:%M"), False
    t = dt.datetime.strptime(value[:15], "%Y%m%dT%H%M%S")
    m = re.search(r"TZID=([^;:]+)", name_params, re.I)
    if m and m.group(1).strip('"') not in (TZ, "US/Mountain"):
        try:
            t = t.replace(tzinfo=ZoneInfo(m.group(1).strip('"'))).astimezone(DENVER)
        except Exception:
            pass
    return t.strftime("%Y-%m-%dT%H:%M"), False


def parse_ics(text):
    events, cur = [], None
    for line in unfold(text):
        if line == "BEGIN:VEVENT":
            cur = {}
        elif line == "END:VEVENT":
            if cur is not None:
                events.append(cur)
            cur = None
        elif cur is not None and ":" in line:
            key, value = line.split(":", 1)
            name = key.split(";")[0].upper()
            if name in ("DTSTART", "DTEND"):
                cur[name] = parse_ics_date(key, value)
            else:
                cur[name] = unescape(value)
    return events


def parse_squarespace(text, homepage):
    """Squarespace event pages give JSON at <page>?format=json. Turn the
    'upcoming' list into the same shape parse_ics returns."""
    data = json.loads(text)
    out = []
    for e in data.get("upcoming", []):
        def local(ms):
            return dt.datetime.fromtimestamp(ms / 1000, DENVER).strftime("%Y-%m-%dT%H:%M")
        loc = e.get("location") or {}
        where = ", ".join(x for x in (loc.get("addressTitle"), loc.get("addressLine1"), loc.get("addressLine2")) if x)
        out.append({
            "UID": e.get("id") or e.get("fullUrl"),
            "SUMMARY": html.unescape(e.get("title", "")),
            "DTSTART": (local(e["startDate"]), False),
            "DTEND": (local(e["endDate"]), False) if e.get("endDate") else None,
            "LOCATION": where,
            "URL": urllib.parse.urljoin(homepage, e.get("fullUrl", "")),
            "DESCRIPTION": e.get("excerpt") or "",
        })
    return [{k: v for k, v in e.items() if v is not None} for e in out]


def parse_docp(text, homepage, kinds):
    """Department of Creative Pursuits (departmentdenver.com). There's no feed,
    but the events page embeds every event record in a <script> blob as
    JavaScript object literals: {id:"…",title:"…",kind:"…",starts_at:"…",…}.
    `kinds` maps each event kind to a category; kinds not listed are skipped."""
    def field(rec, key):
        m = re.search(key + r':(?:"((?:[^"\\]|\\.)*)"|(!0|!1|null|-?\d+))', rec)
        if not m:
            return None
        if m.group(1) is not None:
            return json.loads('"' + m.group(1) + '"')
        return {"!0": True, "!1": False, "null": None}.get(m.group(2), m.group(2))

    def local(iso):
        return dt.datetime.fromisoformat(iso).astimezone(DENVER).strftime("%Y-%m-%dT%H:%M")

    starts = [m.start() for m in re.finditer(r'\{id:"[0-9a-f-]{36}",title:"', text)]
    seen, out = set(), []
    for a, b in zip(starts, starts[1:] + [len(text)]):
        rec = text[a:b]
        uid, kind = field(rec, "id"), (field(rec, "kind") or "").lower()
        if uid in seen or kind not in kinds or not field(rec, "starts_at"):
            continue
        seen.add(uid)
        if (field(rec, "is_public") is False or field(rec, "audience") != "public"
                or field(rec, "schedule_status") != "scheduled" or field(rec, "archived_at")):
            continue
        cents = field(rec, "price_cents")
        price = f"${int(cents) / 100:g}" if field(rec, "price_mode") != "free" and cents else "Free (RSVP)"
        if cents and field(rec, "members_free"):
            price += ", free for members"
        where = field(rec, "location") or "Department of Creative Pursuits"
        if where.rstrip(".") in ("Department of Creative Pursuits", "2150 Market St"):
            where = "Department of Creative Pursuits, 2150 Market St, Denver"
        out.append({
            "UID": uid,
            "SUMMARY": field(rec, "title"),
            "DTSTART": (local(field(rec, "starts_at")), False),
            "DTEND": (local(field(rec, "ends_at")), False) if field(rec, "ends_at") else None,
            "LOCATION": where,
            "URL": urllib.parse.urljoin(homepage, f"/events/{uid}"),
            "DESCRIPTION": f"{price}. " + (field(rec, "body") or ""),
            "CATEGORY": kinds[kind],
        })
    return [{k: v for k, v in e.items() if v is not None} for e in out]


MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def parse_listing(text, homepage, titles):
    """Pages that post the next date as plain text blocks, like tylertrepod.com/community:
        next meet-up / july 23 / 6-9pm / ratio beerworks / 2920 larimer
    `titles` maps each block heading to the event title. Only dates written on the
    page are used (nothing projected); the year is this year unless that is more
    than six months ago, then next year."""
    text = re.sub(r"(?s)<(script|style).*?</\1>", "", text)
    lines = [l.strip() for l in html.unescape(re.sub(r"<[^>]+>", "\n", text)).split("\n") if l.strip()]

    def tidy(x):
        small = {"of", "the", "and", "at", "on"}
        return " ".join(w if i and w in small else w[:1].upper() + w[1:] for i, w in enumerate(x.split()))

    def clock(h, m, ap):
        h = int(h) % 12 + (12 if ap == "pm" else 0)
        return f"{h:02d}:{m or '00'}"

    today = dt.date.today()
    out = []
    for i, line in enumerate(lines):
        heading = line.lower()
        if heading not in titles or i + 2 >= len(lines):
            continue
        d = re.match(r"([a-z]+)\.?\s+(\d{1,2})$", lines[i + 1].lower())
        t = re.match(r"(\d{1,2})(?::(\d\d))?\s*(am|pm)?\s*[-–]\s*(\d{1,2})(?::(\d\d))?\s*(am|pm)$",
                     lines[i + 2].lower())
        if not d or d.group(1)[:3] not in MONTHS or not t:
            continue
        day = dt.date(today.year, MONTHS[d.group(1)[:3]], int(d.group(2)))
        if day < today - dt.timedelta(days=183):
            day = day.replace(year=today.year + 1)
        end_ap = t.group(6)
        start_ap = t.group(3) or end_ap
        venue = [tidy(x) for x in lines[i + 3:i + 5] if not x.startswith("<")]
        out.append({
            "UID": f"{heading}-{day.isoformat()}",
            "SUMMARY": titles[heading],
            "DTSTART": (f"{day.isoformat()}T{clock(t.group(1), t.group(2), start_ap)}", False),
            "DTEND": (f"{day.isoformat()}T{clock(t.group(4), t.group(5), end_ap)}", False),
            "LOCATION": ", ".join(venue + ["Denver"]),
            "URL": homepage,
        })
    return out


def load_do303(source):
    """Do303 (do303.com, Denver's DoStuff listings) venue pages. Read the venue's
    event cards, keep titles matching source['keep'], then read each kept event's
    page for exact dates (schema.org Event data). A run over several days becomes
    one all-day event spanning those days."""
    keep = re.compile(source["keep"], re.I)
    cards = {}
    for page in range(1, source.get("pages", 3) + 1):
        text = fetch(source["url"] + (f"?page={page}" if page > 1 else ""))
        found = re.findall(r'href="\.\./events/([^"]+)" aria-label="([^"]*)"', text)
        for slug, title in found:
            if keep.search(html.unescape(title)):
                cards.setdefault(slug, html.unescape(title))
        if 'rel="next' not in text:
            break
    out = []
    for slug, title in cards.items():
        url = f"https://do303.com/events/{slug}"
        page = fetch(url)
        ev = None
        for m in re.finditer(r'(?s)<script type="application/ld\+json">(.*?)</script>', page):
            for node in json.loads(m.group(1)).get("@graph", []):
                if node.get("@type") == "Event":
                    ev = node
        if not ev or not ev.get("startDate"):
            continue
        start = dt.datetime.fromisoformat(ev["startDate"]).astimezone(DENVER)
        end = ev.get("endDate")
        loc = ev.get("location") if isinstance(ev.get("location"), dict) else {}
        addr = loc.get("address") if isinstance(loc.get("address"), dict) else {}
        where = source.get("venue") or ", ".join(
            x.strip(" ,") for x in (loc.get("name"), addr.get("streetAddress"), addr.get("addressLocality")) if x)
        if end and end[:10] > start.date().isoformat():
            # A run (Dec 10–13): show the span; showtimes vary by day.
            last = dt.date.fromisoformat(end[:10]) + dt.timedelta(days=1)
            dates = {"DTSTART": (start.date().isoformat(), True), "DTEND": (last.isoformat(), True)}
            note = "Limited run; showtimes vary by day, see the theater's schedule."
        else:
            dates = {"DTSTART": (start.strftime("%Y-%m-%dT%H:%M"), False)}
            note = ""
        out.append({"UID": slug, "SUMMARY": title, **dates, "LOCATION": where,
                    "URL": source.get("ticketsUrl") or url, "DESCRIPTION": note})
    return out


def load_seeker(source):
    """Seeker.io calendars (Visit Denver's events page is one). Reads the public
    search API one category at a time, up to each category's page limit, and
    keeps only one-off events whose titles match source['keep'] and not
    source['drop']. Repeating listings (daily exhibition entries) are skipped."""
    keep, drop = re.compile(source["keep"], re.I), re.compile(source["drop"], re.I)
    base = f"https://api.seeker.io/calendars/{source['calendar']}/events/search"
    seen, out = set(), []
    for cat_id, conf in source["categories"].items():
        max_pages = conf["pages"]
        rule = json.dumps({"match": "and", "rules": [{"field": "category", "value": int(cat_id), "operator": "is"}]},
                          separators=(",", ":"))
        for page in range(max_pages):
            data = json.loads(fetch(f"{base}?offset={page * 50}&limit=50&filter={urllib.parse.quote(rule)}"))
            for e in data.get("items", []):
                title = html.unescape(e.get("name", "")).strip()
                if (e["uuid"] in seen or e.get("recurring") or e.get("eventstatus") != "scheduled"
                        or not keep.search(title) or drop.search(title)):
                    continue
                seen.add(e["uuid"])
                loc = ((e.get("place") or {}).get("location") or {})
                name, addr = (e.get("place") or {}).get("name") or "", loc.get("address") or ""
                if addr and addr.split(",")[0].lower() in name.lower():
                    addr = ""
                where = ", ".join(x for x in (name, addr, loc.get("city")) if x)
                if e.get("allday") or not e.get("starttime"):
                    start = (e["startdate"], True)
                    last = e.get("enddate") or e["startdate"]
                    end = ((dt.date.fromisoformat(last) + dt.timedelta(days=1)).isoformat(), True)
                else:
                    start = (f"{e['startdate']}T{e['starttime'][:5]}", False)
                    end = ((f"{e.get('enddate') or e['startdate']}T{e['endtime'][:5]}", False)
                           if e.get("endtime") else None)
                out.append({"UID": e["uuid"], "SUMMARY": title, "DTSTART": start, "DTEND": end,
                            "LOCATION": where, "URL": e.get("eventurl") or source["homepage"],
                            "DESCRIPTION": strip_html(e.get("description") or ""),
                            # "Film & Literature" also holds author talks: file those as talks.
                            "CATEGORY": conf["category"] if conf["category"] != "film" or re.search(
                                r"film|screening|cinema|movie|shorts?\b", title, re.I) else "meetups"})
            if len(data.get("items", [])) < 50:
                break
    return [{k: v for k, v in e.items() if v is not None} for e in out]


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (ColoradoCreativeClub/1.0)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def guess_category(title, default):
    t = title.lower()
    if re.search(r"festival|arts week|art market|craft market", t):
        return "fests"
    if re.search(r"figure drawing|drawing club|drink ?& ?draw|sketch", t):
        return "art"
    if default:
        return default
    if re.search(r"opening|reception|exhibition|gallery|first friday|art walk|mural", t):
        return "art"
    if re.search(r"film|screening|cinema|movie|photo", t):
        return "film"
    return "meetups"


def region_for(loc, source, places):
    if source.get("region", "auto") != "auto":
        return source["region"]
    low = loc.lower()
    if any(p.lower() in low for p in places["frontrange"]):
        return "frontrange"
    if any(p.lower() in low for p in places["denver"]):
        return "denver"
    return source.get("regionFallback")  # None = skip (online, or out of the area)


def load_feed(source, offline, today, horizon, places):
    cache_file = CACHE / f"{source['id']}.json"
    kind = source.get("type", "ics")
    if offline:
        raw = json.loads(cache_file.read_text()) if cache_file.exists() else []
        print(f"  {source['id']}: using cache ({len(raw)} events)")
    else:
        try:
            text = fetch(source["url"])
            if kind == "seeker":
                raw = load_seeker(source)
            elif kind == "do303":
                raw = load_do303(source)
            elif kind == "squarespace":
                raw = parse_squarespace(text, source["homepage"])
            elif kind == "listing":
                raw = parse_listing(text, source["homepage"], source["titles"])
            elif kind == "docp":
                raw = parse_docp(text, source["homepage"], source["kinds"])
            else:
                raw = parse_ics(text)
            CACHE.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(json.dumps(raw, indent=1, ensure_ascii=False))
            print(f"  {source['id']}: fetched {len(raw)} events")
        except Exception as exc:  # network trouble: fall back to the last good copy
            print(f"  {source['id']}: fetch failed ({exc}); using cache", file=sys.stderr)
            raw = json.loads(cache_file.read_text()) if cache_file.exists() else []

    out = []
    max_days = source.get("maxDays", 4)
    for e in raw:
        if "DTSTART" not in e or "SUMMARY" not in e:
            continue
        if e.get("STATUS", "").upper() == "CANCELLED":
            continue
        loc = e.get("LOCATION", "").replace("\\,", ",")
        title = e["SUMMARY"].strip()
        if re.search(r"\bcancell?ed\b|\bpostponed\b", title, re.I):
            continue
        if source.get("dropTitles") and re.search(source["dropTitles"], title, re.I):
            continue
        if source.get("requireKeywords") and not re.search(source["requireKeywords"], title, re.I):
            continue
        if source.get("requireLocation") and not re.search(source["requireLocation"], loc, re.I):
            continue
        loc = loc or source.get("defaultLocation", "")
        region = region_for(loc, source, places)
        if not region:
            continue
        start, all_day = e["DTSTART"]
        end = None
        if e.get("DTEND"):
            end, _ = e["DTEND"]
            if all_day:  # ICS all-day end is exclusive; store inclusive
                end = (dt.date.fromisoformat(end) - dt.timedelta(days=1)).isoformat()
                if end <= start:
                    end = None
        # Long exhibition runs would sit at the top of the list for weeks.
        # Openings and receptions are posted as their own events.
        if end and (dt.date.fromisoformat(end[:10]) - dt.date.fromisoformat(start[:10])).days > max_days:
            continue
        # Keep a multi-day run that is still going (started before today).
        if (end or start)[:10] < today.isoformat() or start[:10] > horizon.isoformat():
            continue
        desc = strip_html(e.get("DESCRIPTION", ""))
        desc = re.sub(r"https?://\S+", "", desc).strip()
        if len(desc) > 320:
            desc = desc[:317].rsplit(" ", 1)[0] + "…"
        out.append({
            "id": f"{source['id']}-{re.sub(r'[^a-z0-9]+', '-', (e.get('UID') or title).lower())[:60]}",
            "title": title,
            "start": start,
            "end": end,
            "allDay": all_day,
            "category": guess_category(title, e.get("CATEGORY") or source.get("category")),
            "region": region,
            "status": "confirmed",
            "location": re.sub(r",\s*(United States|USA)$", "", loc).strip(),
            "url": e.get("URL") or source.get("homepage"),
            "description": desc,
            "source": source["name"],
            "feedId": source["id"],
        })
    return out


# ------------------------------------------------------------- curated + rules

def nth_weekday(year, month, n, weekday):
    """n = 1..5 for 1st..5th, -1 for last. None if that month has no such day."""
    days = [d for d in calendar.Calendar().itermonthdates(year, month)
            if d.month == month and d.weekday() == weekday]
    if n == -1:
        return days[-1]
    return days[n - 1] if n <= len(days) else None


def expand_recurring(rec, today, horizon):
    """Rules: [{"months": [1..12], "nth": 1, "weekday": "fri", "time": "18:00"}].
    'skip' lists dates to leave out (holidays the organizer skips)."""
    out = []
    y, m = today.year, today.month
    skip = set(rec.get("skip", []))
    while True:
        if dt.date(y, m, 1) > horizon:
            break
        for rule in (r for r in rec["rules"] if m in r["months"]):
            d = nth_weekday(y, m, rule["nth"], DAYS[rule["weekday"]])
            if d and today <= d <= horizon and d.isoformat() not in skip:
                out.append(recurring_event(rec, d, rule))
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def recurring_event(rec, d, rule):
    start = f"{d.isoformat()}T{rule['time']}"
    end_t = dt.datetime.fromisoformat(start) + dt.timedelta(minutes=rec.get("durationMin", 120))
    note = rec.get("holidayNote", {}).get(d.isoformat())
    return {
        "id": f"{rec['id']}-{d.isoformat()}",
        "title": rec["title"],
        "start": start,
        "end": end_t.strftime("%Y-%m-%dT%H:%M"),
        "allDay": False,
        "category": rec["category"],
        "region": rec.get("region", "denver"),
        "status": rec.get("status", "recurring"),
        "location": rec["location"],
        "url": rec.get("url"),
        "description": (note + " " if note else "") + rec["description"],
        "source": "Curated",
        "replacedBy": rec.get("replacedBy"),
    }


def load_curated(curated, today, horizon):
    out = []
    for e in curated["events"]:
        all_day = "T" not in e["start"]
        if (e.get("end") or e["start"])[:10] < today.isoformat():
            continue
        if e["start"][:10] > horizon.isoformat():
            continue
        # A bare date usually means "time not known yet", not "all day".
        tba = all_day and not e.get("end") and not e.get("allDay")
        out.append({**{"end": None, "region": "denver"}, **e, "allDay": all_day, "timeTBA": tba, "source": "Curated"})
    # A one-off with the same title replaces that month's repeat,
    # even if the real date moved a day or two.
    taken = {(e["title"], e["start"][:7]) for e in out}
    for rec in curated.get("recurring", []):
        out.extend(e for e in expand_recurring(rec, today, horizon)
                   if (e["title"], e["start"][:7]) not in taken)
    return out


STOP = {"with", "from", "that", "this", "opening", "reception", "event", "denver", "night", "presents",
        "first", "friday", "fridays", "third", "monthly", "art", "arts"}


def words(title):
    t = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    return {w for w in re.findall(r"[a-z]+", t) if len(w) >= 4 and w not in STOP}


def same_event(a, b):
    if a["start"][:10] != b["start"][:10]:
        return False
    if not (a["allDay"] or b["allDay"] or a["start"] == b["start"]):
        return False
    if a["region"] != b["region"]:
        return False
    wa, wb = words(a["title"]), words(b["title"])
    venue = lambda e: re.sub(r"[^a-z]", "", (e.get("location") or "").lower())[:12]
    same_venue = bool(venue(a)) and venue(a) == venue(b)
    return wa == wb or len(wa & wb) >= 2 or (same_venue and len(wa & wb) >= 1)


# ---------------------------------------------------------------- ICS writing

VTIMEZONE = """BEGIN:VTIMEZONE
TZID:America/Denver
BEGIN:DAYLIGHT
TZOFFSETFROM:-0700
TZOFFSETTO:-0600
TZNAME:MDT
DTSTART:19700308T020000
RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=2SU
END:DAYLIGHT
BEGIN:STANDARD
TZOFFSETFROM:-0600
TZOFFSETTO:-0700
TZNAME:MST
DTSTART:19701101T020000
RRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=1SU
END:STANDARD
END:VTIMEZONE"""


def esc(text):
    return (text or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def fold(line):
    raw = line.encode("utf-8")
    if len(raw) <= 75:
        return line
    parts, chunk = [], b""
    for ch in line:
        b = ch.encode("utf-8")
        if len(chunk) + len(b) > (75 if not parts else 74):
            parts.append(chunk.decode("utf-8"))
            chunk = b""
        chunk += b
    parts.append(chunk.decode("utf-8"))
    return "\r\n ".join(parts)


def write_ics(path, events, name, stamp):
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0",
        f"PRODID:-//{NAME}//EN",
        "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
        f"X-WR-CALNAME:{esc(name)}",
        "X-WR-CALDESC:Design\\, advertising\\, art\\, film and photo events around Denver",
        f"X-WR-TIMEZONE:{TZ}",
        "REFRESH-INTERVAL;VALUE=DURATION:PT12H",
        "X-PUBLISHED-TTL:PT12H",
    ]
    lines += VTIMEZONE.splitlines()
    for e in events:
        title = e["title"]
        desc = e.get("description") or ""
        if e.get("timeTBA"):
            desc = "Start time not announced yet. " + desc
        if e["status"] == "expected":
            desc = "Date not announced yet. Estimated from past years. " + desc
        if e["allDay"] and e.get("end"):
            # A month-long festival would otherwise paint a bar across every day.
            # Show it once, on opening day, and say how long it runs.
            a, b = dt.date.fromisoformat(e["start"]), dt.date.fromisoformat(e["end"])
            if (b - a).days + 1 > LONG_RUN_DAYS:
                runs = f"{a:%b} {a.day}–{b.day}" if a.month == b.month else f"{a:%b} {a.day} – {b:%b} {b.day}"
                title = f"{title} opens (runs {runs})"
                desc = f"Runs {runs}. Listed once, on opening day. " + desc
        if e["status"] == "expected":
            title += " (expected date)"
        if e.get("url"):
            desc += f"\n\nMore info: {e['url']}"
        lines += ["BEGIN:VEVENT", f"UID:{e['id']}@milehighcreative", f"DTSTAMP:{stamp}"]
        if e["allDay"]:
            s = dt.date.fromisoformat(e["start"])
            last = dt.date.fromisoformat(e["end"]) if e.get("end") else s
            if (last - s).days + 1 > LONG_RUN_DAYS:
                last = s
            lines += [f"DTSTART;VALUE=DATE:{s:%Y%m%d}",
                      f"DTEND;VALUE=DATE:{last + dt.timedelta(days=1):%Y%m%d}"]
        else:
            s = dt.datetime.fromisoformat(e["start"])
            en = dt.datetime.fromisoformat(e["end"]) if e.get("end") and "T" in e["end"] else s + dt.timedelta(hours=2)
            if en <= s:
                en = s + dt.timedelta(hours=2)
            lines += [f"DTSTART;TZID={TZ}:{s:%Y%m%dT%H%M%S}", f"DTEND;TZID={TZ}:{en:%Y%m%dT%H%M%S}"]
        lines += [f"SUMMARY:{esc(ENTRY_PREFIX + title)}", f"DESCRIPTION:{esc(desc)}",
                  f"CATEGORIES:{esc(CATEGORIES[e['category']])}",
                  "STATUS:TENTATIVE" if e["status"] == "expected" else "STATUS:CONFIRMED",
                  "TRANSP:TRANSPARENT"]
        if e.get("location"):
            lines.append(f"LOCATION:{esc(e['location'])}")
        if e.get("url"):
            lines.append(f"URL:{e['url']}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    path.write_text("\r\n".join(fold(l) for l in lines) + "\r\n", encoding="utf-8")


# ------------------------------------------------------------------- SEO bits

PUBLIC_URL = "https://coloradocreative.club/"
MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July",
               "August", "September", "October", "November", "December"]


def html_esc(text):
    return html.escape(text or "", quote=True)


def iso_denver(value):
    """'2027-03-02T19:00' -> '2027-03-02T19:00:00-07:00'; dates stay as dates."""
    if "T" not in value:
        return value
    return dt.datetime.fromisoformat(value).replace(tzinfo=DENVER).isoformat()


def event_schema(events):
    """schema.org Event data so Google can show the events in its event listings."""
    items = []
    for e in events:
        if e["status"] != "confirmed":
            continue
        loc = e.get("location") or "Denver, CO"
        item = {
            "@type": "Event",
            "name": e["title"],
            "startDate": iso_denver(e["start"]),
            "eventStatus": "https://schema.org/EventScheduled",
            "eventAttendanceMode": "https://schema.org/OfflineEventAttendanceMode",
            "location": {"@type": "Place", "name": loc.split(",")[0].strip(),
                         "address": loc if "," in loc else f"{loc}, Denver, CO"},
        }
        if e.get("end"):
            item["endDate"] = iso_denver(e["end"])
        if e.get("description"):
            item["description"] = e["description"][:500]
        if e.get("url"):
            item["url"] = e["url"]
        items.append(item)
    data = {"@context": "https://schema.org", "@graph": [
        {"@type": "WebSite", "name": "Colorado Creative Club", "url": PUBLIC_URL},
        *items]}
    return ('<script type="application/ld+json">'
            + json.dumps(data, ensure_ascii=False).replace("</", "<\\/") + "</script>")


def prerender(events):
    """The event list as plain HTML, so search engines see it without running the
    page's script. The script redraws it with filters as soon as it loads."""
    out, current = [], None
    for e in events:
        d = dt.date.fromisoformat(e["start"][:10])
        key = (d.year, d.month)
        if key != current:
            if current:
                out.append("</section>")
            current = key
            out.append(f'<section class="month"><div class="month-head"><h2>{MONTH_NAMES[d.month - 1]} {d.year}</h2></div>')
        title = html_esc(e["title"])
        if e.get("url"):
            title = f'<a href="{html_esc(e["url"])}">{title}</a>'
        when = f"{d:%a %b} {d.day}"
        if "T" in e["start"]:
            t = dt.datetime.fromisoformat(e["start"])
            when += f", {t.hour % 12 or 12}{':%02d' % t.minute if t.minute else ''}{'am' if t.hour < 12 else 'pm'}"
        elif e.get("end") and e["end"] != e["start"]:
            b = dt.date.fromisoformat(e["end"][:10])
            when += f" – {b:%b} {b.day}"
        meta = [CATEGORIES[e["category"]], when] + ([e["location"]] if e.get("location") else [])
        out.append(f'<article class="ev"><div class="ev-body"><h3>{title}</h3>'
                   f'<div class="meta">{" · ".join(html_esc(m) for m in meta)}</div>'
                   + (f'<p class="desc">{html_esc(e["description"][:300])}</p>' if e.get("description") else "")
                   + "</div></article>")
    if current:
        out.append("</section>")
    return "".join(out)


# ----------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--site-url", default="", help="public base URL, used for calendar links")
    ap.add_argument("--offline", action="store_true", help="use cached feeds, no network")
    ap.add_argument("--today", help="override today's date (YYYY-MM-DD)")
    args = ap.parse_args()

    today = dt.date.fromisoformat(args.today) if args.today else dt.datetime.now(DENVER).date()
    horizon = today + dt.timedelta(days=400)
    curated = json.loads((DATA / "curated.json").read_text())
    sources = json.loads((DATA / "sources.json").read_text())

    places = {"denver": sources["denverPlaces"], "frontrange": sources["frontRangePlaces"]}
    print("Loading feeds…")
    events = load_curated(curated, today, horizon)
    for src in sources["feeds"]:
        try:
            events.extend(load_feed(src, args.offline, today, horizon, places))
        except Exception as exc:  # one broken feed shouldn't stop the build
            print(f"  {src['id']}: skipped ({exc})", file=sys.stderr)

    # Venue notices aren't events: "Museum closed Christmas Day", "Closed for installation",
    # holiday hours, cancellations. Drop them from every feed. ("Closing show" and
    # "closing reception" are real events and stay.)
    notice = re.compile(r"\bclosed\b|\bclosure\b|\b(holiday|winter|summer|modified|reduced) hours\b"
                        r"|\bcancell?ed\b|\bpostponed\b|\bno (class|classes|meetup|meeting|event)\b", re.I)
    dropped = [e for e in events if e.get("feedId") and notice.search(e["title"])]
    events = [e for e in events if e not in dropped]
    if dropped:
        print(f"  left out {len(dropped)} closure/hours notices")

    # A curated guess can name the feed that will list it for real:
    # "replacedBy": {"feed": "<feed id>", "title": "<regex>", "days": 45}.
    # Once that feed has a matching event within that many days, the guess goes.
    real = [e for e in events if e.get("feedId")]
    def replaced(e):
        r = e.get("replacedBy")
        if not r:
            return False
        day = dt.date.fromisoformat(e["start"][:10])
        return any(f["feedId"] == r["feed"] and re.search(r["title"], f["title"], re.I)
                   and abs((dt.date.fromisoformat(f["start"][:10]) - day).days) <= r.get("days", 45)
                   for f in real)
    gone = [e for e in events if replaced(e)]
    events = [e for e in events if e not in gone]
    if gone:
        print(f"  replaced {len(gone)} curated guesses with feed listings")

    # Drop repeats: the same event listed by two sources. Galleries often post
    # on their own site and on their district's site with different wording, so
    # match on same day + same start time (or either all-day) + 2 shared words.
    merged = []
    for e in events:
        if not any(same_event(e, m) for m in merged):
            merged.append(e)
    merged.sort(key=lambda e: (e["start"], e["title"]))

    # Flag weekly series (4+ dates, a week or less apart). The page hides them
    # by default and the main calendar leaves them out; the category feed keeps them.
    by_title = {}
    for e in merged:
        by_title.setdefault(e["title"], []).append(e)
    for series in by_title.values():
        days = [dt.date.fromisoformat(e["start"][:10]) for e in series]
        weekly = len(days) >= 4 and min((b - a).days for a, b in zip(days, days[1:])) <= 8
        for e in series:
            e["weekly"] = weekly

    SITE.mkdir(exist_ok=True)
    if args.site_url:
        # GitHub Pages reads the custom domain from this file
        (SITE / "CNAME").write_text(urllib.parse.urlparse(args.site_url).hostname + "\n")
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    write_ics(SITE / "calendar.ics", [e for e in merged if not e["weekly"]], NAME, stamp)
    write_ics(SITE / "calendar-denver.ics",
              [e for e in merged if not e["weekly"] and e["region"] == "denver"],
              f"{SHORT_NAME}: Denver metro only", stamp)
    for old in SITE.glob("calendar-*.ics"):
        if old.stem.split("-", 1)[1] not in list(CATEGORIES) + ["denver"]:
            old.unlink()
    for cat, label in CATEGORIES.items():
        subset = [e for e in merged if e["category"] == cat]
        write_ics(SITE / f"calendar-{cat}.ics", subset, f"{SHORT_NAME}: {label}", stamp)

    # One feed for every mix of categories, so subscribers can pick exactly what
    # they want. Named feeds/<cats in CATEGORIES order>[-denver][-weekly].ics
    feeds = SITE / "feeds"
    if feeds.exists():
        shutil.rmtree(feeds)
    feeds.mkdir()
    keys = list(CATEGORIES)
    for picked in (c for r in range(1, len(keys) + 1) for c in itertools.combinations(keys, r)):
        for denver_only in (False, True):
            for weekly in (False, True):
                subset = [e for e in merged
                          if e["category"] in picked
                          and (weekly or not e["weekly"])
                          and (not denver_only or e["region"] == "denver")]
                labels = "Everything" if len(picked) == len(keys) else ", ".join(CATEGORIES[c] for c in picked)
                name = f"{SHORT_NAME}: {labels}" + (" (Denver metro)" if denver_only else "")
                stem = "-".join(picked) + ("-denver" if denver_only else "") + ("-weekly" if weekly else "")
                write_ics(feeds / f"{stem}.ics", subset, name, stamp)

    payload = {
        "generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "siteUrl": args.site_url,
        "categories": CATEGORIES,
        "regions": REGIONS,
        "sources": [{"name": s["name"], "url": s["homepage"]} for s in sources["feeds"]],
        "events": merged,
        "regular": curated.get("regular", []),
        "groups": curated.get("groups", []),
    }
    (SITE / "events.json").write_text(json.dumps(payload, indent=1, ensure_ascii=False))
    for icon in (ROOT / "web" / "icons").iterdir():  # favicon files go at the site root
        shutil.copy(icon, SITE / icon.name)
    page = (ROOT / "web" / "page.html").read_text()
    page = page.replace("<!--PRERENDER-->", prerender(merged), 1)
    page = page.replace("</title>", "</title>\n" + event_schema(merged), 1)
    (SITE / "robots.txt").write_text(f"User-agent: *\nAllow: /\n\nSitemap: {PUBLIC_URL}sitemap.xml\n")
    (SITE / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"  <url><loc>{PUBLIC_URL}</loc><lastmod>{today.isoformat()}</lastmod><changefreq>daily</changefreq></url>\n"
        "</urlset>\n")
    (SITE / "index.html").write_text(
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n'
        '<link rel="icon" href="favicon.svg" type="image/svg+xml">\n'
        '<link rel="apple-touch-icon" href="apple-touch-icon.png">\n'
        '<style>[hidden]{display:none!important}body{margin:0}img{max-width:100%}</style>\n'
        + page.replace("<header", "</head>\n<body>\n<header", 1) + "\n</body>\n</html>\n")
    missing = [e for e in merged if e.get("timeTBA") and e["status"] == "confirmed"]
    if missing:
        print("Confirmed events with no start time (add one to data/curated.json):")
        for e in missing:
            print(f"  {e['start']}  {e['title']}  {e.get('url') or ''}")
    counts = {c: sum(e["category"] == c for e in merged) for c in CATEGORIES}
    print(f"Wrote {len(merged)} events → site/  {counts}")


if __name__ == "__main__":
    main()
