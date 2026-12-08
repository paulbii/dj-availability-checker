#!/usr/bin/env python3
"""
Booking System Comparator
==========================
Cross-checks up to three booking systems to find discrepancies:

  1. Gig Database    — pulled LIVE from bigfundj.com JSON endpoint
  2. Avail Matrix    — pulled LIVE from Google Sheets
  3. Master Calendar — pulled LIVE via CalDAV; Gigs + Wedding Faires

Usage:
  python3 booking_comparator.py --year 2026
  python3 booking_comparator.py --year 2026 --no-calendar
  python3 booking_comparator.py --year 2026 --output report.txt
  python3 booking_comparator.py gig-db.txt --year 2026   (text file fallback)

The script:
  - Fetches the gig database live from the JSON endpoint (falls back to text file)
  - Pulls the availability matrix directly from Google Sheets
  - Pulls the master calendar directly via CalDAV (calendar_read.py)
  - Compares all three and reports discrepancies
  - Auto-saves report to "MM-DD-YYYY - Systems crosscheck.txt"
"""

import argparse
import json
import os
import re
import calendar_read
import sys
import urllib.request
import urllib.error
from collections import defaultdict
from datetime import date, datetime, timedelta

# Import shared DJ data and Google Sheets access from dj_core
from dj_core import (
    COLUMN_MAPS,
    DJ_INITIALS,
    init_google_sheets_from_file,
    get_bulk_availability_data,
    is_reserved_label,
)

# Base URL for gig database JSON endpoint
GIG_DB_JSON_URL = "https://database.bigfundj.com/bigfunadmin/listviewjson.php"

# Map full DJ names from JSON endpoint to internal short names
DJ_NAME_MAP = {
    'Paul Burchfield': 'Paul',
    'Henry S. Kim': 'Henry',
    'Woody Miraglia': 'Woody',
    'Stefano Bortolin': 'Stefano',
    'Stephanie de Jesus': 'Stephanie',
    'Felipe Santiago': 'Felipe',
}


# =============================================================================
# GIG DATABASE (live from JSON endpoint)
# =============================================================================

def parse_gig_db_records(data):
    """
    Parse raw gig-database JSON records into (primary, secondary) date maps.

    primary:   { "M/D": ["DJ1", ...] } — the assigned_dj (DJ1) for each event,
               always included (TBA for unassigned).
    secondary: { "M/D": ["DJ", ...] } — the assigned_roadie_or_dj2 slot, kept
               ONLY when the name maps to a rostered DJ (allowlist). That slot
               holds roadies OR co-DJs OR an owner who roadies; an unrecognized
               name is a roadie and is dropped here so it never false-flags.
               Whether a rostered DJ2 name actually counts as a second DJ is
               decided later in compare_systems (explain-not-demand: only if the
               availability matrix also lists them for that date).
    """
    primary = defaultdict(list)
    secondary = defaultdict(list)

    for record in data:
        date_str = record.get('event_date', '')
        dj_full = record.get('assigned_dj', '')

        if not date_str or not dj_full:
            continue

        # Skip canceled events (if status field is present)
        status = record.get('status', '').lower()
        if status in ('canceled', 'cancelled'):
            continue

        # Parse date: "2026-01-03" → "1/3"
        try:
            date_obj = datetime.strptime(date_str, "%Y-%m-%d")
            date_key = f"{date_obj.month}/{date_obj.day}"
        except ValueError:
            continue

        # Map DJ1 name
        if dj_full.lower() in ('unassigned', 'unknown', ''):
            dj_name = 'TBA'
        else:
            dj_name = DJ_NAME_MAP.get(dj_full, dj_full)

        primary[date_key].append(dj_name)

        # DJ2 / roadie slot — allowlist to rostered DJ names only.
        dj2_full = record.get('assigned_roadie_or_dj2', '').strip()
        if dj2_full in DJ_NAME_MAP:
            secondary[date_key].append(DJ_NAME_MAP[dj2_full])

    # Sort DJs for each date
    for date_key in primary:
        primary[date_key] = sorted(primary[date_key])
    for date_key in secondary:
        secondary[date_key] = sorted(secondary[date_key])

    return primary, secondary


