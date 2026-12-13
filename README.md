# Colorado Creative Club

Upcoming creative networking events around Denver (design, advertising, art, film and photo) and up the
Front Range, plus calendar feeds people can subscribe to. Built the same way as the
Mile High Ride Calendar.

## How it works

```
data/curated.json   hand-picked events, monthly patterns (Kegs With Legs, CreativeMornings,
                    figure drawing), the "Regular things" and "Worth following" lists
data/sources.json   live feeds: Meetup, Luma, gallery sites (iCal + Squarespace JSON)
web/page.html       the page design
build.py            merges everything → site/
RESEARCH.md         the source research behind all of this (Nov 2, 2026)
```

`build.py` writes `site/index.html`, `site/events.json`, `site/calendar.ics` (everything
except weekly series), one `calendar-<category>.ics` per category, `calendar-denver.ics`,
and `site/feeds/` with one file for every mix of categories.

Categories: ad (advertising & agencies), design (design, UX & AI), art
(gallery openings & drawing nights), film (film, photo & video), music (music industry &
production; networking, not concerts), meetups (talks & meetups),
fests (festivals & big events).

## Run it locally

```bash
python3 build.py
```

```bash
python3 -m http.server 8000 --directory site
```

Then open http://localhost:8000.

## Put it online (free, auto-updating)

1. Create a GitHub repo and push this folder to it.
2. In the repo: **Settings → Pages → Source: GitHub Actions**.
3. `.github/workflows/build.yml` rebuilds every morning with fresh feed events.

## Live feeds (26)

Ad Club Colorado (adclubco.com/new-events: Kegs With Legs, The Fifty, Fling, Juice and more), Department of Creative Pursuits (departmentdenver.com/events: mixers, screenings, workshops, open studios; live music left out), Tyler Trepod's film industry happy hours (tylertrepod.com/community), Sie FilmCenter special screenings via Do303 (35mm/70mm, Q&As, premieres, filmmakers in person; regular first-run films left out), Bug Theatre (Emerging Filmmakers Project, screenings), MCA Denver (openings, talks) and Denver Art Museum (Logan Lectures, Untitled takeovers, openings) via Do303, Visit Denver's calendar (one-off screenings, panels, talks, openings and creative meetups only; everything else on it is filtered out), Art District on Santa Fe (gallery openings only), @Art Gym, PlatteForum, BMoCA, Denver UX, UX Over, Friends of Figma
Denver, Creative Code Denver, Colorado Game Developers, Metro Denver Photography Group,
Becoming Better Photographers, Mile High Producers, Art & Networking (Luma), AI Film Society
(Luma), Let's Vibe: GenAI Media (Luma), The AI Collective (Luma, Colorado only), Denver AI Group, Curious Refuge AI film meetups.

To add one: any public `.ics` URL works (Meetup groups: `meetup.com/<group>/events/ical/`;
Luma calendars: `api.lu.ma/ics/get?entity=calendar&id=cal-…`; WordPress sites with The
Events Calendar: `/events/?ical=1`). Do303 venue pages work with `"type": "do303"` and a
`"keep"` regex on titles; that's how the Sie FilmCenter's special screenings come in, since
Denver Film's own schedule (Eventive) blocks automated reads and its blog and monthly
pamphlet aren't kept current. Other venues on do303.com can be added the same way. Squarespace event pages work with `?format=json` and
`"type": "squarespace"`.

## Adding events by hand

Edit `data/curated.json`. Always include the start time (`"2027-06-03T18:00"`). A bare
date shows as "Time TBA"; add `"allDay": true` only for things that really run all day.
Many ticket pages (including Department of Creative Pursuits) load their details with
JavaScript, so open them in a browser to find the time rather than trusting a quick fetch.
The build lists confirmed events that still have no time.

When a guess will later show up in a live feed, add
`"replacedBy": {"feed": "<feed id>", "title": "<words in its title>", "days": 45}`. Once
that feed lists a matching event within that many days, the guess drops out on its own.
Kegs With Legs works this way: the monthly placeholder fills months Ad Club hasn't posted
yet, and the real listing (with the host) takes over when it appears.

Use `status: "confirmed"` once the organizer announces the
date, `"expected"` for a date estimated from past years (shown as "expected" and
"(expected date)" in calendars).

## Dates to check as they're announced

Estimated on Nov 2, 2026:
- **Ad Club Colorado** (live feed; guesses step aside automatically): Colorado Ad Day
  (Jun 3), Kickball (Sep 17), Kegs With Legs from March on. Ad Hack is on Wild Apricot,
  not the feed.
- **Tyler Trepod's film industry happy hours** (live from tylertrepod.com/community; only
  dates he posts there show up, nothing projected). He sometimes posts on Instagram
  @thegranitegaffer first; add those to curated.json by hand if the site lags.
- **Monthly events:** CreativeMornings Denver (shown as the last Friday of each month).
- **Big events:** One Club Awards Denver (Oct), WIFMCO Industry Fair (late Feb),
  Women+Film (Apr), DU Arcade (May), Chalk Art Fest (Jun), Cherry Creek Arts Fest
  (Jul 2–4), 48 Hour Film Project, CRUSH Walls, Zine Fest, Colorado
  Startup Week, Doors Open Denver, Denver Film Festival 50, Denver Arts Week 2027.
- **Music:** Local 303 Meetup (shown as the last Monday, 6pm), Auditorium's MixUp (Apr)
  and Life of a Song (Aug), Colorado Roots Music Summit (late May).

## Focus

This is for creative *networking*: mixers, talks, meetups, openings, industry awards and
festivals where people in the business meet. Left out on purpose: First Friday art walks,
free museum days, galas, craft markets and movie showtimes (Dairy Arts Center, Museo and
Aurora Cultural Arts District feeds were dropped for that reason).
