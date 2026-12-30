# umd

UMD campus events, on a Google calendar Herald
keeps for you.

Once a day it collects the central campus calendar, student organizations,
college calendars, libraries, STAMP and Careers, and merges listings of the
same event. It also reads the campus mail you label
(listservs, department newsletters, club mail): each message once, in a
session that must list the events in it or say why there are none, and those
events join the scraped ones. A model then reads each new or changed
event once and decides whether it belongs on your calendar, by criteria you
write in plain sentences, and whether it is a duplicate of something already
there. Events it keeps go on the calendar; ones that are cancelled at the
source are greyed and retitled, never silently deleted. A run with nothing new
costs nothing.

## Event sources

| Source | How it is collected |
|---|---|
| TerpLink, CS department | Published iCalendar feeds |
| Central UMD calendar | Public GraphQL event API |
| Public Policy | Monthly listings across the configured horizon and event details |
| Engineering | Published upcoming-event listing and event details |
| Behavioral and Social Sciences | Event listing and details |
| Smith Business | All pages of the event listing and details |
| Education | All pages, with machine-readable event dates |
| College of Information | Event listing and details; enumerated recurring sessions expanded |
| Arts and Humanities | Public paginated calendar API, with separate occurrences |
| Agriculture and Natural Resources | Public paginated calendar API |
| Research Grand Challenges | Date-led public event notices |
| RecWell intramurals | Public schedules with explicit season/year labels |
| CMNS, Honors College | Published iCalendar feeds |
| University Libraries, Libraries Makerspace | Separate published iCalendar feeds |
| Architecture, Public Health, Journalism, STAMP, Careers | University design-system event components |

The source decides what it publishes: a calendar with no future events produces
no candidates. Journalism currently has an empty event component. Engineering's
upcoming listing publishes the next 30 days; the collector imposes no additional
two-week horizon. Public Policy's month navigation is read through its public
Drupal AJAX view, including empty months. No feeds establish membership or
attendance, and registration is never performed by collection.

School-page failures retain successfully read listings and previous source
results, and mark collection incomplete. Missing clocks are date-only and
flagged for review; missing end clocks are marked estimates. New feed defaults
are merged under existing source overrides so an older installation still gets
new sources without losing its configured feeds.

The Art Gallery calendar is covered by ARHU. RecWell coverage is the public
intramural calendar, not its separate PDF group-fitness timetables or any
registration portal. Those sources should not be claimed as collected.

## Install

Send your Herald this repository's URL and ask it to install it. It will ask
you for the settings below and walk you through the steps. By hand:

```bash
herald ext install https://github.com/benmross/herald-umd
~/herald/venv/bin/pip install beautifulsoup4 lxml
herald ext setup umd
herald ext enable umd
herald services install
```

It needs Herald's Google access (the `google` capability) and a calendar you
created for it.

## Settings

| key | what |
|---|---|
| `calendars.write.campus_event` | the calendar's name, default `UMD Campus Events` |
| `umd.review_criteria` | what you want kept and dropped, in plain sentences. A `## Campus events calendar review` section in `identity/preferences.md` takes its place if present |
| `umd.contact_email` | your UMD address, in the scrapers' User-Agent |
| `umd.event_mail_labels` | optional: Gmail labels whose mail is read for events. Needs `capabilities.mail_events` on; while it is, scout leaves event mail alone |
| `calendars.campus_events.window_days` | how far ahead, default 365 |
| `calendars.campus_events.review_model` | the model that judges events |
| `umd.sources` | optional source overrides; `ics_sources` and `school_sites` merge over bundled entries; a school entry can set `enabled: false` |
| `umd.extra_sources` | optional: paths to extra source modules, each with `collect(cfg, start, end, known_keys)` |

## Being a good guest

Every request goes through one polite fetcher: two seconds between requests
to a host, conditional GETs, backoff, and a circuit breaker that stops trying
a source after three failures in a row. Its state lives in
`ledger/raw/umd/state/`.

The Clarice's site asks scrapers not to crawl it, and this repository does
not include a scraper for it. Use `umd.extra_sources` only for sources you
have permission to read.

MIT licensed, see [`LICENSE`](LICENSE).