def fetch_gig_db_json(year):
    """
    Fetch gig database directly from the JSON endpoint.
    URL: listviewjson.php?year=YYYY

    Returns: (primary, secondary) date maps (see parse_gig_db_records),
             or (None, None) on error.
    """
    url = f"{GIG_DB_JSON_URL}?year={year}"

    print(f"  Fetching from {url}...")
    try:
        req = urllib.request.Request(url, headers={
            'User-Agent': 'BigFunDJ-BookingComparator/1.0',
        })
        with urllib.request.urlopen(req, timeout=30) as response:
            data = json.loads(response.read().decode('utf-8'))
    except urllib.error.URLError as e:
        print(f"  ERROR: Could not reach gig database: {e}")
        return None, None
    except json.JSONDecodeError as e:
        print(f"  ERROR: Invalid JSON response: {e}")
        return None, None

    return parse_gig_db_records(data)


# =============================================================================
# GIG DATABASE PARSER (from text file — fallback)
# =============================================================================

def parse_gig_db(filepath, year):
    """
    Parse the gig database text file.
    Supports two formats:

    Raw format:
      >	10-22-26 Thu  P	3:00	10:00		--C-A--	Client	Venue

    Reformatted format:
      MM-DD-YY — DJ_CODE — Client Name — Venue (notes)

    Returns: dict of { "M/D": ["DJ1", "DJ2", ...] }
    """
    events = defaultdict(list)

    dj_map = {
        'H': 'Henry',
        'P': 'Paul',
        'S': 'Stefano',
        'W': 'Woody',
        'F': 'Felipe',
        'D': 'Stephanie',
        'SD': 'Stephanie',
        'FS': 'Felipe',
    }

    with open(filepath, 'r') as f:
        # Skip blank lines to find first real line for format detection
        first_line = ''
        for probe_line in f:
            first_line = probe_line.strip()
            if first_line:
                break
        f.seek(0)

        is_raw_format = first_line.startswith('>')

        for line in f:
            line = line.strip()
            if not line:
                continue

            if is_raw_format:
                if not line.startswith('>'):
                    continue

                parts = line.split('\t')
                if len(parts) < 3:
                    continue

                # Date and DJ code are in parts[1], e.g. "10-22-26 Thu  P"
                date_dj = parts[1].strip()
                tokens = date_dj.split()
                if len(tokens) < 1:
                    continue

                date_str = tokens[0]  # "10-22-26"
                # DJ code might be in tokens[2] or parts[2]
                dj_code = tokens[2] if len(tokens) > 2 else parts[2].strip()

                try:
                    month, day, yr = date_str.split('-')
                    # Filter to requested year
                    full_year = int(yr) + 2000 if int(yr) < 100 else int(yr)
                    if str(full_year) != str(year):
                        continue
                    date_key = f"{int(month)}/{int(day)}"
                except (ValueError, IndexError):
                    continue

            else:
                # Reformatted: 01-03-26 — H — Client — Venue
                parts = [p.strip() for p in line.split('—')]
                if len(parts) < 2:
                    continue

                date_str = parts[0].strip()
                dj_code = parts[1].strip()

                try:
                    month, day, yr = date_str.split('-')
                    full_year = int(yr) + 2000 if int(yr) < 100 else int(yr)
                    if str(full_year) != str(year):
                        continue
                    date_key = f"{int(month)}/{int(day)}"
                except (ValueError, IndexError):
                    continue

            # Map DJ code to name
            if dj_code.startswith('U'):
                dj_name = 'TBA'
            else:
                dj_name = dj_map.get(dj_code, dj_code)

            events[date_key].append(dj_name)

    # Sort DJs for each date
    for date_key in events:
        events[date_key] = sorted(events[date_key])

    return events


# =============================================================================
# AVAILABILITY MATRIX (live from Google Sheets)
# =============================================================================

