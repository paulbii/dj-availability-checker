"""
DJ Availability Checker - Core Logic Module
This module contains all the booking rules and availability logic.
Shared by both terminal and Streamlit interfaces.
"""

import gspread
from google.oauth2.service_account import Credentials
from datetime import datetime, timedelta
import calendar
import time
from googleapiclient.discovery import build
import html
import re
import requests
from dataclasses import dataclass
from functools import lru_cache
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

# Global variable to track when cache was first populated
_cache_first_used = None
from functools import lru_cache
from concurrent.futures import ThreadPoolExecutor, as_completed

# Global variables and setup
SCOPE = [
    "https://spreadsheets.google.com/feeds",
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.file",
    "https://www.googleapis.com/auth/drive"
]

SPREADSHEET_ID = '1lXwHECkQJy7h87L5oKbo0hDTpalDgKFTbBQJ4pIerFo'
INQUIRIES_SPREADSHEET_ID = '1ng-OytB9LJ8Fmfazju4cfFJRRa6bqfRIZA8GYEWhJRs'
INQUIRIES_SHEET_NAME = 'Form Responses 1'

# Gig Database API
GIG_DATABASE_URL = 'https://database.bigfundj.com/bigfunadmin/availabilityjson.php'
GIG_DATABASE_MD_URL = 'https://database.bigfundj.com/bigfunadmin/availabilityMDjson.php'

# Year-specific column definitions
COLUMNS_2025 = {
    "A": "Date",
    "D": "Henry",
    "E": "Woody",
    "F": "Paul",
    "G": "Stefano",
    "H": "Felipe",
    "I": "TBA",
    "K": "Stephanie"
}

COLUMNS_2026 = {
    "A": "Date",
    "D": "Henry",
    "E": "Woody",
    "F": "Paul",
    "G": "Stefano",
    "H": "Felipe",
    "I": "TBA",
    "K": "Stephanie",
    "L": "AAG"
}

COLUMNS_2027 = {
    "A": "Date",
    "D": "Henry",
    "E": "Woody",
    "F": "Paul",
    "G": "Stefano",
    "H": "Stephanie",
    "I": "TBA",
    "J": "AAG",
    "L": "Felipe"
}

# DJ name mapping (API full names to short names used in app)
DJ_NAME_MAP = {
    "henry": "Henry",
    "paul": "Paul",
    "stefano": "Stefano",
    "woody": "Woody",
    "felipe": "Felipe",
    "stephanie": "Stephanie"
}

# DJ initials for calendar title bracket notation (e.g., [HK] for Henry)
DJ_INITIALS = {
    "Henry": "HK",
    "Woody": "WM",
    "Paul": "PB",
    "Stefano": "SB",
    "Felipe": "FS",
    "Stephanie": "SD",
    "Alan": "AD",        # roadie; emergency backup only, no Matrix column
    "Unknown": "UP",
}

# =============================================================================
# STATUS COLOR PALETTE — single source of truth for all three surfaces
# (terminal via 256-color, web via HTML spans, GUI mirrors these hexes in CSS).
# One color = one meaning.
# =============================================================================
PALETTE = {
    "green":  "#55ff55",  # available to book
    "blue":   "#5555ff",  # can backup
    "red":    "#ff5555",  # BOOKED / full (hard no)
    "amber":  "#ffb454",  # SETUP primary (committed, but a setup not a sale)
    "violet": "#c792ff",  # SETUP helper (could take a paying event, review)
    "yellow": "#ffff55",  # caution: [MAYBE] / warnings
    "gold":   "#ffd479",  # INQUIRIES (not booked)
    "cyan":   "#55ffff",  # info (cache / gig-db notices)
    "accent": "#4fc3f7",  # headings
    "dim":    "#8892a4",  # dead-ends (OUT/MAXED/N-A) — recede
}


def hex_to_ansi256(hexstr):
    """Nearest xterm-256 color index for a #rrggbb hex (closest-safe terminal
    match; works in every terminal incl. Terminal.app, unlike 24-bit truecolor)."""
    h = hexstr.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    # Near-gray → use the 24-step grayscale ramp (232-255) for a cleaner match.
    if max(r, g, b) - min(r, g, b) < 16:
        gray = round((((r + g + b) / 3) - 8) / 10)
        return 232 + min(23, max(0, gray))
    levels = [0, 95, 135, 175, 215, 255]
    nearest = lambda c: min(range(6), key=lambda i: abs(levels[i] - c))
    return 16 + 36 * nearest(r) + 6 * nearest(g) + nearest(b)


def term_color(name, enabled=True):
    """ANSI 256-color foreground escape for a palette name ('' if disabled)."""
    if not enabled or name not in PALETTE:
        return ""
    return f"\033[38;5;{hex_to_ansi256(PALETTE[name])}m"


def html_color(name, text):
    """Wrap text in an inline HTML span using the palette hex (for Streamlit).
    Text is HTML-escaped, so venue/client names with & or < render safely."""
    hexv = PALETTE.get(name, PALETTE["dim"])
    return f'<span style="color:{hexv}">{html.escape(str(text))}</span>'


# DJ email addresses (all follow firstname@bigfundj.com pattern)
DJ_EMAILS = {
    "Henry": "henry@bigfundj.com",
    "Woody": "woody@bigfundj.com",
    "Paul": "paul@bigfundj.com",
    "Stefano": "stefano@bigfundj.com",
    "Felipe": "felipe@bigfundj.com",
    "Stephanie": "stephanie@bigfundj.com",
}

# DJ phone numbers (main BIG FUN line + individual extensions)
DJ_PHONES = {
    "Henry": "1-800-924-4386 ext. 702",
    "Woody": "1-800-924-4386 ext. 703",
    "Stefano": "1-800-924-4386 ext. 706",
    "Paul": "1-800-924-4386 ext. 707",
    "Stephanie": "1-800-924-4386 ext. 723",
    "Felipe": "1-800-924-4386 ext. 727",
}

# Reverse lookup: initials -> full display name (with last names)
DJ_FULL_NAMES = {
    "HK": "Henry Kim",
    "WM": "Woody Miraglia",
    "PB": "Paul Burchfield",
    "SB": "Stefano Bortolin",
    "FS": "Felipe Silva",
    "SD": "Stephanie",
    "AD": "Alan Do",
}

# Backup payment categories
# =============================================================================
# IMAP (Paul's love2tap mailbox, hosted on Fastmail)
# =============================================================================
# Used by the booking email folder (gig_booking_manager, assign_dj) and the
# Potential-folder triage (potential_availability). Host and login are not
# secrets; the app password lives in Keychain as bigfun-imap / paul
# (see ~/EA/references/secrets-management.md). mail.love2tap.com stopped
# serving IMAP in autumn 2026 (it now resolves to a Fastmail redirect host),
# which is why the host is Fastmail's directly.
IMAP_HOST = "imap.fastmail.com"
IMAP_PORT = 993
IMAP_USERNAME = "paul@love2tap.com"
IMAP_KEYCHAIN_SERVICE = "bigfun-imap"
IMAP_KEYCHAIN_ACCOUNT = "paul"


def load_imap_credentials(get_password=None):
    """
    {host, port, username, password} for Paul's mailbox, or None when the
    Keychain entry is missing or empty. get_password is injectable for tests.
    """
    if get_password is None:
        import keyring
        get_password = lambda: keyring.get_password(IMAP_KEYCHAIN_SERVICE, IMAP_KEYCHAIN_ACCOUNT)
    password = get_password()
    if not password:
        return None
    return {"host": IMAP_HOST, "port": IMAP_PORT, "username": IMAP_USERNAME, "password": password}


PAID_BACKUP_DJS = {"Stefano", "Felipe", "Stephanie"}
UNPAID_BACKUP_DJS = {"Henry", "Woody", "Paul"}

# Column mappings per year (1-indexed for gspread compatibility)
# Derived from the letter-based COLUMNS_20XX maps above
def _letter_to_index(letter):
    return ord(letter) - ord('A') + 1

COLUMN_MAPS = {
    2025: {label: _letter_to_index(col) for col, label in COLUMNS_2025.items()},
    2026: {label: _letter_to_index(col) for col, label in COLUMNS_2026.items()},
    2027: {label: _letter_to_index(col) for col, label in COLUMNS_2027.items()},
}

# DJs eligible for backup consideration per year
BACKUP_ELIGIBLE_DJS = {
    2025: ["Henry", "Woody", "Paul", "Stefano", "Felipe", "Stephanie"],
    2026: ["Henry", "Woody", "Paul", "Stefano", "Felipe"],
    2027: ["Henry", "Woody", "Paul", "Stefano", "Stephanie", "Felipe"],
}

# All recognized cell values in the availability matrix (lowercase).
# If a cell contains a value not in this set, the system treats the DJ as
# unavailable and warns — preventing typos from silently counting as "available".
KNOWN_CELL_VALUES = {
    "booked", "backup", "out", "maxed", "reserved", "stanford",
    "ok", "ok to backup", "dad", "last", "aag", "wedfaire", "setup",
}


def _warn_unknown_value(dj_name, value, context="check_dj_availability"):
    """Print a warning when an unrecognized cell value is encountered."""
    print(f'  ⚠️  Unknown matrix value for {dj_name}: "{value}" (in {context}) — treating as unavailable')


# =============================================================================
# SHARED UTILITY FUNCTIONS
# Used by dj_core, gig_booking_manager, check_dj, and dj_app
# =============================================================================

def get_dj_short_name(full_name):
    """Map FileMaker full name to short name. Returns 'Unassigned' or 'Unknown' for special cases."""
    if not full_name or full_name.strip() == "":
        return "Unknown"
    if full_name.strip().lower() == "unassigned":
        return "Unassigned"
    first_name = full_name.strip().split()[0].lower()
    return DJ_NAME_MAP.get(first_name, "Unknown")


