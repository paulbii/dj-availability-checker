# Changelog

All notable changes to the DJ Availability Checker will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

## [Unreleased]
<!-- Features in development go here -->

### Added
- **Keep-awake for the web app** (`keep_awake.py`, `com.bigfundj.checker-keepawake.plist`,
  `wake_checker.scpt`). Streamlit Community Cloud sleeps an app after 12 hours without a
  visitor, and a visitor is a browser session, not an HTTP GET: curl, UptimeRobot and the
  GitHub Actions cron all got the Streamlit shell page with a 200 and never reset the timer,
  which is why the app kept going to sleep. The script visits the app in headless Chromium
  (Playwright, in the checker venv), clicks the sleep notice if it is up, waits for the Check
  Date tab inside the app iframe (up to 3 minutes), holds the websocket 5 seconds and logs one
  line to `~/Library/Logs/bigfun/checker-keepawake.log`. launchd runs it at 0, 4, 8, 12, 16 and
  20 o'clock as a StartCalendarInterval job, which fires once on wake if the Mac slept through a
  slot (a StartInterval job would skip it). After two failures in a row it pushes one Apple
  Reminder. Stream Deck: `dj-checker-button wake_checker.scpt` wakes the app and opens it.
  A laptop can only bridge the gap: closed overnight for 12 hours, the app sleeps until the lid
  opens. Henry is writing the same thing for an always-on machine from the spec sent 12-08.

### Removed
- `.github/workflows/keep-alive.yml`, the 5-minute curl cron. It never kept the app awake (see
  above), and GitHub ran it 5 to 16 hours apart on this quiet repo anyway.

### Added
- **Gallery Intake** (`gallery_intake.py`, `gallery_intake.scpt`, 29 tests). A photographer's
  download folder in ~/Downloads becomes an archive folder on The Crate:
  `MM-DD-YY - Name1 and Name2 - Venue/<Full Gallery|Sneak Peeks|Video>/` plus a text file of the
  same base name (header, VENDORS, IG TAGS, POSTS, SOURCE). The wedding is identified from the
  photos' EXIF (photographer, capture month-day) checked against the Gig DB over several years,
  because a camera's year can be wrong (2025 on a 2026 wedding) and the file date is the
  Lightroom export; a venue word in the folder or file names breaks the tie. iCloud placeholders
  are downloaded first (per file: `brctl download` plus a one-byte read; on a folder `brctl` does
  nothing; SF_DATALESS check); the copy is verified by name and size before
  the source is deleted. An old archive folder for the same wedding is reused and renamed, its
  freeform text kept under SOURCE. `button` shows the dialogs for Stream Deck
  (`dj-checker-button gallery_intake.scpt`); `run`/`annotate` are for the sneak-peeks skill, which
  adds the vendors. (2026-12-02) `adopt` restructures a wedding folder already on the drive; used
  2026-12-03 to bring the 28 older folders into the same shape (35 tests). (2026-12-03)

### Fixed
- **Web app read the wrong year.** The Streamlit app took the year from a "Year" dropdown in
  the sidebar (default 2026); the date box only gave the month and day. Henry entered
  2027/07/11 with the sidebar collapsed and got the 2026 row (Sat 7/11/26, one spot) for a
  Sunday that is full. Now every tab takes the year from the dates picked: the Check Date and
  Turned Away tabs have one date box, the four range tabs have Start and End date boxes, and a
  range that crosses a year is refused (each year is its own Matrix sheet). Date boxes read
  MM/DD/YYYY (was YYYY/MM/DD) and the result heading is `Sun 07-11-27`. The sidebar dropdown
  is gone. `tests/test_dj_app.py` runs the page under Streamlit's AppTest with the data layer
  mocked and pins a 2027 date to the 2027 sheet (9 tests). Checked against `check_2027` on
  07-11-27 with live data: identical lines. The terminal and GUI never had the bug, since
  each year is its own script. (2026-12-08)