def fetch_availability_matrix(year):
    """
    Pull availability matrix directly from Google Sheets.
    Returns: (bookings, backups) where each is dict of { "M/D": ["DJ1", "DJ2", ...] }
    """
    events = defaultdict(list)
    backups = defaultdict(list)

    # Find credentials file
    script_dir = os.path.dirname(os.path.abspath(__file__))
    creds_file = os.path.join(script_dir, 'your-credentials.json')
    if not os.path.exists(creds_file):
        print(f"Error: Credentials file not found: {creds_file}")
        sys.exit(1)

    print(f"  Connecting to Google Sheets...")
    os.chdir(script_dir)  # So dj_core finds the credentials
    service, spreadsheet, spreadsheet_id, client = init_google_sheets_from_file(creds_file)

    print(f"  Fetching {year} availability matrix...")
    all_dates = get_bulk_availability_data(str(year), service, spreadsheet, spreadsheet_id)

    for date_info in all_dates:
        date_obj = date_info['date_obj']
        date_key = f"{date_obj.month}/{date_obj.day}"

        # Collect booked DJs, skip RESERVED (held but not actually booked)
        booked = []
        for dj in date_info.get('booked_djs', []):
            if is_reserved_label(dj):
                continue
            booked.append(dj)

        # Add TBA entries
        tba_count = date_info.get('availability', {}).get('tba_bookings', 0)
        for _ in range(tba_count):
            booked.append('TBA')

        if booked:
            events[date_key] = sorted(booked)

        # Collect backup DJs
        for dj in date_info.get('backup_assigned', []):
            backups[date_key].append(dj)
        if backups[date_key]:
            backups[date_key] = sorted(backups[date_key])

    booking_count = sum(len(v) for v in events.values())
    backup_count = sum(len(v) for v in backups.values())
    print(f"  Found {booking_count} bookings on {len(events)} dates, {backup_count} backups on {len(backups)} dates")
    return events, backups


# =============================================================================
# MASTER CALENDAR (live via CalDAV)
# =============================================================================

# DJ initials bracket at the front of a calendar title: [PB], [WM/HK], [PB, WM].
# Slash or comma between codes, optional spaces. Each code is 1-3 letters.
DJ_BRACKET_RE = re.compile(r'\[([A-Za-z]{1,3}(?:\s*[/,]\s*[A-Za-z]{1,3})*)\]')


def parse_dj_codes(title):
    """
    Return the DJ initials codes from a calendar title's bracket, or None if
    the title has no DJ bracket. "[PB, WM] CASA" -> ["PB", "WM"].
    """
    match = DJ_BRACKET_RE.search(title)
    if not match:
        return None
    return re.split(r'\s*[/,]\s*', match.group(1))


def parse_calendar_events(events, initials_to_name, year=None):
    """
    Turn calendar events into bookings and backups.

    events: list of (date, summary) from calendar_read.fetch_events.
    initials_to_name: {"[PB]": "Paul", ...}
    Returns: (bookings, backups), each { "M/D": [sorted DJ names] }.

    Titles without a DJ bracket are ignored. "BACKUP" in the title means a
    backup entry; "Hold to DJ" is RESERVED and "OK to Book" is an availability
    note, both skipped like the matrix. An
    unassigned code ([U], [UP]) is TBA; an unrecognised code shows as "?XX".
    With `year`, events starting in another year (a 12/31 event overlapping
    Jan 1) are dropped so they aren't keyed into this year's report.
    """
    bookings = defaultdict(list)
    backups = defaultdict(list)

    for event_date, summary in events:
        if year is not None and event_date.year != int(year):
            continue
        dj_codes = parse_dj_codes(summary)
        if not dj_codes:
            continue
        upper = summary.upper()
        if 'HOLD TO DJ' in upper or 'OK TO BOOK' in upper:
            continue
        target = backups if 'BACKUP' in upper else bookings

        date_key = f"{event_date.month}/{event_date.day}"
        for code in dj_codes:
            bracket_key = f"[{code}]"
            if bracket_key in initials_to_name:
                target[date_key].append(initials_to_name[bracket_key])
            elif code.startswith('U'):
                target[date_key].append('TBA')
            else:
                target[date_key].append(f"?{code}")

    return ({k: sorted(v) for k, v in bookings.items()},
            {k: sorted(v) for k, v in backups.items()})