def get_dj_initials(short_name):
    """Get DJ initials for calendar title bracket notation."""
    return DJ_INITIALS.get(short_name, "UP")


def get_unassigned_initials(dj2_full_name):
    """For unassigned bookings, initials are U + DJ2's first initial."""
    if not dj2_full_name or dj2_full_name.strip() == "":
        return "UP"
    first_name = dj2_full_name.strip().split()[0]
    return f"U{first_name[0].upper()}"


def date_to_sheet_format(date_obj):
    """Convert a date to the availability matrix format: 'Sat 2/21'."""
    day_abbr = date_obj.strftime("%a")
    month_day = f"{date_obj.month}/{date_obj.day}"
    return f"{day_abbr} {month_day}"


def get_default_cell_value(dj_name, date_obj):
    """
    Return the default cell value for a DJ on a given date.
    Matches the spreadsheet formulas:
      - Woody:    weekends -> OUT, weekdays -> ""
      - Stefano:  weekdays (Mon-Fri) and Sundays -> OUT, Saturdays -> ""
      - Felipe:   weekdays (Mon-Fri) -> OUT, weekends -> ""
      - Others:   always ""
    """
    weekday = date_obj.weekday()  # 0=Monday, 6=Sunday
    is_weekend = weekday >= 5     # Saturday=5, Sunday=6

    if dj_name == "Woody":
        return "OUT" if is_weekend else ""

    if dj_name == "Stefano":
        # OUT on weekdays (Mon-Fri) and Sunday, blank on Saturday
        if weekday == 5:  # Saturday
            return ""
        return "OUT"

    if dj_name == "Felipe":
        return "OUT" if not is_weekend else ""

    # Henry, Paul, Stephanie -- always blank
    return ""


def strip_preference_tag(client_name):
    """
    Remove Paul's DJ-preference tag from the front of a client name.
    "ⓅHK-Jane Smith and Jim Williams" → "Jane Smith and Jim Williams"
    "ⓅHK/PB-Jane Smith and Jim Williams" → "Jane Smith and Jim Williams"
    Untagged names pass through unchanged.
    """
    return re.sub(r"^Ⓟ[A-Z/]+\s*-\s*", "", client_name)


def extract_client_first_names(client_name):
    """
    Extract first names for calendar title.
    Couples: "Anya Hee and Hilal Ahmad" → "Anya and Hilal"
    Non-couples: "Bird Family Seder" → "Bird Family Seder"
    A non-breaking space binds a two-word first name (Gig DB convention):
    "Frankie Lee and Wen\xa0Wen Zhang" → "Frankie and Wen Wen"
    """
    if " and " not in client_name:
        return client_name
    parts = client_name.split(" and ", 1)
    # Regular spaces only: split() with no argument also breaks on the NBSP.
    left_words = [w for w in parts[0].split(" ") if w]
    right_words = [w for w in parts[1].split(" ") if w]
    if len(left_words) >= 2 and len(right_words) >= 2:
        return f"{left_words[0]} and {right_words[0]}".replace("\xa0", " ")
    return client_name


def parse_tba_value(tba_str):
    """
    Parse TBA column value and return the number of TBA bookings.
    '' → 0, 'BOOKED' → 1, 'BOOKED x 2' → 2, 'AAG' → 1,
    'BOOKED, AAG' → 2, 'BOOKED x 2, AAG' → 3
    """
    if not tba_str or tba_str.strip() == "":
        return 0
    count = 0
    parts = [p.strip() for p in tba_str.split(",")]
    for part in parts:
        if part.upper() == "AAG":
            count += 1
        elif part.upper() == "BOOKED":
            count += 1
        elif part.upper().startswith("BOOKED X "):
            try:
                count += int(part.upper().replace("BOOKED X ", ""))
            except ValueError:
                count += 1
    return count


def is_paid_backup(dj_name):
    """Returns True if the DJ gets paid for backup duty."""
    return dj_name in PAID_BACKUP_DJS


def calculate_arrival_offset(sound_type, has_ceremony):
    """
    Calculate DJ arrival offset in minutes.
    Priority: Quad → No Main Sound → Standard w/ ceremony → Standard w/o ceremony.
    """
    sound_lower = (sound_type or "").lower()
    if "quad" in sound_lower:
        return 120
    if "no main sound" in sound_lower:
        return 90 if has_ceremony else 60
    return 120 if has_ceremony else 90


def convert_times_to_24h(start_str, end_str):
    """
    Convert 12-hour times (no AM/PM) to 24-hour (hour, minute) tuples.

    When the event crosses a 12 and ends between 12:00 and 2:00, the start
    decides noon vs midnight (Henry's report of every such event 2023-2026,
    43 events, 41 read correctly):
      - Start 8:00 or earlier: evening → start PM, end after midnight, capped 23:59
      - Start after 8:00: morning → start AM, end at noon or early afternoon
    Known misses: a 10pm-1am event, and a morning that starts at 8:00 sharp.

    Everything else:
      - Start > End numerically: crosses noon → start AM, end PM
      - Start ≤ End: both PM
    """
    def parse_hm(t):
        parts = t.strip().split(":")
        h = int(parts[0])
        m = int(parts[1]) if len(parts) > 1 else 0
        return h, m

    start_h, start_m = parse_hm(start_str)
    end_h, end_m = parse_hm(end_str)

    start_val = start_h * 60 + start_m
    end_val = end_h * 60 + end_m

    crosses_12 = (end_h == 12 and start_h < 12) or (start_val > end_val and start_h != 12)
    ends_12_to_2 = end_h == 12 or end_val <= 2 * 60

    if crosses_12 and ends_12_to_2:
        if start_val <= 8 * 60:
            start_24h = start_h + 12
            end_24h = 23
            end_m = 59
        else:
            start_24h = start_h
            end_24h = 12 if end_h == 12 else end_h + 12
    elif end_h == 12 and end_m == 0:
        start_24h = start_h + 12 if start_h != 12 else 12
        end_24h = 23
        end_m = 59
    elif start_val > end_val:
        start_24h = start_h
        end_24h = end_h + 12 if end_h != 12 else 12
    elif end_h == 12 and start_h < 12:
        start_24h = start_h
        end_24h = 12
    else:
        start_24h = start_h + 12 if start_h != 12 else 12
        end_24h = end_h + 12 if end_h != 12 else 12

    if end_24h >= 24:
        end_24h = 23
        end_m = 59

    return (start_24h, start_m), (end_24h, end_m)


def calculate_event_times(booking):
    """
    Calculate calendar event start and end times.

    Special case - Nestldown full events:
    - 6-hour event → 9-hour calendar (extend 1:40 before, 1:20 after)
    - 7-hour event → 10-hour calendar (extend 1:40 before, 1:20 after)
    - 3-hour event (minimony) → use normal rules

    Normal rules:
    - Start = event start - arrival offset (90 or 120 minutes)
    - End = event end + 60 minutes (teardown), capped at 23:59

    Setup days (Event Type = Setup): no padding either side. The Gig DB
    start is the arrival time and the end is when everyone leaves, so the
    calendar event is exactly start to end (Paul, 2026-09-22; before that
    only the end was unpadded).
    """
    if not booking["start_time"] or not booking["end_time"]:
        return None, None

    (start_h, start_m), (end_h, end_m) = convert_times_to_24h(
        booking["start_time"], booking["end_time"]
    )

    start_dt = booking["date"].replace(hour=start_h, minute=start_m)
    end_dt = booking["date"].replace(hour=end_h, minute=end_m)

    # Calculate event duration in hours
    event_duration_hours = (end_dt - start_dt).total_seconds() / 3600

    # Check for Nestldown special case
    venue_name = booking.get("venue_name", "")
    is_nestldown = "nestldown" in venue_name.lower()

    if is_nestldown and event_duration_hours in [6.0, 7.0]:
        # Nestldown full event: extend 1:40 before, 1:20 after
        cal_start = start_dt - timedelta(minutes=100)
        cal_end = end_dt + timedelta(minutes=80)
    else:
        # Normal rules
        arrival_offset = calculate_arrival_offset(
            booking["sound_type"], booking["has_ceremony"]
        )
        cal_start = start_dt - timedelta(minutes=arrival_offset)
        cal_end = end_dt + timedelta(minutes=60)

    if booking.get("event_type", "").strip().lower() == "setup":
        cal_start, cal_end = start_dt, end_dt

    midnight = booking["date"].replace(hour=23, minute=59)
    if cal_end > midnight:
        cal_end = midnight

    return cal_start, cal_end


# AAG reservations (Paul, 2026-11-11). RESERVED in a DJ's column plus names in
# the AAG couple column = that DJ is reserved for an Allied Arts Guild wedding
# Tiana has told us about but not handed off. RESERVED with no couple is an
# ordinary hold; RESERVED in the AAG column is Tiana holding the date, no DJ yet.
# Kept out of COLUMNS_* on purpose: loops over those treat every column not in
# their skip list as a DJ.
AAG_COUPLE_COLUMN = {"2027": "K"}


def aag_couple_from_row(row_values, year):
    """The AAG couple names from a raw Matrix row (list of cell values), or ''."""
    col = AAG_COUPLE_COLUMN.get(str(year))
    if not col:
        return ""
    i = ord(col) - ord("A")
    return row_values[i].strip() if i < len(row_values) and row_values[i] else ""


def aag_couple_column_index(year):
    """1-indexed Matrix column of the AAG couple names, or None that year."""
    col = AAG_COUPLE_COLUMN.get(str(year))
    return _letter_to_index(col) if col else None