- **Web app dates are typed, not picked.** The calendar widget that replaced the dropdown was slower than typing (Paul, 2026-12-08). Every date box is now plain text, `07-11-27` like the terminal and GUI (also `7-11-27`, `07/11/27`, `07/11/2027`), and each tab's inputs sit in a form so Enter runs the check. Blank End = Dec 31 of the Start year; blank Start on Fully Booked = Jan 1. Unreadable text, a date with no year, or a year without a Matrix sheet gets a one-line error before any lookup. The DJ tab lists Stephanie for both years (she has a column in each). `tests/test_dj_app.py` is 17 tests; checked in Safari on the local app: 07-11-27 by Enter gave the 2027 row, 12-01-27 with End blank gave Dec 1-31, `12-01` gave the error. (2026-12-08)
- **Calendar deletes never worked by id.** `calendar_app.delete_events` ran
  `delete (event id "X")`, which Calendar.app answers with `Can't get event id … (-1728)`
  even for an id that `get` resolves; `set ev to event id "X"` then `delete ev` removes it
  (the form Assign DJ's retitle has used live since 11-01). Every Cancel Booking and hold
  delete since the 11-03 rewrite would have failed this way; the 11-03 cold-launch diagnosis
  may have been this bug. Found on Coleen and Keigo (AAG 3/27/27, 2026-12-08): the button
  retried the failing call for the 90s load window, then warned; the leftover OK to Book was
  deleted by hand through the fixed path. Measured the same day: a delete answers in about
  53s (a get in 0.5s, a create in 3s) and the first round trip ran past the 60s script
  timeout with the event still deleted, so deletes now get a 180s timeout of their own.
- **Book Event halted on Stefano's "OK to Book" dates** (2026-12-08, Coleen and Keigo, AAG
  3/27/27). Stefano's 2027 Saturdays are on the Gigs calendar as `[SB] OK to Book` (23 events,
  none in 2026). The conflict check counted one as a booking, so the Matrix (RESERVED, 0) and
  the calendar (1) disagreed and the button stopped; it would have stopped on every Stefano
  booking in 2027. "OK to Book" now reads as a hold, not a booking, in the conflict check,
  the weekly crosscheck (which had reported all 21 dates as calendar-only Stefano bookings on
  11-11) and Cancel Booking's leftover-event list. On a DJ's first booking of the day the
  script deletes both hold events, `Hold to DJ` and `OK to Book`, whatever the cell held
  (before: Hold to DJ, and only from RESERVED).
- **AAG couple column cleared at booking.** The names in column K were never written by the
  script. When the reserved DJ books the couple and the first names match the booking, K is
  cleared with no dialog; different names get a Clear / Keep dialog (default Keep). When the
  couple books with a different DJ and Paul clears the reserved DJ, K clears too.
  `aag_couple_matches()`, `aag_couple_column_index()` in dj_core. 10 tests.
- **Buttons pressed with Calendar.app closed.** Cancel Booking, Assign DJ and Book Event's
  hold delete edit the Gigs calendar by `event id`. With Calendar.app closed, the script's
  `tell application "Calendar"` launched it and the lookup ran before the CalDAV store had
  loaded: `Can't get event id … (-1728)` on an event that resolved fine two minutes later
  (Cancel Booking, Netta and Gawesha 6/17/27, 2026-11-03; the matrix was cleared, the calendar
  was not). All three buttons now go through `calendar_app.CalendarApp`, which launches
  Calendar.app hidden first and retries an event-id miss while the store loads, only when it
  did the launching. One osascript per event, one timeout, one error type. A failed hold delete
  in Book Event now shows a dialog instead of a log line. The warning dialog waits 30 minutes
  and never raises: its 60s timeout had ended the same cancellation before the backup event
  and the booking log form. (2026-11-03)
- **AM/PM guess for events ending 12:00-2:00.** The Gig DB has no AM/PM. An end of exactly
  12:00 was always read as midnight (a 9-12 morning became 9 PM), and an end past midnight was
  read as crossing noon (5:30-1:00 became 5:30 AM). Now, inside that window, a start of 8:00 or
  earlier is an evening and a later start is a morning. From Henry's report of all 43 such
  events 2023-2026: 35 right before, 41 after. Known misses: a 10pm-1am event, and a morning
  starting at 8:00 sharp. Those still need a hand check. (2026-09-17)