def calendar_initials_map():
    """Bracket -> first name for every known person: {"[HK]": "Henry", ...}.
    Built from dj_core.DJ_INITIALS so one list serves all tools; [UP] is left
    out because an unassigned bracket is U + the DJ2 initial, handled in parse."""
    return {f"[{initials}]": name
            for name, initials in DJ_INITIALS.items() if name != "Unknown"}


def fetch_master_calendar(year):
    """
    Pull the year's events from the Gigs and Wedding Faires calendars over
    CalDAV. Wedding faires are rare but appear in the Gig DB, so they must be
    included to avoid false "missing from calendar" mismatches.
    Returns: (bookings, backups) where each is dict of { "M/D": ["DJ1", "DJ2", ...] },
    or (None, None) if the calendar can't be read (the report then says
    "Gig DB + Matrix" so a partial run is visible).
    """
    initials_to_name = calendar_initials_map()

    print(f"  Querying calendar for {year}...")
    try:
        events = calendar_read.fetch_events(
            ["Gigs", "Wedding Faires"],
            date(int(year), 1, 1), date(int(year), 12, 31))
    except calendar_read.CalendarReadError as e:
        print(f"  WARNING: calendar read failed: {e}")
        print("  Skipping calendar comparison.")
        return None, None

    bookings, backups = parse_calendar_events(events, initials_to_name, year)
    booking_count = sum(len(v) for v in bookings.values())
    backup_count = sum(len(v) for v in backups.values())
    print(f"  Found {booking_count} events on {len(bookings)} dates, {backup_count} backups on {len(backups)} dates")
    return bookings, backups


# =============================================================================
# COMPARISON ENGINE
# =============================================================================

# =============================================================================
# ACCEPTED ITEMS — discrepancies Paul has looked at and chosen to leave alone
# =============================================================================
# Hand-written file, one line per item. A line pins the exact state, so if the
# date changes shape it is flagged again. Free-text reason at the end.
#
#   2026 3/7   backup  matrix=none  cal=Henry,Paul              past date (Paul 11-02)
#   2027 2/27  booking gigdb=Henry  matrix=none  cal=none       penciled in (Paul 7-27)
#
# kinds: backup (matrix, cal) and booking (gigdb, matrix, cal). "none" = empty.

ACCEPTED_KINDS = {"backup": ("matrix", "cal"), "booking": ("gigdb", "matrix", "cal")}


def parse_accepted(text):
    """Parse the accepted-items file. Raises ValueError naming the bad line."""
    entries = []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        tokens = line.split()
        try:
            year, date_key, kind = int(tokens[0]), tokens[1], tokens[2]
        except (IndexError, ValueError):
            raise ValueError(f"accepted file line {n}: expected 'YEAR M/D KIND ...': {raw}")
        if kind not in ACCEPTED_KINDS:
            raise ValueError(f"accepted file line {n}: kind must be one of "
                             f"{sorted(ACCEPTED_KINDS)}: {raw}")
        if not re.fullmatch(r'\d{1,2}/\d{1,2}', date_key):
            raise ValueError(f"accepted file line {n}: date must be M/D: {raw}")
        state, rest = {}, []
        for i, tok in enumerate(tokens[3:], 3):
            key, eq, value = tok.partition('=')
            if eq and key in ACCEPTED_KINDS[kind] and not rest:
                state[key] = [] if value.lower() == 'none' else sorted(
                    v for v in value.split(',') if v)
            else:
                rest = tokens[i:]
                break
        missing = [k for k in ACCEPTED_KINDS[kind] if k not in state]
        if missing:
            raise ValueError(f"accepted file line {n}: missing {missing}: {raw}")
        entries.append({'year': year, 'date': date_key, 'kind': kind, 'state': state,
                        'reason': ' '.join(rest), 'line': line})
    return entries