def aag_couple_matches(aag_couple, client_display):
    """True when the AAG couple names and the booking's first names are the
    same people: "Coleen and Keigo" vs "Coleen and Keigo", any order."""
    def names(text):
        return {w.strip().lower() for w in re.split(r"\s+and\s+|&|,", text or "") if w.strip()}
    return bool(aag_couple) and names(aag_couple) == names(client_display)


def aag_reserved_dj(selected_data, aag_couple):
    """The DJ reserved for the date's AAG couple, or None."""
    if not aag_couple:
        return None
    for name, value in selected_data.items():
        if name in ("Date", "TBA", "AAG"):
            continue
        if str(value or "").replace(" (BOLD)", "").strip().upper() == "RESERVED":
            return name
    return None


def aag_column_text(value, selected_data, aag_couple):
    """The AAG column as displayed: 'RESERVED (Brian and Ariana)' when the
    couple is Tiana's and no DJ holds it yet, else the cell as is."""
    value = str(value or "")
    if aag_couple and "reserved" in value.lower() and not aag_reserved_dj(selected_data, aag_couple):
        return f"{value} ({aag_couple})"
    return value


def reserved_label(dj_name, aag_couple=""):
    """'Paul (RESERVED)' or 'Paul (RESERVED, AAG: Kelly and Ryan)'."""
    return f"{dj_name} (RESERVED, AAG: {aag_couple})" if aag_couple else f"{dj_name} (RESERVED)"


def is_reserved_label(label):
    """True for a booked_djs entry made by reserved_label()."""
    return "(RESERVED)" in label or "(RESERVED, AAG:" in label


def get_columns_for_year(year):
    """Get the appropriate column mapping for the given year"""
    if year == "2027":
        return COLUMNS_2027
    elif year == "2026":
        return COLUMNS_2026
    else:
        return COLUMNS_2025


def get_fully_booked_dates(year, service, spreadsheet, spreadsheet_id, start_date=None, end_date=None):
    """
    Get all dates with zero available spots (fully booked).
    Optimized to avoid rate limits by fetching all data in bulk.
    
    Args:
        year: Sheet name (e.g., "2026", "2027")
        service: Google Sheets API service
        spreadsheet: Spreadsheet object
        spreadsheet_id: ID of the spreadsheet
        start_date: Optional datetime to filter from (inclusive)
        end_date: Optional datetime to filter to (inclusive)
    
    Returns:
        List of dicts with date info and booking details for fully booked dates
    """
    # Use the bulk fetch function
    all_data = get_bulk_availability_data(year, service, spreadsheet, spreadsheet_id, start_date, end_date)
    
    if all_data is None:
        return None
    
    # Filter for fully booked dates only
    fully_booked = []
    for date_info in all_data:
        if date_info['availability']['available_spots'] == 0:
            fully_booked.append(date_info)
    
    return fully_booked


def get_bulk_availability_data(year, service, spreadsheet, spreadsheet_id, start_date=None, end_date=None):
    """
    Fetch all availability data in bulk (2 API calls total).
    This is the optimized function that avoids rate limits.
    
    Args:
        year: Sheet name (e.g., "2026", "2027")
        service: Google Sheets API service
        spreadsheet: Spreadsheet object
        spreadsheet_id: ID of the spreadsheet
        start_date: Optional datetime to filter from (inclusive)
        end_date: Optional datetime to filter to (inclusive)
    
    Returns:
        List of dicts with full date info and availability for all dates in range
    """
    try:
        sheet = spreadsheet.worksheet(year)
        columns = get_columns_for_year(year)
        
        # Determine the range to fetch based on column letters
        max_col = max(columns.keys())
        range_no_sheet = f"A2:{max_col}400"  # Range without sheet name for worksheet.get()
        range_with_sheet = f"{year}!A2:{max_col}400"  # Range with sheet name for service API
        
        # Fetch all values in ONE API call
        all_values = sheet.get(range_no_sheet)
        
        # Fetch all formatting in ONE API call
        request = service.spreadsheets().get(
            spreadsheetId=spreadsheet_id,
            ranges=range_with_sheet,
            includeGridData=True
        )
        response = request.execute()
        
        # Extract formatting data
        formatting_data = []
        if 'sheets' in response and len(response['sheets']) > 0:
            if 'data' in response['sheets'][0] and len(response['sheets'][0]['data']) > 0:
                if 'rowData' in response['sheets'][0]['data'][0]:
                    formatting_data = response['sheets'][0]['data'][0]['rowData']
        
        # Get column indices
        column_indices = {label: ord(col) - ord('A') for col, label in columns.items()}
        
        # Process each row
        all_dates = []
        
        for row_idx, row_values in enumerate(all_values):
            # Skip empty rows or rows without a date
            if not row_values or len(row_values) == 0:
                continue
            
            date_str = row_values[0] if len(row_values) > 0 else ""
            if not date_str:
                continue
            
            # Parse the date
            try:
                # Date format is like "Sat 1/4" - need to add the year
                full_date_str = f"{year}-{date_str.split()[-1]}"  # Get "1/4" part
                date_obj = datetime.strptime(full_date_str, "%Y-%m/%d")
            except (ValueError, IndexError):
                continue
            
            # Apply date filters if provided
            if start_date and date_obj < start_date:
                continue
            if end_date and date_obj > end_date:
                continue
            
            # Build selected_data dict for this row
            selected_data = {}
            bold_status = {}
            
            for label, index in column_indices.items():
                if index < len(row_values):
                    cell_value = row_values[index]
                    is_bold = False
                    
                    # Check formatting if available
                    if row_idx < len(formatting_data):
                        row_format = formatting_data[row_idx].get('values', [])
                        if index < len(row_format):
                            cell_format = row_format[index]
                            if 'effectiveFormat' in cell_format:
                                is_bold = cell_format['effectiveFormat'].get('textFormat', {}).get('bold', False)
                            if 'textFormatRuns' in cell_format:
                                is_bold = is_bold or any(
                                    run.get('format', {}).get('bold', False) 
                                    for run in cell_format['textFormatRuns']
                                )
                    
                    bold_status[label] = is_bold
                    if is_bold and label != "Date":
                        selected_data[label] = f"{cell_value} (BOLD)"
                    else:
                        selected_data[label] = cell_value
                else:
                    selected_data[label] = ""
                    bold_status[label] = False
            
            # Analyze availability for this date
            availability = analyze_availability(selected_data, date_obj, year)
            
            aag_couple = aag_couple_from_row(row_values, year)

            # Build detailed DJ status lists
            booked_djs = []
            backup_assigned = []
            available_to_book = []
            available_to_backup = []
            
            # List of actual DJs (exclude Date, TBA, AAG)
            dj_names = ["Henry", "Woody", "Paul", "Stefano", "Felipe", "Stephanie"]
            
            for dj_name in dj_names:
                if dj_name not in selected_data:
                    continue
                
                value = selected_data.get(dj_name, "")
                value_str = str(value).replace(" (BOLD)", "") if value else ""
                value_lower = value_str.lower()
                is_bold = bold_status.get(dj_name, False)
                
                # Handle compound statuses like "BOOKED, BACKUP"
                statuses = [s.strip() for s in value_lower.split(',')]

                if 'booked' in statuses or 'wedfaire' in statuses or 'setup' in statuses:
                    booked_djs.append(dj_name)
                if 'backup' in statuses:
                    backup_assigned.append(dj_name)

                if 'booked' in statuses or 'backup' in statuses or 'wedfaire' in statuses or 'setup' in statuses:
                    pass  # Already handled above
                elif value_lower == "reserved":
                    booked_djs.append(reserved_label(dj_name, aag_couple))
                else:
                    # Special case: Stefano with blank cell = MAYBE (not in system but potentially available)
                    if dj_name == "Stefano" and (not value_str or value_str.strip() == ""):
                        available_to_book.append(f"{dj_name} [MAYBE]")
                        continue
                    
                    # Check availability using existing logic
                    can_book, can_backup = check_dj_availability(dj_name, value_str, date_obj, is_bold, year, warn=False)
                    if can_book:
                        available_to_book.append(dj_name)
                    elif can_backup:
                        available_to_backup.append(dj_name)
            
            # Get AAG status
            aag_status = selected_data.get("AAG", "")
            
            all_dates.append({
                'date': date_str,
                'date_obj': date_obj,
                'selected_data': selected_data,
                'bold_status': bold_status,
                'booked_djs': booked_djs,
                'backup_assigned': backup_assigned,
                'available_to_book': available_to_book,
                'available_to_backup': available_to_backup,
                'availability': availability,
                'aag_status': aag_status,
                'aag_reserved': availability.get('aag_reserved', False),
                'aag_couple': aag_couple,
            })
        
        return all_dates
        
    except gspread.exceptions.WorksheetNotFound:
        return None
    except Exception as e:
        print(f"Error fetching bulk availability data: {e}")
        return None


_TRANSIENT_API_CODES = {429, 500, 502, 503, 504}


def open_spreadsheet_with_retry(client, spreadsheet_id, max_attempts=3):
    # Streamlit Cloud cold starts occasionally land on a brief Google API
    # blip. Retry only on transient codes; PermissionError (403) and
    # SpreadsheetNotFound (404) propagate as gspread converts them.
    for attempt in range(max_attempts):
        try:
            return client.open_by_key(spreadsheet_id)
        except gspread.exceptions.APIError as e:
            status = getattr(e.response, "status_code", None)
            if status not in _TRANSIENT_API_CODES or attempt == max_attempts - 1:
                raise
            time.sleep(2 ** attempt)