### Changed
- **Calendar lookups: find over CalDAV, edit by `event id`.** Assign DJ, Cancel Booking and
  Book Event's hold delete no longer run `whose` clauses against the Gigs calendar. A `whose`
  scan walks every event since 1989: the day listing took 30s and `first event whose uid is`
  ran 1m54s and then failed on a valid uid. Now `calendar_read.fetch_day_events` returns the
  day's (uid, summary) pairs in under a second and Calendar.app is addressed by id (0.5s).
  Assign DJ measured 75s -> 5s on the same booking. A failed CalDAV read is an error, never
  "nothing on the calendar". (2026-11-02)
- **Button logs carry a clock time per line.** The three Stream Deck wrappers stamp each
  Python line (`/tmp/bigfun-*.log`) and record Safari extraction time, so a slow run shows
  which phase took it. Python runs unbuffered through the pipe and its exit status still
  reaches the failure notification. `gig_booking_manager.applescript` and
  `cancel_booking.applescript` are now in the repo as source (decompiled from the .scpt).
  (2026-11-02)
- **Setup days: no teardown padding on the calendar end.** Event Type = Setup now ends the
  calendar event at the Gig DB end time; the start still gets the arrival offset. Before this,
  every setup event carried the 60-minute pad and was hand-edited. (2026-09-16)

## [2026-02-05] - Gig Booking Manager Enhancements

### Added

#### Auto-Create Missing Date Rows
- **What:** Automatically creates new date rows in availability matrix when booking dates that don't exist
- **How:** Inserts rows chronologically with proper formula templates (columns B, C, E, G, H)
- **Benefit:** No need to manually add future dates to the availability sheets
- **Supports:** Both 2026 and 2027 sheets
- **Testing:** Use `--dry-run` flag to preview row creation before actual execution
- **Note:** 2027 sheet required conversion from dynamic array formula to static date values for compatibility

#### Multiple Bookings Per DJ Per Date
- **What:** Support for booking the same DJ multiple times on the same date
- **Safety:** Validates matrix and calendar counts match before proceeding; aborts if mismatch detected
- **UX:** Shows confirmation dialog with existing event details before adding additional bookings
- **Display:** Smart incrementing in matrix: `BOOKED` → `BOOKED x 2` → `BOOKED x 3`
- **Limit:** No arbitrary limit on number of bookings per DJ per date
- **Benefit:** Handles New Year's Eve and other multi-event scenarios

#### Nestldown Venue Special Calendar Timing
- **What:** Extended calendar blocks for Nestldown full events
- **Rules:**
  - 6-hour events → 9-hour calendar block (1:40 before event start, 1:20 after event end)
  - 7-hour events → 10-hour calendar block (1:40 before event start, 1:20 after event end)
  - Short events (3-hour minimonies) → Normal timing rules apply
- **Benefit:** Accounts for Nestldown's extensive setup/teardown requirements
- **Detection:** Case-insensitive venue name matching

### Changed
- **Dry-run mode:** Now reads real availability matrix and calendar data (true simulation instead of mock data)
- **2027 Sheet Structure:** Converted column A from `=FILTER(SEQUENCE(...))` dynamic array formula to static date values for row insertion compatibility

### Fixed
- Dry-run mode correctly handles non-existent rows (placeholder row 999) without attempting to read from invalid sheet ranges

### Testing
- Added comprehensive test samples in `sample_bookings/` directory
  - `sample_new_date_12_17_26.json` - Test auto-create for 2026
  - `sample_new_date_07_22_27.json` - Test auto-create for 2027
  - `sample_second_booking_same_day.json` - Test multiple bookings
  - `sample_nestldown_minimony.json` - Test Nestldown minimony timing
- Use `--test` flag to redirect calendar invites to paul@bigfundj.com during testing

---

## Previous Development

See [git log](https://github.com/paulbii/dj-availability-checker/commits/main) for historical changes prior to changelog creation.