def _accepted_match(entries, kind, date_key, state):
    """First accepted entry whose kind, date and every state key match."""
    for e in entries:
        if e['kind'] != kind or e['date'] != date_key:
            continue
        if all(e['state'].get(k) == v for k, v in state.items()):
            return e
    return None


def compare_systems(gig_db, avail_matrix, master_cal=None,
                    matrix_backups=None, cal_backups=None, output=None,
                    gig_secondary=None, matrix_columns=None, accepted=None):
    """
    Compare all systems and generate discrepancy report.

    Args:
        gig_db: dict { "M/D": ["DJ1", ...] } — from text file
        avail_matrix: dict { "M/D": ["DJ1", ...] } — bookings from Sheets
        master_cal: dict { "M/D": ["DJ1", ...] } or None — bookings from calendar
        matrix_backups: dict { "M/D": ["DJ1", ...] } or None — backups from Sheets
        cal_backups: dict { "M/D": ["DJ1", ...] } or None — backups from calendar
        output: file object or None (prints to stdout)
        gig_secondary: dict { "M/D": ["DJ", ...] } or None — rostered DJ2 names
            from the gig db. Applied explain-not-demand: a DJ2 person is added to
            the gig-db set for a date only when the matrix also lists them that
            date. Absent from the matrix = roadie -> ignored (no false flag).
        matrix_columns: set of names that have a column in this year's matrix, or
            None. A calendar backup who has no column (Alan Do, a roadie who
            backs up in emergencies) can never be marked BACKUP in the matrix,
            so those entries are listed under the backup section instead of
            counted as mismatches. Unknown "?XX" codes are still compared.
        accepted: list from parse_accepted(), already filtered to this year, or
            None. A discrepancy whose exact state matches an entry is listed
            under ACCEPTED and left out of the counts; entries that match
            nothing are reported so the file can be cleaned up.
    """
    accepted = accepted or []
    accepted_hits = []   # (entry, kind, date, state)
    gig_secondary = gig_secondary or {}
    out = output or sys.stdout

    def write(text=""):
        print(text, file=out)

    has_calendar = master_cal is not None

    write("=" * 70)
    write("BOOKING SYSTEM COMPARISON REPORT")
    write(f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    write("=" * 70)
    write()

    # Statistics
    write("STATISTICS")
    write("-" * 70)
    # These are DJ-entry counts, not event counts. The Gig DB line counts one
    # DJ1 per record (≈ events); the Matrix and Calendar count every DJ on a
    # date, so a multi-DJ event tallies more than once. Totals differing is
    # expected, not a discrepancy — the per-date checks below are the real signal.
    gig_count = sum(len(djs) for djs in gig_db.values())
    matrix_count = sum(len(djs) for djs in avail_matrix.values())
    write(f"  Gig Database:        {gig_count} events on {len(gig_db)} dates (DJ1 per record)")
    write(f"  Availability Matrix: {matrix_count} DJ entries on {len(avail_matrix)} dates")
    if has_calendar:
        cal_count = sum(len(djs) for djs in master_cal.values())
        write(f"  Master Calendar:     {cal_count} DJ entries on {len(master_cal)} dates")
        write("  (matrix/calendar count each DJ on an event; totals differ by design)")
    else:
        write("  (matrix counts each DJ on an event; differs from the event count by design)")
    write()

    # All unique dates, sorted chronologically
    all_date_keys = set(gig_db.keys()) | set(avail_matrix.keys())
    if has_calendar:
        all_date_keys |= set(master_cal.keys())

    def date_sort_key(d):
        parts = d.split('/')
        return (int(parts[0]), int(parts[1]))

    all_dates = sorted(all_date_keys, key=date_sort_key)

    # Find discrepancies
    issues = []
    for date_key in all_dates:
        matrix_djs = sorted(set(avail_matrix.get(date_key, [])))

        # Start from DJ1, then add any rostered DJ2 the matrix confirms for the
        # date (explain-not-demand). A DJ2 name the matrix doesn't list is a
        # roadie (or an owner roadying) and is left out.
        gig_set = set(gig_db.get(date_key, []))
        matrix_set = set(matrix_djs)
        for dj in gig_secondary.get(date_key, []):
            if dj in matrix_set:
                gig_set.add(dj)
        gig_djs = sorted(gig_set)

        cal_djs = sorted(set(master_cal.get(date_key, []))) if has_calendar else None

        if has_calendar:
            # A DJ2 helper (setup/teardown) goes in the calendar title so the
            # time is blocked, but isn't BOOKED in the matrix. Explained when
            # the matrix holds their day as BACKUP; free in the matrix still
            # flags. Compare without them, but report the calendar as it is.
            held = set((matrix_backups or {}).get(date_key, []))
            helpers = {dj for dj in gig_secondary.get(date_key, [])
                       if dj in held and dj not in matrix_set}
            cal_cmp = sorted(set(cal_djs) - helpers)
            all_match = (gig_djs == matrix_djs == cal_cmp)
        else:
            all_match = (gig_djs == matrix_djs)

        if not all_match:
            issue = {
                'date': date_key,
                'gig_db': gig_djs,
                'avail_matrix': matrix_djs,
            }
            if has_calendar:
                issue['master_cal'] = cal_djs
            state = {'gigdb': gig_djs, 'matrix': matrix_djs}
            if has_calendar:
                state['cal'] = cal_djs
            hit = _accepted_match(accepted, 'booking', date_key, state)
            if hit:
                accepted_hits.append((hit, 'booking', date_key, state))
            else:
                issues.append(issue)

    # Status. No early return: the backup comparison below must still run
    # (it used to be skipped on a clean booking week, hiding backup drift).
    if not issues:
        write("STATUS: ALL SYSTEMS IN SYNC")
    else:
        write(f"STATUS: {len(issues)} DISCREPANCY(IES) FOUND")
    write("=" * 70)
    write()

    # Categorize issues
    missing_from_matrix = []
    missing_from_gig_db = []
    missing_from_calendar = []
    dj_mismatches = []

    for issue in issues:
        gig_set = set(issue['gig_db'])
        matrix_set = set(issue['avail_matrix'])
        cal_set = set(issue.get('master_cal', [])) if has_calendar else set()

        # Determine what kind of discrepancy
        in_gig_not_matrix = gig_set - matrix_set
        in_matrix_not_gig = matrix_set - gig_set

        if in_gig_not_matrix and not in_matrix_not_gig and not issue['avail_matrix']:
            missing_from_matrix.append(issue)
        elif in_matrix_not_gig and not in_gig_not_matrix and not issue['gig_db']:
            missing_from_gig_db.append(issue)
        else:
            dj_mismatches.append(issue)

        if has_calendar:
            in_gig_not_cal = gig_set - cal_set
            if in_gig_not_cal and not cal_set:
                missing_from_calendar.append(issue)

    # Report: Missing from Matrix
    if missing_from_matrix:
        write(f"MISSING FROM AVAILABILITY MATRIX ({len(missing_from_matrix)} dates)")
        write("-" * 70)
        write("These are in the Gig Database but not marked BOOKED in the matrix:")
        write()
        for issue in missing_from_matrix:
            write(f"  {issue['date']:>8}  Gig DB: {', '.join(issue['gig_db'])}")
        write()

    # Report: Missing from Gig DB
    if missing_from_gig_db:
        write(f"MISSING FROM GIG DATABASE ({len(missing_from_gig_db)} dates)")
        write("-" * 70)
        write("These are in the Availability Matrix but not in the Gig Database:")
        write()
        for issue in missing_from_gig_db:
            write(f"  {issue['date']:>8}  Matrix: {', '.join(issue['avail_matrix'])}")
        write()

    # Report: Missing from Calendar
    if has_calendar and missing_from_calendar:
        already_reported = set(i['date'] for i in dj_mismatches)
        cal_only = [i for i in missing_from_calendar if i['date'] not in already_reported]
        if cal_only:
            write(f"MISSING FROM MASTER CALENDAR ({len(cal_only)} dates)")
            write("-" * 70)
            write("These are in the Gig Database but not on the calendar:")
            write()
            for issue in cal_only:
                write(f"  {issue['date']:>8}  Gig DB: {', '.join(issue['gig_db'])}")
            write()

    # Report: DJ Mismatches (the investigation items)
    if dj_mismatches:
        write(f"DJ ASSIGNMENT MISMATCHES ({len(dj_mismatches)} dates)")
        write("-" * 70)
        write("These dates have different DJs across systems:")
        write()
        for issue in dj_mismatches:
            write(f"  {issue['date']:>8}")
            write(f"           Gig DB:  {', '.join(issue['gig_db']) if issue['gig_db'] else '[MISSING]'}")
            write(f"           Matrix:  {', '.join(issue['avail_matrix']) if issue['avail_matrix'] else '[MISSING]'}")
            if has_calendar and 'master_cal' in issue:
                write(f"           Cal:     {', '.join(issue['master_cal']) if issue['master_cal'] else '[MISSING]'}")
            write()

    # =====================================================================
    # BACKUP DJ COMPARISON (Matrix vs Calendar only)
    # =====================================================================
    backup_issues = []
    no_column = []   # (date, [names]) calendar backups with no matrix column
    if matrix_backups is not None and cal_backups is not None:
        all_backup_dates = set(matrix_backups.keys()) | set(cal_backups.keys())
        for date_key in sorted(all_backup_dates, key=date_sort_key):
            m_backups = sorted(set(matrix_backups.get(date_key, [])))
            c_backups = sorted(set(cal_backups.get(date_key, [])))
            if matrix_columns is not None:
                skipped = [b for b in c_backups
                           if b not in matrix_columns and not b.startswith('?')]
                if skipped:
                    no_column.append((date_key, skipped))
                    c_backups = [b for b in c_backups if b not in skipped]
            if m_backups != c_backups:
                state = {'matrix': m_backups, 'cal': c_backups}
                hit = _accepted_match(accepted, 'backup', date_key, state)
                if hit:
                    accepted_hits.append((hit, 'backup', date_key, state))
                    continue
                backup_issues.append({
                    'date': date_key,
                    'matrix': m_backups,
                    'calendar': c_backups,
                })

        if backup_issues:
            write(f"BACKUP DJ MISMATCHES ({len(backup_issues)} dates)")
            write("-" * 70)
            write("Backup assignments differ between Matrix and Calendar:")
            write()
            for issue in backup_issues:
                write(f"  {issue['date']:>8}")
                write(f"           Matrix:  {', '.join(issue['matrix']) if issue['matrix'] else '[NONE]'}")
                write(f"           Cal:     {', '.join(issue['calendar']) if issue['calendar'] else '[NONE]'}")
                write()
        else:
            write("BACKUP DJs: Matrix and Calendar are in sync")
            write()

        if no_column:
            write("Calendar backups with no Matrix column (not compared):")
            for date_key, names in no_column:
                write(f"  {date_key:>8}  {', '.join(names)}")
            write()

    if accepted_hits:
        write(f"ACCEPTED ({len(accepted_hits)} items, not counted; from the accepted file)")
        write("-" * 70)
        for entry, kind, date_key, state in accepted_hits:
            shown = "  ".join(f"{k}={','.join(v) if v else 'none'}" for k, v in state.items())
            write(f"  {date_key:>8}  {kind:<8} {shown}")
            write(f"           {entry['reason']}")
        write()
    stale = [e for e in accepted if not any(h[0] is e for h in accepted_hits)]
    if stale:
        write("Accepted lines that no longer match anything (remove from the file):")
        for e in stale:
            write(f"  {e['line']}")
        write()

    write("=" * 70)
    total_issues = len(issues) + len(backup_issues)
    summary = (f"SUMMARY: {len(issues)} booking discrepancy(ies), "
               f"{len(backup_issues)} backup discrepancy(ies)")
    if accepted:
        summary += f", {len(accepted_hits)} accepted"
    write(summary)
    systems = "Gig DB + Matrix"
    if has_calendar:
        systems += " + Calendar"
    write(f"Systems compared: {systems}")
    write("=" * 70)


# =============================================================================
# MAIN
# =============================================================================

def main():
    parser = argparse.ArgumentParser(
        description="Compare DJ booking systems for discrepancies",
        epilog="Example: python3 booking_comparator.py --year 2026",
    )
    parser.add_argument("gig_db_file", nargs="?", default=None,
                        help="Path to gig database text file (default: fetch live from endpoint)")
    parser.add_argument("--year", required=True, help="Year to compare (e.g., 2026)")
    parser.add_argument("--no-calendar", action="store_true",
                        help="Skip master calendar comparison")
    parser.add_argument("--output", "-o", help="Save report to file (default: print to console)")
    parser.add_argument("--accepted", metavar="FILE",
                        help="Hand-written list of discrepancies to list but not count "
                             "(see parse_accepted for the format)")

    args = parser.parse_args()

    accepted = None
    if args.accepted:
        with open(args.accepted) as f:
            accepted = [e for e in parse_accepted(f.read()) if e['year'] == int(args.year)]

    print(f"\nBOOKING COMPARATOR — {args.year}")
    print("=" * 50)

    # 1. Fetch gig database — live endpoint by default, text file as fallback
    # Text-file fallback has no DJ2 column, so its secondary map is empty.
    gig_secondary = {}
    if args.gig_db_file:
        # Manual text file specified
        if not os.path.exists(args.gig_db_file):
            print(f"Error: File not found: {args.gig_db_file}")
            sys.exit(1)
        print(f"\n[1/3] Reading gig database from {args.gig_db_file}...")
        gig_db = parse_gig_db(args.gig_db_file, args.year)
    else:
        # Fetch live from JSON endpoint
        print(f"\n[1/3] Fetching gig database from bigfundj.com...")
        gig_db, gig_secondary = fetch_gig_db_json(args.year)
        if gig_db is None:
            print("  Falling back to local gig_db.txt...")
            if os.path.exists("gig_db.txt"):
                gig_db = parse_gig_db("gig_db.txt", args.year)
                gig_secondary = {}
            else:
                print("  Error: No gig_db.txt found either. Cannot continue.")
                sys.exit(1)

    gig_count = sum(len(v) for v in gig_db.values())
    print(f"  Found {gig_count} bookings on {len(gig_db)} dates")

    # 2. Fetch availability matrix from Google Sheets
    print(f"\n[2/3] Fetching availability matrix from Google Sheets...")
    avail_matrix, matrix_backups = fetch_availability_matrix(args.year)

    # 3. Fetch master calendar via CalDAV
    master_cal = None
    cal_backups = None
    if not args.no_calendar:
        print(f"\n[3/3] Fetching master calendar via CalDAV...")
        master_cal, cal_backups = fetch_master_calendar(args.year)
    else:
        print(f"\n[3/3] Skipping master calendar (--no-calendar)")

    # 4. Compare and report
    print(f"\nComparing systems...\n")

    # Auto-generate output filename: MM-DD-YYYY - Systems crosscheck.txt
    if not args.output:
        today = datetime.now().strftime("%m-%d-%Y")
        args.output = f"{today} - Systems crosscheck.txt"

    # Names with a column in this year's matrix (Date/TBA/AAG are not people)
    columns = COLUMN_MAPS.get(int(args.year))
    matrix_columns = set(columns) - {"Date", "TBA", "AAG"} if columns else None

    # Always print to console AND save to file
    compare_systems(gig_db, avail_matrix, master_cal,
                    matrix_backups, cal_backups, gig_secondary=gig_secondary,
                    matrix_columns=matrix_columns, accepted=accepted)

    with open(args.output, 'w') as f:
        compare_systems(gig_db, avail_matrix, master_cal,
                        matrix_backups, cal_backups, output=f,
                        gig_secondary=gig_secondary, matrix_columns=matrix_columns,
                        accepted=accepted)
    print(f"\nReport saved to: {args.output}")


if __name__ == "__main__":
    main()