def init_google_sheets_from_file(credentials_file='your-credentials.json'):
    """Initialize Google Sheets connection from credentials file"""
    creds = Credentials.from_service_account_file(credentials_file, scopes=SCOPE)
    client = gspread.authorize(creds)
    service = build('sheets', 'v4', credentials=creds)
    spreadsheet = open_spreadsheet_with_retry(client, SPREADSHEET_ID)
    return service, spreadsheet, SPREADSHEET_ID, client


def init_google_sheets_from_dict(credentials_dict):
    """Initialize Google Sheets connection from credentials dictionary (for Streamlit secrets)"""
    creds = Credentials.from_service_account_info(credentials_dict, scopes=SCOPE)
    client = gspread.authorize(creds)
    service = build('sheets', 'v4', credentials=creds)
    spreadsheet = open_spreadsheet_with_retry(client, SPREADSHEET_ID)
    return service, spreadsheet, SPREADSHEET_ID, client


def init_google_sheets_auto():
    """Initialize Google Sheets from the best available credential source.

    Tries the macOS Keychain first (service 'bigfun-google-service-account',
    account 'paul') so frozen .app bundles work from any directory, then
    falls back to your-credentials.json in the working directory (terminal
    and Streamlit tools are unaffected).
    """
    import json
    try:
        import keyring
        blob = keyring.get_password("bigfun-google-service-account", "paul")
    except Exception:
        blob = None
    if blob:
        return init_google_sheets_from_dict(json.loads(blob))
    return init_google_sheets_from_file()


def get_column_indices(column_letters):
    """Convert column letters to zero-based indices"""
    return {label: ord(col) - ord('A') for col, label in column_letters.items()}


def is_weekend(date_obj):
    """Check if date is a weekend"""
    return date_obj.weekday() >= 5


def ingest_gig_booking(assigned, unassigned, booking):
    """Parse one gig-db record into the assigned/unassigned structures.

    Mutates `assigned` (dict of DJ short name -> info) and `unassigned` (list).
    For a SETUP event, both people are tagged with a role so the availability
    tools can show the soft hold: the primary (assigned_dj) is committed, and a
    rostered helper (assigned_roadie_or_dj2) could potentially take a paying
    event. Roadies / non-rostered DJ2 names are skipped. Non-setup events keep
    the original shape (no role tags, DJ2 not injected here).
    """
    full_name = html.unescape(booking.get('assigned_dj', ''))
    venue = html.unescape(booking.get('venue_name', ''))
    client = html.unescape(booking.get('client_name', ''))

    if full_name.lower() == 'unassigned':
        unassigned.append({'venue': venue, 'client': client})
        return

    event_type = (booking.get('event_type', '') or '').strip()
    is_setup = event_type.lower() == 'setup'

    first_name = full_name.split()[0].lower() if full_name else ''
    primary_short = DJ_NAME_MAP.get(first_name)
    if primary_short:
        info = {'venue': venue, 'client': client, 'event_type': event_type}
        if is_setup:
            info['is_setup'] = True
            info['role'] = 'primary'
        assigned[primary_short] = info

    # On a setup, also surface the rostered helper (DJ2) as a soft hold.
    if is_setup:
        dj2_full = html.unescape(booking.get('assigned_roadie_or_dj2', ''))
        h_first = dj2_full.split()[0].lower() if dj2_full else ''
        helper_short = DJ_NAME_MAP.get(h_first)
        if helper_short and helper_short != primary_short:
            assigned[helper_short] = {
                'venue': venue, 'client': client, 'event_type': event_type,
                'is_setup': True, 'role': 'helper',
            }


def setup_status_text(gig_booking):
    """Display text for a SETUP gig booking, including the soft-hold role.

    Returns None when the booking isn't a setup, so callers fall back to their
    normal BOOKED rendering. Each surface adds its own coloring.
    """
    if not gig_booking or not gig_booking.get('is_setup'):
        return None
    venue = gig_booking.get('venue', '')
    base = f"SETUP ({venue})" if venue else "SETUP"
    role = gig_booking.get('role')
    if role == 'helper':
        return f"{base} — helper, could take a paying event (review)"
    if role == 'primary':
        return f"{base} — primary, committed"
    return base


def get_gig_database_bookings(year, month_day):
    """
    Query the gig database API for bookings on a specific date.
    
    Args:
        year: Year string (e.g., "2026")
        month_day: Date in MM-DD format (e.g., "03-21")
    
    Returns:
        dict with two keys:
        - 'assigned': dict mapping DJ short names to booking info
          {"Paul": {"venue": "Nestldown", "client": "Smith/Jones"}, ...}
        - 'unassigned': list of unassigned (TBA) bookings
          [{"venue": "Kohl Mansion", "client": "Client Name"}, ...]
        Returns {'assigned': {}, 'unassigned': []} if API fails or no bookings.
    """
    try:
        # Construct date in m/d/yyyy format for the API
        month, day = month_day.split('-')
        date_str = f"{int(month)}/{int(day)}/{year}"
        
        url = f"{GIG_DATABASE_URL}?date={date_str}"
        response = requests.get(url, timeout=10)
        
        if response.status_code != 200:
            return {'assigned': {}, 'unassigned': []}
        
        bookings = response.json()
        
        if not bookings:  # Empty array
            return {'assigned': {}, 'unassigned': []}
        
        # Map API results to short DJ names
        assigned = {}
        unassigned = []

        for booking in bookings:
            ingest_gig_booking(assigned, unassigned, booking)

        return {'assigned': assigned, 'unassigned': unassigned}
        
    except Exception:
        # If anything fails, return empty dict (fall back to matrix-only)
        return {'assigned': {}, 'unassigned': []}


def get_gig_database_bookings_multiday(year, month_day):
    """
    Query the gig database API for bookings ±3 days from the given date.
    Uses Henry's optimized MD endpoint (single call instead of 6).
    
    Args:
        year: Year string (e.g., "2026")
        month_day: Date in MM-DD format (e.g., "03-21")
    
    Returns:
        dict mapping date strings (MM-DD) to booking info:
        {
            "03-18": {'assigned': {...}, 'unassigned': [...]},
            "03-19": {'assigned': {...}, 'unassigned': [...]},
            ...
        }
        Returns empty dict if API fails.
    """
    try:
        # Construct date in m/d/yyyy format for the API
        month, day = month_day.split('-')
        date_str = f"{int(month)}/{int(day)}/{year}"
        
        url = f"{GIG_DATABASE_MD_URL}?date={date_str}"
        response = requests.get(url, timeout=10)
        
        if response.status_code != 200:
            return {}
        
        bookings = response.json()
        
        if not bookings:  # Empty array
            return {}
        
        # Organize bookings by date
        bookings_by_date = {}
        
        for booking in bookings:
            # Get the event date from the booking (format: "2026-02-21")
            event_date = booking.get('event_date', '')
            if not event_date:
                continue
            
            # Convert event_date (YYYY-MM-DD) to MM-DD format
            try:
                parts = event_date.split('-')
                if len(parts) == 3:
                    m, d = int(parts[1]), int(parts[2])
                    date_key = f"{m:02d}-{d:02d}"
                else:
                    continue
            except (ValueError, IndexError):
                continue
            
            # Initialize date entry if needed
            if date_key not in bookings_by_date:
                bookings_by_date[date_key] = {'assigned': {}, 'unassigned': []}

            ingest_gig_booking(
                bookings_by_date[date_key]['assigned'],
                bookings_by_date[date_key]['unassigned'],
                booking,
            )

        return bookings_by_date
        
    except Exception:
        # If anything fails, return empty dict
        return {}


@lru_cache(maxsize=100)
def get_gig_database_bookings_cached(year, month_day, cache_time):
    """
    Cached version of get_gig_database_bookings.
    Cache expires every hour (when cache_time changes).
    
    Args:
        year: Year string
        month_day: Date in MM-DD format
        cache_time: Current hour in format "YYYY-MM-DD-HH" (used for cache expiration)
    
    Returns:
        Same as get_gig_database_bookings
    """
    global _cache_first_used
    
    # Track when cache was first populated this session
    if _cache_first_used is None:
        _cache_first_used = datetime.now()
    
    return get_gig_database_bookings(year, month_day)


def get_cache_time():
    """Get current cache time key (hour-based)"""
    return datetime.now().strftime("%Y-%m-%d-%H")


def get_cache_info():
    """Get cache statistics for display"""
    cache_info = get_gig_database_bookings_cached.cache_info()
    current_time = datetime.now()
    
    # If no cache hits yet, data is fresh
    if cache_info.hits == 0 or _cache_first_used is None:
        return {
            'hits': 0,
            'misses': cache_info.misses,
            'size': cache_info.currsize,
            'age_minutes': 0,
            'cache_time': 'Just now',
            'is_fresh': True
        }
    
    # Calculate actual age from when cache was first used
    age_seconds = (current_time - _cache_first_used).total_seconds()
    age_minutes = int(age_seconds / 60)
    cache_time_str = _cache_first_used.strftime("%I:%M %p").lstrip('0')
    
    return {
        'hits': cache_info.hits,
        'misses': cache_info.misses,
        'size': cache_info.currsize,
        'age_minutes': age_minutes,
        'cache_time': cache_time_str,
        'is_fresh': age_minutes < 5
    }


def clear_gig_cache():
    """Clear the gig database cache (force refresh)"""
    global _cache_first_used
    _cache_first_used = None
    get_gig_database_bookings_cached.cache_clear()


def auto_clear_stale_cache(max_age_minutes=60):
    """
    Automatically clear cache if it's older than max_age_minutes.
    Call this at the start of operations to ensure fresh data.
    Returns True if cache was cleared, False otherwise.
    """
    global _cache_first_used
    
    if _cache_first_used is None:
        return False
    
    age_seconds = (datetime.now() - _cache_first_used).total_seconds()
    age_minutes = age_seconds / 60
    
    if age_minutes > max_age_minutes:
        clear_gig_cache()
        return True
    
    return False


def check_dj_availability(dj_name, value, date_obj=None, is_bold=False, year=None, warn=True):
    """
    Check if a DJ is available based on their current status
    Returns: (can_be_booked, can_be_backup)
    
    Args:
        dj_name: Name of the DJ
        value: Cell value from spreadsheet
        date_obj: Date object for the event
        is_bold: Whether the cell text is bold
        year: The year being checked (e.g., "2025", "2026", "2027") for year-specific rules
        warn: Whether to print a warning for unknown cell values (False for summary/bulk callers)
    """
    value = str(value).strip() if value else ""
    value_lower = value.lower()
    is_weekend_day = date_obj and date_obj.weekday() >= 5 if date_obj else False
    
    # Guard: reject unknown cell values
    if value and value_lower not in KNOWN_CELL_VALUES:
        if warn:
            _warn_unknown_value(dj_name, value)
        return False, False
    
    # Special case for Henry on weekdays
    if dj_name == "Henry" and not is_weekend_day:
        if not value:  # Blank cell on weekday
            return False, True  # Can only be backup on weekdays
        if value_lower == "out":
            return False, False  # Normal OUT rules apply
    
    # Special case for Stephanie 2026 and 2027 - only available when explicitly marked
    # (OK in the cell). Blank = NOT available, any day of the week. 2027 added
    # 2026-10-17: she is out except on dates she has specifically said yes to.
    if dj_name == "Stephanie" and year in ("2026", "2027"):
        if not value:
            return False, False
        # For non-blank values, continue to normal processing below
    
    if value_lower == "booked" or value_lower == "backup" or value_lower == "wedfaire" or value_lower == "setup":
        return False, False

    # Handle RESERVED and STANFORD status (treated as booked)
    if value_lower == "reserved" or value_lower == "stanford":
        return False, False  # Treated as booked
    
    # Special handling for Felipe in 2026 and 2027
    if dj_name == "Felipe" and year in ["2026", "2027"]:
        if not value:  # Empty cell in 2026/2027
            return False, True  # Available for backup only (default)
        if value_lower == "ok":
            return True, True  # Special exception - can be booked AND backup
        if value_lower == "dad" or value_lower == "ok to backup":
            return False, True  # Available for backup only
        if value_lower == "out" or value_lower == "maxed":
            return False, False  # Not available at all
        # Any other status - not available (guard above catches unknowns)
        return False, False
        
    if not value:  # Blank cell (for non-2026/2027 Felipe cases)
        if dj_name == "Stefano":
            return False, False
        return True, True
        
    if value_lower == "out" or value_lower == "maxed":
        if dj_name == "Woody" and is_weekend_day and not is_bold:
            return False, True  # Can be backup on weekends if not bold
        return False, False
        
    if value_lower == "ok to backup":
        return False, True
        
    if value_lower == "ok":  # Handle both "ok" and "OK"
        return True, True
        
    if dj_name == "Felipe" and value_lower == "dad":
        return False, True
        
    if dj_name == "Stefano" and value_lower == "ok":
        return True, True
        
    # Handle LAST status - available but should be assigned last
    if value_lower == "last":
        return True, True
        
    return False, False


@dataclass(frozen=True)
class DJStatus:
    """One DJ's display status for one date. Front ends paint this and
    nothing else: `kind` is a PALETTE name ("warn" maps to yellow/orange),
    `text` has no DJ-name prefix, `warning` is a matrix-mismatch note
    shown in yellow after the text when non-empty."""
    text: str
    kind: str
    can_book: bool
    can_backup: bool
    warning: str = ""


def _matrix_mismatch(clean_value):
    return f'matrix shows "{clean_value}"' if clean_value else "matrix is blank"


def dj_status(dj_name, value, date_obj, year, gig_booking=None, nearby_bookings=None,
              aag_couple=""):
    """Turn a Matrix cell (plus the Gig DB booking, if any) into a DJStatus.

    This is the single home of the display rules. The yes/no rule itself is
    check_dj_availability(); this wraps it and adds the wording and color.
    Rules that name a DJ belong here or in check_dj_availability, never in
    a front end (tests/test_no_dj_rules_in_front_ends.py enforces that).
    """
    value = str(value) if value else ""
    year = str(year)
    is_bold = "(BOLD)" in value
    clean = value.replace(" (BOLD)", "").strip()
    low = clean.lower()

    # 1. A Gig DB commitment wins over whatever the cell says.
    if gig_booking:
        setup_text = setup_status_text(gig_booking)
        if setup_text:
            kind = "violet" if gig_booking.get("role") == "helper" else "amber"
            warning = "" if low == "setup" else _matrix_mismatch(clean)
            return DJStatus(setup_text, kind, False, False, warning)
        venue = gig_booking.get("venue", "")
        warning = "" if low in ("booked", "wedfaire", "setup") else _matrix_mismatch(clean)
        return DJStatus(f"BOOKED ({venue})", "red", False, False, warning)

    # 2. Cell states that settle the answer on their own.
    if dj_name == "Stefano" and not clean:
        return DJStatus("[MAYBE]", "yellow", False, False)
    if "booked" in low or low == "aag":
        return DJStatus(value, "red", False, False)
    if low == "stanford":
        return DJStatus("STANFORD", "red", False, False)
    if "reserved" in low:
        text = f"RESERVED (AAG: {aag_couple})" if aag_couple else "RESERVED"
        return DJStatus(text, "red", False, False)
    if low == "wedfaire":
        return DJStatus("WEDFAIRE", "red", False, False)
    if low == "setup":
        return DJStatus("SETUP", "amber", False, False)
    if "backup" in low:
        return DJStatus(value, "blue", False, True)
    if dj_name == "Felipe" and year in ("2026", "2027") and not clean:
        return DJStatus("[BLANK] - can backup", "blue", False, True)
    if low == "last":
        return DJStatus(f"{value} - available (low priority)", "green", True, True)
    if clean and low not in KNOWN_CELL_VALUES:
        return DJStatus(f"{clean} ⚠️  unknown status — treating as unavailable", "warn", False, False)

    # 3. Everything else goes through the yes/no rule.
    can_book, can_backup = check_dj_availability(dj_name, clean, date_obj, is_bold, year, warn=False)
    head = f"{value} - " if value else ""

    if can_book:
        nearby = f" (booked: {', '.join(nearby_bookings)})" if nearby_bookings else ""
        return DJStatus(f"{head}available{nearby}", "green", True, can_backup)

    if can_backup:
        reason = ""
        if low == "out" and is_weekend(date_obj):
            reason = " (weekend)"
        elif not clean and not is_weekend(date_obj):
            reason = " (weekday)"
        return DJStatus(f"{head}can backup{reason}", "blue", False, True)

    # Dead-end: OUT, MAXED, or a blank cell the rule says means out.
    return DJStatus(value if value else f"not available ({year})", "dim", False, False)


def dj_range_bucket(dj_name, value, date_obj, year, is_bold=False):
    """Which list a date goes in for the "DJ availability in range" query:
    "booked", "backup", "maybe", "available", or None (not listed).
    Bulk sheet data carries bold separately, so it is passed in."""
    value = str(value) if value else ""
    if is_bold and "(BOLD)" not in value:
        value = f"{value} (BOLD)"
    status = dj_status(dj_name, value, date_obj, year)
    if status.text == "[MAYBE]":
        return "maybe"
    if status.kind in ("red", "amber"):
        return "booked"
    if "backup" in value.lower():
        return "backup"
    if status.can_book:
        return "available"
    return None


def analyze_availability(selected_data, date_obj, year=None):
    """Analyze the availability status of all DJs"""
    booked_count = 0
    backup_count = 0
    available_for_booking = []
    available_for_backup = []
    tba_bookings = 0
    aag_reserved = False
    
    # First pass: count actual bookings, TBA, and check AAG RESERVED
    for name, value in selected_data.items():
        if name == "Date":  # Skip Date only
            continue
            
        value = str(value).replace(" (BOLD)", "") if value else ""
        value_lower = value.lower()
        
        # Check AAG column for RESERVED (2026/2027) - just sets flag, doesn't count as booking yet
        if name == "AAG" and "reserved" in value_lower:
            aag_reserved = True
            continue
        
        # RESERVED on any DJ counts as a booking (spot is held)
        if "reserved" in value_lower and name != "AAG":
            booked_count += 1
            continue
        
        if name == "TBA" and ("booked" in value_lower or "aag" in value_lower):
            # Split by comma to handle multiple entries like "BOOKED, AAG"
            entries = [entry.strip() for entry in value.split(',')]
            
            for entry in entries:
                entry_lower = entry.lower()
                
                if "booked" in entry_lower:
                    # Check for multiplier in format "BOOKED x N" or "BOOKED X N"
                    if "x" in entry_lower:
                        try:
                            # Extract the number after "x" or "X"
                            multiplier = int(entry_lower.split("x")[1].strip())
                            tba_bookings += multiplier
                            booked_count += multiplier
                        except (ValueError, IndexError):
                            # If parsing fails, assume single booking
                            tba_bookings += 1
                            booked_count += 1
                    else:
                        tba_bookings += 1
                        booked_count += 1
                
                elif "aag" in entry_lower:
                    # AAG counts as one booking
                    tba_bookings += 1
                    booked_count += 1
            
            continue
            
        if value_lower == "booked" or "aag" in value_lower or value_lower == "stanford" or value_lower == "wedfaire" or value_lower == "setup":
            booked_count += 1
    
    # Second pass: analyze availability
    for name, value in selected_data.items():
        if name in ["Date", "TBA", "AAG"]:  # Skip non-DJ columns
            continue
            
        is_bold = "(BOLD)" in value if value else False
        value = value.replace(" (BOLD)", "") if value else ""
        value_lower = value.lower()
        
        # Count BACKUP assignments
        if value_lower == "backup":
            backup_count += 1
        # Only check availability for non-booked and non-backup DJs
        elif value_lower != "booked" and value_lower != "stanford" and value_lower != "wedfaire" and value_lower != "setup":
            can_book, can_backup = check_dj_availability(name, value, date_obj, is_bold, year, warn=False)
            if can_book:
                available_for_booking.append(name)
            if can_backup:
                available_for_backup.append(name)
    
    # Calculate available spots
    available_spots = len(available_for_booking)
    
    # Subtract TBA bookings that need to be assigned
    if tba_bookings > 0:
        available_spots = max(0, available_spots - tba_bookings)
    
    # Subtract AAG RESERVED spot (2027+)
    if aag_reserved:
        available_spots = max(0, available_spots - 1)
        
    # If we have no backup assigned and have available people for backup,
    # we can use the available booking spots
    if backup_count == 0 and len(available_for_backup) == 0:
        available_spots = 0  # No spots available if no one can be backup
    
    return {
        'booked_count': booked_count,  # This now includes TBA BOOKED
        'available_spots': available_spots,
        'available_booking': available_for_booking,
        'available_backup': available_for_backup,
        'tba_bookings': tba_bookings,
        'backup_count': backup_count,
        'aag_reserved': aag_reserved
    }


def get_date_availability_data(sheet_name, month_day, service, spreadsheet, spreadsheet_id):
    """
    Get availability data for a specific date
    Returns: 
        - dict with date info and availability if found
        - {'error': 'invalid_format'} if date format is invalid
        - {'error': 'not_found', 'formatted_date': 'Mon 1/1'} if valid format but no data
    """
    # Auto-clear stale gig database cache (older than 60 minutes)
    auto_clear_stale_cache(60)
    
    try:
        # Get appropriate columns for the year
        columns_to_return = get_columns_for_year(sheet_name)
        
        sheet = spreadsheet.worksheet(sheet_name)
        dates = [date.strip() for date in sheet.col_values(1)]

        try:
            full_date_str = f"{sheet_name}-{month_day}"
            date_obj = datetime.strptime(full_date_str, "%Y-%m-%d")
            formatted_date = f"{calendar.day_name[date_obj.weekday()][:3]} {date_obj.month}/{date_obj.day}"
        except ValueError:
            return {'error': 'invalid_format'}

        if formatted_date in dates:
            row_number = dates.index(formatted_date) + 1
            row_contents = sheet.row_values(row_number)

            # Determine range based on year
            if sheet_name == "2027":
                range_notation = f"{sheet_name}!A{row_number}:L{row_number}"
            elif sheet_name == "2026":
                range_notation = f"{sheet_name}!A{row_number}:L{row_number}"
            else:
                range_notation = f"{sheet_name}!A{row_number}:K{row_number}"
                
            # Get formatting details
            request = service.spreadsheets().get(
                spreadsheetId=spreadsheet_id,
                ranges=range_notation,
                includeGridData=True
            )
            response = request.execute()
            row_data = response['sheets'][0]['data'][0]['rowData'][0]['values']

            column_indices = get_column_indices(columns_to_return)
            selected_data = {}

            for label, index in column_indices.items():
                if index < len(row_contents):
                    cell_value = row_contents[index]
                    is_bold = False
                    
                    if index < len(row_data):
                        if 'effectiveFormat' in row_data[index]:
                            is_bold = row_data[index]['effectiveFormat']['textFormat'].get('bold', False)
                        
                        if 'textFormatRuns' in row_data[index]:
                            is_bold = any(run.get('format', {}).get('bold', False) 
                                        for run in row_data[index]['textFormatRuns'])

                    if is_bold and label != "Date":
                        selected_data[label] = f"{cell_value} (BOLD)"
                    else:
                        selected_data[label] = cell_value

            # Analyze availability
            availability = analyze_availability(selected_data, date_obj, sheet_name)
            
            # Get gig database bookings (using cached version)
            cache_time = get_cache_time()
            gig_bookings = get_gig_database_bookings_cached(sheet_name, month_day, cache_time)
            
            return {
                'date_obj': date_obj,
                'formatted_date': formatted_date,
                'selected_data': selected_data,
                'availability': availability,
                'gig_bookings': gig_bookings,
                'aag_couple': aag_couple_from_row(row_contents, sheet_name),
            }
        else:
            return {'error': 'not_found', 'formatted_date': formatted_date}
    except gspread.exceptions.WorksheetNotFound:
        return {'error': 'worksheet_not_found'}


# Venues we do not want to play. Lives outside the repo so the frozen .app
# bundles read it without a PyInstaller rebuild (see build_apps.sh).
VENUE_CAUTIONS_FILE = Path.home() / "Documents" / "BIG FUN" / "venue-cautions.txt"


def get_venue_cautions():
    """Venue names we do not want to play, read from VENUE_CAUTIONS_FILE.

    One venue per line; blank lines and lines starting with # are skipped.
    Returns [] if the file is missing or unreadable, so a machine without
    the file behaves exactly as it did before.
    """
    try:
        lines = VENUE_CAUTIONS_FILE.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    return [v for v in (line.strip() for line in lines)
            if v and not v.startswith("#")]


# ---- Reading an Inquiry Tracker row: one set of rules for every tool --------
# Decided 2026-12-12 (EA decisions log). Field history and meanings:
# ~/EA/references/inquiry-tracker-field-guide.md

# The regular venues, their spellings, and their tier (BIG FUN database /
# venue tier framework, 2026-12-12).
TRACKER_VENUES = [
    ("Allied Arts Guild", r"allied arts|cafe wisteria|\baag\b", 1),
    ("Nestldown", r"nestldown", 1),
    ("Thomas Fogarty Winery", r"fogarty", 1),
    ("Kohl Mansion", r"\bkohl\b", 1),
    ("Villa Montalvo", r"montalvo", 1),
    ("CordeValle Winery", r"corde ?valle|clos la ?chance", 1),
    ("Domenico Winery", r"domenico", 1),
    ("Hakone Gardens", r"hakone", 1),
    ("Little Hills", r"little hills", 1),
    ("Mountain Terrace", r"mountain terrace", 1),
    ("Oceano Hotel", r"\boceano\b", 1),
    ("Casa Real", r"casa real", 2),
    ("Palm Event Center", r"palm event", 2),
]
_VENUE_LINK = re.compile(r"\S*https?://\S+|\S+\.(?:com|mov|html)\S*", re.I)


def match_venue(text):
    """(name, tier) of the one regular venue the text names; ("", None) if it
    names none or several. Links are ignored (Paul's quote email links a Hakone video)."""
    text = _VENUE_LINK.sub(" ", str(text or ""))
    found = [(name, tier) for name, pattern, tier in TRACKER_VENUES if re.search(pattern, text, re.I)]
    return found[0] if len(found) == 1 else ("", None)


# The BIG FUN database's venue list (names and former names) is the reference for
# every other venue. Read-only; on a machine without the database (Streamlit Cloud)
# only the regular venues above match. Decided 2026-12-13 (EA decisions log).
BIGFUN_DB = Path.home() / "bigfun-data" / "db" / "bigfun.db"
_VENUE_FILLER = {"the", "at", "and", "of", "a", "winery", "resort", "spa", "hotel", "golf", "course",
                 "gardens", "garden", "mansion"}
_DATE_PREFIX = re.compile(r"^\s*or\s+\d\d-\d\d-\d\d\s+", re.I)
_venue_list_cache = {}


def load_venue_list(db_path=BIGFUN_DB):
    """[(name, [former names])] from the database's venues table; [] if it can't be read."""
    import sqlite3
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            rows = con.execute("select name, former_names from venues").fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return []
    out = []
    for name, former in rows:
        name = " ".join(str(name or "").split())
        if name:
            others = [" ".join(f.split()) for f in re.split(r"[;\n]", str(former or "")) if f.strip()]
            out.append((name, others))
    return out


# Shorthand in Paul's subject lines and the tracker, read in full before matching.
_VENUE_SHORTHAND = {"sf": "san francisco", "sj": "san jose", "cc": "country club", "gc": "golf club",
                    "ctr": "center", "comm": "community", "hs": "high school", "univ": "university"}


def _venue_core(name):
    words = re.sub(r"[^a-z0-9]+", " ", str(name).lower().replace("&", " and ")).split()
    words = " ".join(_VENUE_SHORTHAND.get(w, w) for w in words).split()
    return " ".join(w for w in words if w not in _VENUE_FILLER)


def _venue_index(venues):
    """core spelling -> set of current names, for a venue list."""
    key = id(venues)
    if key not in _venue_list_cache or _venue_list_cache[key][0] is not venues:
        index = {}
        for name, former in venues:
            for spelling in [name] + list(former):
                core = _venue_core(spelling)
                if core:
                    index.setdefault(core, set()).add(name)
        _venue_list_cache[key] = (venues, index)
    return _venue_list_cache[key][1]


_default_venues = None


def _reference_venues(venues):
    global _default_venues
    if venues is not None:
        return venues
    if _default_venues is None:
        _default_venues = load_venue_list()
    return _default_venues


def _database_venue(name, venues):
    """The database venue a name means, or "" when it means none or could mean two."""
    core = _venue_core(name)
    if not core:
        return ""
    index = _venue_index(venues)
    if core in index:
        names = index[core]
        return next(iter(names)) if len(names) == 1 else ""
    # One name is the other plus words on the end ("Callippe Preserve" for
    # "Callippe Preserve Golf Club"); the shorter needs two words at least.
    # When several fit ("Olympic Club" and "Olympic Club Lakeside Clubhouse" for
    # "Olympic Club Lakeside"), the one sharing the most words wins.
    words = core.split()
    best, hits = 0, set()
    for c, names in index.items():
        other = c.split()
        short = min(len(words), len(other))
        if short >= 2 and words[:short] == other[:short]:
            if short > best:
                best, hits = short, set(names)
            elif short == best:
                hits |= names
    if len(hits) == 1:
        return hits.pop()
    if hits:
        return ""
    # A close misspelling: one clear best match, nothing else close.
    import difflib
    close = difflib.get_close_matches(core, list(index), n=2, cutoff=0.9)
    if len(core) >= 8 and close:
        best = {n for c in close[:1] for n in index[c]}
        runner_up = {n for c in close[1:] for n in index[c]} - best
        if len(best) == 1 and not runner_up:
            return best.pop()
    return ""


def venue_key(name, venues=None):
    """One name per venue: a regular venue's name; else the BIG FUN database's name for
    it (current name, former name, filler words ignored, a close misspelling); else
    the name as written, without the "or MM-DD-YY" a second-date subject puts first.
    `venues`: [(name, [former names])]; default the database's list."""
    written = " ".join(_DATE_PREFIX.sub("", str(name or "")).split())
    regular = match_venue(written)[0]
    if regular or not written:
        return regular
    return _database_venue(written, _reference_venues(venues)) or written


def venue_is_known(name, venues=None):
    """True when the name is a regular venue or one the database's list has."""
    written = " ".join(_DATE_PREFIX.sub("", str(name or "")).split())
    return bool(match_venue(written)[0] or _database_venue(written, _reference_venues(venues)))


def tracker_decision_date(row):
    """(date, source): the typed Decision Date, else the day the row was logged
    (the form says "leave blank for today's date"). Source is typed / logged / ""."""
    typed = str(row.get("Decision Date", "") or "").strip()
    for fmt in ("%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(typed, fmt).date(), "typed"
        except ValueError:
            continue
    logged = _parse_tracker_timestamp(row.get("Timestamp"))
    return (logged.date(), "logged") if logged else (None, "")


def is_aag(row, wedding=None):
    """An Allied Arts Guild wedding: the venue places the couple and pays us, so it is
    left out of booking-rate and conversion numbers (still a turn-away or an ask).
    AAG's other events are ordinary sales, booked and invoiced with us (Paul,
    2026-12-13), so a row known not to be a wedding is never an AAG row."""
    if wedding == "no":
        return False
    initial = str(row.get("Initial Contact", "") or "").lower()
    return (match_venue(row.get("Venue (if known)"))[0] == "Allied Arts Guild"
            or ("venue" in initial and "handoff" in initial))


def tracker_is_wedding(row, mail_kind=None, gig_type=""):
    """(yes / no / unknown, source): Event Type if typed, else the Gig DB event's
    type for a booked couple, else the mail count's answer for the matching couple,
    else unknown. Readers count unknown as a wedding (Paul, 2026-12-13)."""
    typed = str(row.get("Event Type", "") or "").strip()
    if typed and typed != "Unknown":
        return ("yes" if typed == "Wedding" else "no"), "typed"
    if gig_type:
        return ("yes" if gig_type == "Wedding" else "no"), "gigdb"
    if mail_kind in ("wedding", "other"):
        return ("yes" if mail_kind == "wedding" else "no"), "mail"
    return "unknown", ""


def _parse_tracker_timestamp(value):
    """Inquiry Tracker form Timestamp ('11/3/2026 9:41:13') -> datetime, or None."""
    value = str(value or "").strip()
    for fmt in ("%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%m/%d/%Y"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


def net_tracker_rows(rows):
    """
    Collapse Inquiry Tracker rows to the ones that still stand, per event.

    A booking and its cancellation are two form rows on the same
    (Event Date, Venue) key: a Booked row, then a Canceled row entered later
    (Paul logs the cancel date in both Inquiry Date and Decision Date on that
    row, so matching dates on a Canceled row mark a cancelled prior booking).
    Same rule as the dashboard's dedupe_inquiries:

    - each Canceled row timestamped after the earliest Booked row cancels one
      Booked row (newest Booked rows kept, so a re-booking after a cancel stands)
    - every booking cancelled: the newest Canceled row stands
    - no Booked row at all: the newest row stands

    Args:
        rows: dicts as returned by worksheet.get_all_records() (keys
            'Timestamp', 'Event Date', 'Venue (if known)', 'Resolution').

    Returns:
        dict: (event date as written, venue lower-cased and stripped) ->
        list of the standing rows, newest first.
    """
    groups = {}
    for row in rows:
        key = (str(row.get("Event Date", "")).strip(),
               str(row.get("Venue (if known)", "")).strip().lower())
        groups.setdefault(key, []).append(row)

    def ts(row):
        return _parse_tracker_timestamp(row.get("Timestamp")) or datetime.min

    out = {}
    for key, group in groups.items():
        group = sorted(group, key=ts, reverse=True)
        booked = [r for r in group if str(r.get("Resolution", "")).strip().lower() == "booked"]
        canceled = [r for r in group if str(r.get("Resolution", "")).strip().lower() == "canceled"]
        if not booked:
            out[key] = group[:1]
            continue
        earliest_booking = min(ts(r) for r in booked)
        cancels = sum(1 for r in canceled
                      if _parse_tracker_timestamp(r.get("Timestamp")) is not None
                      and ts(r) > earliest_booking)
        net = max(0, len(booked) - cancels)
        if net == 0:
            out[key] = canceled[:1] if canceled else group[:1]
        else:
            out[key] = booked[:net]
    return out


def get_venue_inquiries_for_date(event_date_str, client, year=None):
    """
    Get venue inquiry information for a specific date

    Args:
        event_date_str: Date string in format like "Fri 1/3" or "1/3/2026"
        client: Authorized gspread client
        year: Optional year (int) to match against. If None, matches month/day
            only (legacy behavior). Pass the year so a date view only shows that
            year's inquiries, not every year sharing the same MM/DD.

    Returns:
        dict with 'booked' and 'not_booked' lists of venues
    """
    try:
        # Open the inquiries sheet
        inquiries_spreadsheet = open_spreadsheet_with_retry(client, INQUIRIES_SPREADSHEET_ID)
        inquiries_sheet = inquiries_spreadsheet.worksheet(INQUIRIES_SHEET_NAME)

        # Get all data
        all_data = inquiries_sheet.get_all_records()
        
        # Parse target date from event_date_str
        # Could be "Fri 1/3" or "Fri 5/16" format - extract just the date part
        if ' ' in event_date_str:
            date_part = event_date_str.split(' ')[1]  # Get "5/16" from "Fri 5/16"
        else:
            date_part = event_date_str
        
        month_day_parts = date_part.split('/')
        if len(month_day_parts) != 2:
            return {'booked': [], 'not_booked': []}
        
        target_month = int(month_day_parts[0])
        target_day = int(month_day_parts[1])
        
        # Every row for this date (with a venue), then net bookings against
        # their cancellations so a Booked row and its later Canceled row read
        # as one cancelled event (net_tracker_rows).
        matching = []
        for row in all_data:
            event_date = str(row.get('Event Date', '')).strip()
            if not event_date:
                continue
            parsed_event = None
            for fmt in ["%m/%d/%Y", "%m/%d/%y"]:
                try:
                    parsed_event = datetime.strptime(event_date, fmt)
                    break
                except ValueError:
                    continue
            if not parsed_event:
                continue
            if year is not None and parsed_event.year != year:
                continue
            if (parsed_event.month, parsed_event.day) != (target_month, target_day):
                continue
            if not str(row.get('Venue (if known)', '')).strip():
                continue
            matching.append(row)

        booked_venues = set()
        not_booked_venues = set()
        for standing in net_tracker_rows(matching).values():
            row = standing[0]
            venue = str(row.get('Venue (if known)', '')).strip()
            resolution = str(row.get('Resolution', '')).strip()
            if resolution == "Booked":
                booked_venues.add(venue)
            else:
                not_booked_venues.add(f"{venue} ({resolution})")

        return {
            'booked': sorted(booked_venues),
            'not_booked': sorted(not_booked_venues)
        }
        
    except Exception as e:
        # If anything goes wrong, return empty results
        return {
            'booked': [],
            'not_booked': [],
            'error': str(e)
        }


def get_full_inquiries_for_date(event_date_str, client, year=None):
    """
    Get inquiries where we were full for a specific date.

    Args:
        event_date_str: Date string in format like "Fri 1/3", "1/3", or "1/3/2026"
        client: Authorized gspread client
        year: Optional year (int) to match against. If None, matches month/day only.

    Returns:
        list of dicts with 'event_date', 'venue', 'inquiry_date', 'decision_date'
        for inquiries where resolution was 'Full'
    """
    try:
        inquiries_spreadsheet = open_spreadsheet_with_retry(client, INQUIRIES_SPREADSHEET_ID)
        inquiries_sheet = inquiries_spreadsheet.worksheet(INQUIRIES_SHEET_NAME)

        all_data = inquiries_sheet.get_all_records()

        # Parse target date
        if ' ' in event_date_str:
            date_part = event_date_str.split(' ')[1]
        else:
            date_part = event_date_str

        # Support both "/" and "-" separators (e.g., "7/11" or "07-11")
        if '/' in date_part:
            parts = date_part.split('/')
        else:
            parts = date_part.split('-')
        if len(parts) < 2:
            return []

        target_month = int(parts[0])
        target_day = int(parts[1])
        target_year = int(parts[2]) if len(parts) == 3 else year
        # Handle 2-digit years
        if target_year and target_year < 100:
            target_year += 2000

        results = []

        for row in all_data:
            event_date = str(row.get('Event Date', '')).strip()
            resolution = str(row.get('Resolution', '')).strip()

            if not event_date or resolution != 'Full':
                continue

            # Parse the event date
            parsed_event = None
            for fmt in ["%m/%d/%Y", "%m/%d/%y"]:
                try:
                    parsed_event = datetime.strptime(event_date, fmt)
                    break
                except ValueError:
                    continue

            if not parsed_event:
                continue

            # Check match
            if parsed_event.month != target_month or parsed_event.day != target_day:
                continue
            if target_year and parsed_event.year != target_year:
                continue

            venue = str(row.get('Venue (if known)', '')).strip()
            inquiry_date_str = str(row.get('Inquiry Date', '')).strip()
            decided, _ = tracker_decision_date(row)
            decision_date_str = f"{decided.month}/{decided.day}/{decided.year}" if decided else ""

            # Calculate inquiry age and tier
            inquiry_age_days = None
            inquiry_age_label = ""
            tier = 3  # default: stale
            if inquiry_date_str:
                parsed_inquiry = None
                for fmt in ["%m/%d/%Y", "%m/%d/%y"]:
                    try:
                        parsed_inquiry = datetime.strptime(inquiry_date_str, fmt)
                        break
                    except ValueError:
                        continue
                if parsed_inquiry:
                    inquiry_age_days = (datetime.now() - parsed_inquiry).days
                    weeks = inquiry_age_days // 7
                    if inquiry_age_days < 7:
                        inquiry_age_label = f"{inquiry_age_days} day{'s' if inquiry_age_days != 1 else ''} ago"
                    elif weeks < 10:
                        inquiry_age_label = f"{weeks} week{'s' if weeks != 1 else ''} ago"
                    else:
                        months = inquiry_age_days // 30
                        inquiry_age_label = f"{months} month{'s' if months != 1 else ''} ago"

                    if inquiry_age_days <= 28:       # Tier 1: within 4 weeks
                        tier = 1
                    elif inquiry_age_days <= 70:      # Tier 2: 5-10 weeks
                        tier = 2
                    else:                             # Tier 3: older than 10 weeks
                        tier = 3

            results.append({
                'event_date': event_date,
                'venue': venue if venue else '(no venue)',
                'inquiry_date': inquiry_date_str if inquiry_date_str else '—',
                'decision_date': decision_date_str if decision_date_str else '—',
                'inquiry_age_label': inquiry_age_label,
                'inquiry_age_days': inquiry_age_days,
                'tier': tier,
            })

        # Sort by tier (1 first), then by recency within tier
        results.sort(key=lambda r: (r['tier'], r['inquiry_age_days'] if r['inquiry_age_days'] is not None else 9999))
        return results

    except Exception as e:
        return []


def get_nearby_bookings_for_dj(dj_name, date_obj, year, service, spreadsheet, spreadsheet_id):
    """
    Get nearby bookings for a DJ (3 days before and after the target date)
    Uses Henry's optimized MD endpoint (single API call instead of 6).
    
    Args:
        dj_name: Name of the DJ
        date_obj: The target date object
        year: The year being checked (stays within this year only)
        service: Google Sheets API service (not used, kept for compatibility)
        spreadsheet: The spreadsheet object (not used, kept for compatibility)
        spreadsheet_id: The spreadsheet ID (not used, kept for compatibility)
    
    Returns:
        List of formatted date strings where DJ is booked nearby (e.g., ["Thu 1/15", "Sun 1/18"])
    """
    nearby_bookings = []
    
    # Get the target date in MM-DD format
    month_day = date_obj.strftime("%m-%d")
    
    # Fetch all bookings ±3 days in a single API call
    bookings_by_date = get_gig_database_bookings_multiday(year, month_day)
    
    if not bookings_by_date:
        return []
    
    # Check each day in the ±3 range (excluding target date)
    for offset in [-3, -2, -1, 1, 2, 3]:
        check_date = date_obj + timedelta(days=offset)
        
        # Skip if outside the current year
        if check_date.year != int(year):
            continue
        
        check_month_day = check_date.strftime("%m-%d")
        
        # Check if DJ is booked on this date
        date_bookings = bookings_by_date.get(check_month_day, {})
        if dj_name in date_bookings.get('assigned', {}):
            # Format as "Day M/D" with venue name if available
            booking_info = date_bookings['assigned'][dj_name]
            venue = booking_info.get('venue', '') if isinstance(booking_info, dict) else ''
            formatted = f"{calendar.day_name[check_date.weekday()][:3]} {check_date.month}/{check_date.day}"
            if venue:
                formatted += f" - {venue}"
            nearby_bookings.append(formatted)
    
    return nearby_bookings


# =============================================================================
# A DJ's own calendars (Paul, 2026-11-20)
# =============================================================================
# The checker lists what is on Paul's own calendars for a date. The events are
# information, not blockers: he may be able to move them. Nothing here changes
# a status or a spot count; those come from the Matrix alone.

PERSONAL_CALENDARS = {"Paul": ["Paul", "BIG FUN"]}

# Calendars whose all-day items are reminders ("Pay Chase"), not time away, so
# they are left out. A real all-day absence goes on "BIG FUN" (Paul, 2026-11-21).
ALL_DAY_IS_A_REMINDER = {"Paul"}

PERSONAL_MARK_FOOTNOTE = "* has something on their own calendars that day (check the date to see it)"

_OUT_TITLE = re.compile(r"\bOUT\b")


def _as_date(d):
    return d.date() if isinstance(d, datetime) else d


def _clock(dt):
    return dt.strftime("%-I:%M %p")


def _event_when(event):
    """'all day', '3:00 PM - 5:30 PM', or with dates when it spans days."""
    if event.all_day:
        if event.start == event.end:
            return "all day"
        return f"all day ({event.start.month}/{event.start.day} - {event.end.month}/{event.end.day})"
    if event.start.date() == event.end.date():
        return f"{_clock(event.start)} - {_clock(event.end)}"
    return (f"{event.start.month}/{event.start.day} {_clock(event.start)} - "
            f"{event.end.month}/{event.end.day} {_clock(event.end)}")


def _read_personal_calendars(dj_name, start, end, fetch):
    """({day: [CalEvent]}, error text). A machine with no CalDAV setup reads
    as nothing and no error; a read that failed returns the error."""
    import calendar_read
    fetch = fetch or calendar_read.fetch_events_by_day
    try:
        by_day = fetch(PERSONAL_CALENDARS[dj_name], start, end)
        kept = {day: [e for e in events if not (e.all_day and e.calendar in ALL_DAY_IS_A_REMINDER)]
                for day, events in by_day.items()}
        return {day: events for day, events in kept.items() if events}, ""
    except calendar_read.CalendarNotConfigured:
        return {}, ""
    except calendar_read.CalendarReadError as e:
        return {}, f"Could not read {dj_name}'s calendars ({e})"


def personal_calendar_lines(dj_name, date_obj, matrix_value, fetch=None):
    """Lines to show under a DJ's line on a single-date check, as
    [(text, palette kind)]. Empty for a DJ with no calendars listed or a day
    with nothing on. Warns when an all-day OUT is on the calendar and the
    Matrix cell does not say OUT."""
    if dj_name not in PERSONAL_CALENDARS:
        return []
    day = _as_date(date_obj)
    by_day, error = _read_personal_calendars(dj_name, day, day, fetch)
    if error:
        return [(f"   {error}", "warn")]
    events = by_day.get(day, [])
    if not events:
        return []

    whens = [_event_when(e) for e in events]
    cal_width = max(len(e.calendar) for e in events)
    when_width = max(len(w) for w in whens)
    lines = [(f"   On {dj_name}'s calendars:", "dim")]
    for event, when in zip(events, whens):
        lines.append((f"     {event.calendar.ljust(cal_width)}   {when.ljust(when_width)}   {event.summary}", "dim"))

    if "OUT" not in str(matrix_value).upper():
        for event in events:
            if event.all_day and _OUT_TITLE.search(event.summary):
                lines.append((f"   ⚠️  \"{event.summary}\" is on the {event.calendar} calendar "
                              f"but the Matrix does not show OUT", "warn"))
    return lines


def personal_calendar_notes(start_date, end_date, fetch=None):
    """One read per DJ for a whole range. Returns ({dj: {day: text}}, error
    text), where text is that day's events on one line."""
    start, end = _as_date(start_date), _as_date(end_date)
    notes, errors = {}, []
    for dj_name in PERSONAL_CALENDARS:
        by_day, error = _read_personal_calendars(dj_name, start, end, fetch)
        if error:
            errors.append(error)
        if by_day:
            notes[dj_name] = {
                day: "; ".join(f"{e.calendar}: {e.summary} ({_event_when(e)})" for e in events)
                for day, events in by_day.items()}
    return notes, "; ".join(errors)


def personal_note(notes, dj_name, date_obj):
    """That DJ's one-line note for that day, or ''."""
    return notes.get(dj_name, {}).get(_as_date(date_obj), "")


def mark_personal_conflicts(dj_names, date_obj, notes):
    """The same list with a star on each DJ who has something on that day."""
    return [f"{name}*" if personal_note(notes, name, date_obj) else name for name in dj_names]
