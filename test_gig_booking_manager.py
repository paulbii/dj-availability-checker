#!/usr/bin/env python3
"""
Unit tests for gig_booking_manager.py

Run with:
  python3 test_gig_booking_manager.py
  python3 -m pytest test_gig_booking_manager.py -v

Tests all business logic (parsing, rules, time calculations) without
requiring Google Sheets or Calendar access.
"""

import unittest
from unittest import mock
import json
import os
import tempfile
from datetime import date, datetime

from gig_booking_manager import (
    # Utility functions
    get_dj_short_name,
    get_dj_initials,
    get_unassigned_initials,
    is_weekend,
    date_to_sheet_format,
    extract_client_first_names,
    parse_tba_value,
    increment_tba,
    # Parsing
    parse_booking_data,
    normalize_event_type,
    # Setup handling
    is_setup_booking,
    setup_matrix_value,
    primary_event_title,
    setup_helper_short,
    setup_event_bracket,
    # Time calculations
    calculate_arrival_offset,
    convert_times_to_24h,
    calculate_event_times,
    # DJ rules
    can_backup,
    is_paid_backup,
    get_backup_title,
    calculate_spots_remaining,
    check_existing_backup,
    # Mock client
    MockSheetsClient,
    GigBookingManager,
    COLUMN_MAPS,
    check_calendar_conflicts,
)
from calendar_read import CalendarReadError
from dj_core import check_dj_availability, KNOWN_CELL_VALUES


# =============================================================================
# DJ Name Mapping Tests
# =============================================================================

class TestDJNameMapping(unittest.TestCase):
    """Test mapping FileMaker full names to short names."""

    def test_standard_names(self):
        self.assertEqual(get_dj_short_name("Paul Burchfield"), "Paul")
        self.assertEqual(get_dj_short_name("Henry S. Kim"), "Henry")
        self.assertEqual(get_dj_short_name("Woody Miraglia"), "Woody")
        self.assertEqual(get_dj_short_name("Stefano Bortolin"), "Stefano")
        self.assertEqual(get_dj_short_name("Felipe Silva"), "Felipe")
        self.assertEqual(get_dj_short_name("Stephanie de Jesus"), "Stephanie")

    def test_unassigned(self):
        self.assertEqual(get_dj_short_name("Unassigned"), "Unassigned")
        self.assertEqual(get_dj_short_name("unassigned"), "Unassigned")

    def test_empty_or_missing(self):
        self.assertEqual(get_dj_short_name(""), "Unknown")
        self.assertEqual(get_dj_short_name(None), "Unknown")
        self.assertEqual(get_dj_short_name("  "), "Unknown")

    def test_unknown_name(self):
        self.assertEqual(get_dj_short_name("John Smith"), "Unknown")

    def test_initials(self):
        self.assertEqual(get_dj_initials("Henry"), "HK")
        self.assertEqual(get_dj_initials("Woody"), "WM")
        self.assertEqual(get_dj_initials("Paul"), "PB")
        self.assertEqual(get_dj_initials("Stefano"), "SB")
        self.assertEqual(get_dj_initials("Felipe"), "FS")
        self.assertEqual(get_dj_initials("Stephanie"), "SD")
        self.assertEqual(get_dj_initials("Unknown"), "UP")

    def test_unassigned_initials(self):
        self.assertEqual(get_unassigned_initials("Paul Burchfield"), "UP")
        self.assertEqual(get_unassigned_initials("Henry S. Kim"), "UH")
        self.assertEqual(get_unassigned_initials(""), "UP")
        self.assertEqual(get_unassigned_initials(None), "UP")


# =============================================================================
# Date Utility Tests
# =============================================================================

class TestDateUtilities(unittest.TestCase):
    """Test date-related utility functions."""

    def test_is_weekend(self):
        self.assertTrue(is_weekend(datetime(2026, 2, 21)))   # Saturday
        self.assertTrue(is_weekend(datetime(2026, 2, 22)))   # Sunday
        self.assertFalse(is_weekend(datetime(2026, 2, 23)))  # Monday
        self.assertFalse(is_weekend(datetime(2026, 2, 20)))  # Friday

    def test_date_to_sheet_format(self):
        self.assertEqual(date_to_sheet_format(datetime(2026, 2, 21)), "Sat 2/21")
        self.assertEqual(date_to_sheet_format(datetime(2026, 1, 3)), "Sat 1/3")
        self.assertEqual(date_to_sheet_format(datetime(2026, 12, 25)), "Fri 12/25")
        self.assertEqual(date_to_sheet_format(datetime(2026, 10, 10)), "Sat 10/10")


# =============================================================================
# Client Name Tests
# =============================================================================

class TestPreferenceTag(unittest.TestCase):
    """Test stripping Paul's Ⓟ DJ-preference tag from client names."""

    def test_single_preference(self):
        from dj_core import strip_preference_tag
        self.assertEqual(
            strip_preference_tag("ⓅHK-Yijun Zhang and Felix Tiet"),
            "Yijun Zhang and Felix Tiet"
        )

    def test_ranked_preferences(self):
        from dj_core import strip_preference_tag
        self.assertEqual(
            strip_preference_tag("ⓅHK/PB-Jane Smith and Jim Williams"),
            "Jane Smith and Jim Williams"
        )

    def test_stray_spaces_around_dash(self):
        from dj_core import strip_preference_tag
        self.assertEqual(
            strip_preference_tag("ⓅHK/PB - Jane Smith and Jim Williams"),
            "Jane Smith and Jim Williams"
        )

    def test_untagged_unchanged(self):
        from dj_core import strip_preference_tag
        self.assertEqual(
            strip_preference_tag("Anya Hee and Hilal Ahmad"),
            "Anya Hee and Hilal Ahmad"
        )
        self.assertEqual(strip_preference_tag("Smith-Jones Wedding"), "Smith-Jones Wedding")
        self.assertEqual(strip_preference_tag(""), "")


class TestClientNameExtraction(unittest.TestCase):
    """Test extracting first names for calendar titles."""

    def test_couple(self):
        self.assertEqual(
            extract_client_first_names("Catherine MacDougall and Jacob Asmuth"),
            "Catherine and Jacob"
        )
        self.assertEqual(
            extract_client_first_names("Anya Hee and Hilal Ahmad"),
            "Anya and Hilal"
        )

    def test_nbsp_compound_first_name(self):
        # Gig DB convention: a non-breaking space binds a two-word first name.
        self.assertEqual(
            extract_client_first_names("Frankie Lee and Wen\xa0Wen Zhang"),
            "Frankie and Wen Wen"
        )
        self.assertEqual(
            extract_client_first_names("Mary\xa0Anne Smith and Bob Jones"),
            "Mary Anne and Bob"
        )

    def test_non_couple(self):
        self.assertEqual(
            extract_client_first_names("Bird Family Seder"),
            "Bird Family Seder"
        )
        self.assertEqual(
            extract_client_first_names("HCF Volunteer Summit"),
            "HCF Volunteer Summit"
        )

    def test_edge_case_and_in_name(self):
        # "Tom and Jerry" — both sides have 1 word, not treated as couple
        self.assertEqual(
            extract_client_first_names("Tom and Jerry"),
            "Tom and Jerry"
        )

    def test_no_and(self):
        self.assertEqual(
            extract_client_first_names("Johnson Wedding"),
            "Johnson Wedding"
        )


# =============================================================================
# TBA Parsing & Increment Tests
# =============================================================================

class TestEventTypeNormalization(unittest.TestCase):
    """Map FileMaker event types to valid inquiry-form dropdown values."""

    def test_known_types_pass_through(self):
        self.assertEqual(normalize_event_type("Wedding"), "Wedding")
        self.assertEqual(normalize_event_type("Corporate"), "Corporate")
        self.assertEqual(normalize_event_type("Bar/Bat Mitzvah"), "Bar/Bat Mitzvah")
        self.assertEqual(normalize_event_type("High School"), "High School")

    def test_unselected_and_blank_become_unknown(self):
        self.assertEqual(normalize_event_type("Unselected"), "Unknown")
        self.assertEqual(normalize_event_type(""), "Unknown")
        self.assertEqual(normalize_event_type("  "), "Unknown")
        self.assertEqual(normalize_event_type(None), "Unknown")

    def test_whitespace_trimmed(self):
        self.assertEqual(normalize_event_type("  Corporate  "), "Corporate")

    def test_unexpected_value_becomes_unknown(self):
        self.assertEqual(normalize_event_type("School"), "Unknown")


class TestTBAParsing(unittest.TestCase):
    """Test TBA column value parsing and incrementing."""

    def test_parse_empty(self):
        self.assertEqual(parse_tba_value(""), 0)
        self.assertEqual(parse_tba_value(None), 0)

    def test_parse_booked(self):
        self.assertEqual(parse_tba_value("BOOKED"), 1)

    def test_parse_booked_x_n(self):
        self.assertEqual(parse_tba_value("BOOKED x 2"), 2)
        self.assertEqual(parse_tba_value("BOOKED x 3"), 3)

    def test_parse_aag(self):
        self.assertEqual(parse_tba_value("AAG"), 1)

    def test_parse_combined(self):
        self.assertEqual(parse_tba_value("BOOKED, AAG"), 2)
        self.assertEqual(parse_tba_value("BOOKED x 2, AAG"), 3)

    def test_increment_empty(self):
        self.assertEqual(increment_tba(""), "BOOKED")
        self.assertEqual(increment_tba(None), "BOOKED")

    def test_increment_booked(self):
        self.assertEqual(increment_tba("BOOKED"), "BOOKED x 2")

    def test_increment_booked_x_2(self):
        self.assertEqual(increment_tba("BOOKED x 2"), "BOOKED x 3")

    def test_increment_aag_only(self):
        self.assertEqual(increment_tba("AAG"), "BOOKED, AAG")

    def test_increment_booked_aag(self):
        self.assertEqual(increment_tba("BOOKED, AAG"), "BOOKED x 2, AAG")


# =============================================================================
# Time Calculation Tests
# =============================================================================

class TestTimeCalculations(unittest.TestCase):
    """Test arrival offset and 12-hour to 24-hour time conversion."""

    def test_arrival_quad(self):
        self.assertEqual(calculate_arrival_offset("Quad Speakers", False), 120)
        self.assertEqual(calculate_arrival_offset("Quad + Side + Sub", True), 120)

    def test_arrival_no_main_sound(self):
        self.assertEqual(calculate_arrival_offset("No Main Sound", False), 60)
        self.assertEqual(calculate_arrival_offset("No Main Sound", True), 90)

    def test_arrival_standard(self):
        self.assertEqual(calculate_arrival_offset("Standard Speakers", False), 90)
        self.assertEqual(calculate_arrival_offset("Standard Speakers", True), 120)
        self.assertEqual(calculate_arrival_offset("Standard + Sub", False), 90)
        self.assertEqual(calculate_arrival_offset("Corporate Setup", True), 120)

    def test_12h_to_24h_both_pm(self):
        # 4:00 - 10:00 → 4pm - 10pm → (16,0), (22,0)
        start, end = convert_times_to_24h("4:00", "10:00")
        self.assertEqual(start, (16, 0))
        self.assertEqual(end, (22, 0))

    def test_12h_to_24h_crosses_noon(self):
        # 9:00 - 3:00 → 9am - 3pm → (9,0), (15,0)
        start, end = convert_times_to_24h("9:00", "3:00")
        self.assertEqual(start, (9, 0))
        self.assertEqual(end, (15, 0))

    def test_12h_to_24h_noon_boundary(self):
        # 9:30 - 12:30 → 9:30am - 12:30pm → (9,30), (12,30)
        start, end = convert_times_to_24h("9:30", "12:30")
        self.assertEqual(start, (9, 30))
        self.assertEqual(end, (12, 30))

    def test_12h_to_24h_midnight_cap(self):
        # 5:00 - 12:00 → 5pm - midnight → (17,0), (23,59)
        start, end = convert_times_to_24h("5:00", "12:00")
        self.assertEqual(start, (17, 0))
        self.assertEqual(end, (23, 59))

    # --- AM/PM guess when the end is 12:00-2:00 (Henry's 2023-2026 report, 2026-09-16) ---
    # Start 8:00 or earlier = evening (ends after midnight, capped 23:59).
    # Start 8:30 or later = morning (ends at noon or early afternoon).

    def test_12h_to_24h_morning_ending_at_noon(self):
        # 9:00 - 12:00 → 9am - noon. Was read as 9pm - midnight (Sobrato setup 2026-02-02).
        start, end = convert_times_to_24h("9:00", "12:00")
        self.assertEqual(start, (9, 0))
        self.assertEqual(end, (12, 0))

    def test_12h_to_24h_evening_ending_past_midnight(self):
        # 5:30 - 1:00 → 5:30pm - 1am, capped. Was read as 5:30am - 1pm.
        start, end = convert_times_to_24h("5:30", "1:00")
        self.assertEqual(start, (17, 30))
        self.assertEqual(end, (23, 59))

    def test_12h_to_24h_henry_report_time_pairs(self):
        # Every distinct (start, end) pair in Henry's report, with the start he
        # identified. Two known exceptions are left out on purpose: a 10pm-1am
        # birthday (collides with four 10:40-1:00 lunches) and an 8am-noon
        # corporate (8:00 sharp was an evening twice, a morning once).
        cases = [
            ("10:40", "1:00", (10, 40), (13, 0)),
            ("8:30", "2:00", (8, 30), (14, 0)),
            ("9:30", "1:30", (9, 30), (13, 30)),
            ("9:30", "12:30", (9, 30), (12, 30)),
            ("9:00", "12:30", (9, 0), (12, 30)),
            ("9:00", "12:15", (9, 0), (12, 15)),
            ("9:15", "12:15", (9, 15), (12, 15)),
            ("10:30", "12:00", (10, 30), (12, 0)),
            ("10:00", "12:00", (10, 0), (12, 0)),
            ("10:00", "1:30", (10, 0), (13, 30)),
            ("10:45", "2:00", (10, 45), (14, 0)),
            ("11:00", "1:00", (11, 0), (13, 0)),
            ("11:30", "1:00", (11, 30), (13, 0)),
            ("12:00", "2:00", (12, 0), (14, 0)),
            ("12:30", "1:30", (12, 30), (13, 30)),
            ("4:00", "12:00", (16, 0), (23, 59)),
            ("4:30", "12:00", (16, 30), (23, 59)),
            ("5:30", "12:00", (17, 30), (23, 59)),
            ("6:00", "12:00", (18, 0), (23, 59)),
            ("7:30", "12:00", (19, 30), (23, 59)),
            ("8:00", "12:00", (20, 0), (23, 59)),
        ]
        for s, e, want_start, want_end in cases:
            with self.subTest(start=s, end=e):
                start, end = convert_times_to_24h(s, e)
                self.assertEqual(start, want_start)
                self.assertEqual(end, want_end)

    def test_12h_to_24h_rule_stays_inside_the_report_window(self):
        # Ends after 2:00 were not in Henry's report, so they keep the old
        # reading: 7:00 - 3:00 is still 7am - 3pm, not an evening.
        start, end = convert_times_to_24h("7:00", "3:00")
        self.assertEqual(start, (7, 0))
        self.assertEqual(end, (15, 0))

    def test_event_times_standard_evening(self):
        booking = {
            "date": datetime(2026, 2, 21),
            "start_time": "4:00",
            "end_time": "10:00",
            "sound_type": "Standard Speakers",
            "has_ceremony": False,
        }
        cal_start, cal_end = calculate_event_times(booking)
        # 4pm - 90min arrival = 2:30pm
        self.assertEqual(cal_start.hour, 14)
        self.assertEqual(cal_start.minute, 30)
        # 10pm + 60min teardown = 11pm
        self.assertEqual(cal_end.hour, 23)
        self.assertEqual(cal_end.minute, 0)

    def test_event_times_ceremony(self):
        booking = {
            "date": datetime(2026, 2, 21),
            "start_time": "4:00",
            "end_time": "10:00",
            "sound_type": "Standard Speakers",
            "has_ceremony": True,
        }
        cal_start, cal_end = calculate_event_times(booking)
        # 4pm - 120min arrival = 2pm
        self.assertEqual(cal_start.hour, 14)
        self.assertEqual(cal_start.minute, 0)

    def test_event_times_midnight_cap(self):
        booking = {
            "date": datetime(2026, 2, 21),
            "start_time": "5:00",
            "end_time": "11:00",
            "sound_type": "Standard Speakers",
            "has_ceremony": False,
        }
        cal_start, cal_end = calculate_event_times(booking)
        # 11pm + 60min = midnight → capped at 11:59pm
        self.assertEqual(cal_end.hour, 23)
        self.assertEqual(cal_end.minute, 59)

    def test_event_times_setup_no_teardown(self):
        # Setup day: no padding either side. The Gig DB start is the arrival
        # time, the end is when we leave. Paul, 2026-09-22 (the 09-16 rule
        # kept the arrival offset on the start; that is gone).
        booking = {
            "date": datetime(2026, 2, 2),
            "start_time": "4:00",
            "end_time": "10:00",
            "sound_type": "Standard Speakers",
            "has_ceremony": False,
            "event_type": "Setup",
        }
        cal_start, cal_end = calculate_event_times(booking)
        self.assertEqual((cal_start.hour, cal_start.minute), (16, 0))
        self.assertEqual((cal_end.hour, cal_end.minute), (22, 0))

    def test_event_times_setup_nestldown_no_teardown(self):
        # Nestldown 6-hour setup: the Nestldown pads do not apply either.
        booking = {
            "date": datetime(2026, 2, 2),
            "start_time": "4:00",
            "end_time": "10:00",
            "sound_type": "Standard Speakers",
            "has_ceremony": False,
            "event_type": "setup",
            "venue_name": "Nestldown",
        }
        cal_start, cal_end = calculate_event_times(booking)
        self.assertEqual((cal_start.hour, cal_start.minute), (16, 0))
        self.assertEqual((cal_end.hour, cal_end.minute), (22, 0))


# =============================================================================
# Backup Eligibility Tests
# =============================================================================

class TestBackupEligibility(unittest.TestCase):
    """Test DJ backup eligibility rules for each DJ and scenario."""

    SAT = datetime(2026, 2, 21)   # Saturday
    WED = datetime(2026, 2, 18)   # Wednesday

    # --- Henry ---
    def test_henry_blank_weekend(self):
        ok, note = can_backup("Henry", "", False, self.SAT, 2026)
        self.assertTrue(ok)

    def test_henry_blank_weekday(self):
        ok, note = can_backup("Henry", "", False, self.WED, 2026)
        self.assertTrue(ok)

    def test_henry_out(self):
        ok, note = can_backup("Henry", "OUT", False, self.SAT, 2026)
        self.assertFalse(ok)

    def test_henry_booked(self):
        ok, note = can_backup("Henry", "BOOKED", False, self.SAT, 2026)
        self.assertFalse(ok)

    # --- Woody ---
    def test_woody_blank(self):
        ok, note = can_backup("Woody", "", False, self.SAT, 2026)
        self.assertTrue(ok)

    def test_woody_plain_out_weekend(self):
        ok, note = can_backup("Woody", "OUT", False, self.SAT, 2026)
        self.assertTrue(ok)

    def test_woody_bold_out_weekend(self):
        ok, note = can_backup("Woody", "OUT", True, self.SAT, 2026)
        self.assertFalse(ok)

    def test_woody_out_weekday(self):
        ok, note = can_backup("Woody", "OUT", False, self.WED, 2026)
        self.assertFalse(ok)

    def test_woody_booked(self):
        ok, note = can_backup("Woody", "BOOKED", False, self.SAT, 2026)
        self.assertFalse(ok)

    # --- Paul ---
    def test_paul_blank(self):
        ok, note = can_backup("Paul", "", False, self.SAT, 2026)
        self.assertTrue(ok)

    def test_paul_out(self):
        ok, note = can_backup("Paul", "OUT", False, self.SAT, 2026)
        self.assertFalse(ok)

    # --- Stefano ---
    def test_stefano_blank(self):
        ok, note = can_backup("Stefano", "", False, self.SAT, 2026)
        self.assertTrue(ok)
        self.assertEqual(note, "check with Stefano")

    def test_stefano_out(self):
        ok, note = can_backup("Stefano", "OUT", False, self.SAT, 2026)
        self.assertFalse(ok)

    def test_stefano_booked(self):
        ok, note = can_backup("Stefano", "BOOKED", False, self.SAT, 2026)
        self.assertFalse(ok)

    # --- Felipe (2026+) ---
    def test_felipe_blank_2026(self):
        ok, note = can_backup("Felipe", "", False, self.SAT, 2026)
        self.assertTrue(ok)

    def test_felipe_ok_2026(self):
        ok, note = can_backup("Felipe", "OK", False, self.SAT, 2026)
        self.assertTrue(ok)

    def test_felipe_dad_2026(self):
        ok, note = can_backup("Felipe", "DAD", False, self.SAT, 2026)
        self.assertTrue(ok)

    def test_felipe_ok_to_backup_2026(self):
        ok, note = can_backup("Felipe", "OK TO BACKUP", False, self.SAT, 2026)
        self.assertTrue(ok)

    def test_felipe_out_2026(self):
        ok, note = can_backup("Felipe", "OUT", False, self.SAT, 2026)
        self.assertFalse(ok)

    def test_felipe_maxed_2026(self):
        ok, note = can_backup("Felipe", "MAXED", False, self.SAT, 2026)
        self.assertFalse(ok)

    # --- Stephanie ---
    def test_stephanie_2026(self):
        ok, note = can_backup("Stephanie", "", False, self.SAT, 2026)
        self.assertFalse(ok)

    def test_stephanie_blank_weekend_2027(self):
        sat_2027 = datetime(2027, 3, 6)  # Saturday
        ok, note = can_backup("Stephanie", "", False, sat_2027, 2027)
        self.assertTrue(ok)

    def test_stephanie_blank_weekday_2027(self):
        wed_2027 = datetime(2027, 3, 3)  # Wednesday
        ok, note = can_backup("Stephanie", "", False, wed_2027, 2027)
        self.assertFalse(ok)

    def test_stephanie_out_2027(self):
        sat_2027 = datetime(2027, 3, 6)
        ok, note = can_backup("Stephanie", "OUT", False, sat_2027, 2027)
        self.assertFalse(ok)


# =============================================================================
# Paid/Unpaid Backup Tests
# =============================================================================

class TestBackupPayment(unittest.TestCase):
    """Test paid vs unpaid backup classification."""

    def test_unpaid_backups(self):
        self.assertFalse(is_paid_backup("Henry"))
        self.assertFalse(is_paid_backup("Woody"))
        self.assertFalse(is_paid_backup("Paul"))

    def test_paid_backups(self):
        self.assertTrue(is_paid_backup("Stefano"))
        self.assertTrue(is_paid_backup("Felipe"))
        self.assertTrue(is_paid_backup("Stephanie"))

    def test_backup_titles(self):
        self.assertEqual(get_backup_title("Woody"), "[WM] BACKUP DJ")
        self.assertEqual(get_backup_title("Henry"), "[HK] BACKUP DJ")
        self.assertEqual(get_backup_title("Stefano"), "[SB] PAID BACKUP DJ")
        self.assertEqual(get_backup_title("Felipe"), "[FS] PAID BACKUP DJ")


# =============================================================================
# Spots Remaining Tests
# =============================================================================

class TestSpotsRemaining(unittest.TestCase):
    """Test available spot calculation."""

    def test_all_available(self):
        row_data = {
            "Henry": "", "Woody": "", "Paul": "", "Stefano": "",
            "Felipe": "", "TBA": "",
        }
        # Henry, Woody, Paul = 3 available (Stefano blank = MAYBE, Felipe blank in 2026 = backup only)
        spots = calculate_spots_remaining(row_data, 2026)
        self.assertEqual(spots, 3)

    def test_one_booked(self):
        row_data = {
            "Henry": "", "Woody": "", "Paul": "BOOKED", "Stefano": "",
            "Felipe": "", "TBA": "",
        }
        spots = calculate_spots_remaining(row_data, 2026)
        self.assertEqual(spots, 2)

    def test_tba_consumes_spot(self):
        row_data = {
            "Henry": "", "Woody": "", "Paul": "", "Stefano": "",
            "Felipe": "", "TBA": "BOOKED",
        }
        spots = calculate_spots_remaining(row_data, 2026)
        self.assertEqual(spots, 2)

    def test_aag_reserved(self):
        row_data = {
            "Henry": "", "Woody": "", "Paul": "", "Stefano": "",
            "Felipe": "", "TBA": "", "AAG": "RESERVED",
        }
        spots = calculate_spots_remaining(row_data, 2026)
        self.assertEqual(spots, 2)

    def test_fully_booked(self):
        row_data = {
            "Henry": "BOOKED", "Woody": "BOOKED", "Paul": "BOOKED",
            "Stefano": "BOOKED", "Felipe": "", "TBA": "",
        }
        spots = calculate_spots_remaining(row_data, 2026)
        self.assertEqual(spots, 0)

    def test_felipe_ok_counts(self):
        row_data = {
            "Henry": "", "Woody": "", "Paul": "", "Stefano": "",
            "Felipe": "OK", "TBA": "",
        }
        spots = calculate_spots_remaining(row_data, 2026)
        self.assertEqual(spots, 4)  # Henry, Woody, Paul + Felipe OK


# =============================================================================
# Existing Backup Check Tests
# =============================================================================

class TestSetupStatus(unittest.TestCase):
    """SETUP = setup/rehearsal commitment. Recognized value, treated as committed
    (DJ unavailable, not backup-eligible), the same way WEDFAIRE is."""

    SAT = datetime(2026, 2, 21)   # Saturday

    def test_setup_is_known_value(self):
        # Must be recognized so it doesn't warn or fall through to permissive defaults.
        self.assertIn("setup", KNOWN_CELL_VALUES)

    def test_setup_not_backup_eligible_woody(self):
        # A DJ doing a setup is committed; cannot also be a backup.
        ok, note = can_backup("Woody", "SETUP", False, self.SAT, 2026)
        self.assertFalse(ok)

    def test_setup_not_backup_eligible_paul(self):
        ok, note = can_backup("Paul", "SETUP", False, self.SAT, 2026)
        self.assertFalse(ok)

    def test_setup_not_available_to_book(self):
        # check_dj_availability: a setup DJ can neither be booked nor be backup.
        can_book, can_bkup = check_dj_availability("Woody", "SETUP", self.SAT, False, "2026")
        self.assertEqual((can_book, can_bkup), (False, False))

    def test_setup_consumes_capacity(self):
        # A setup ties up the DJ, so it reduces available spots like any commitment.
        row_data = {
            "Henry": "", "Woody": "SETUP", "Paul": "", "Stefano": "",
            "Felipe": "", "TBA": "",
        }
        # Henry + Paul available = 2 (Woody committed to setup).
        self.assertEqual(calculate_spots_remaining(row_data, 2026), 2)


class TestSetupBookingWrite(unittest.TestCase):
    """gig_booking_manager handling of Setup-type events: write SETUP (not
    BOOKED) to the matrix, skip the backup assessment, label the calendar."""

    def setUp(self):
        # Never read the live calendar from tests (11/18/2026 has a real [WM] event).
        patcher = mock.patch("gig_booking_manager.check_calendar_conflicts", return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_is_setup_booking(self):
        self.assertTrue(is_setup_booking({"event_type": "Setup"}))
        self.assertTrue(is_setup_booking({"event_type": "setup"}))
        self.assertTrue(is_setup_booking({"event_type": "  SETUP "}))
        self.assertFalse(is_setup_booking({"event_type": "Wedding"}))
        self.assertFalse(is_setup_booking({"event_type": ""}))
        self.assertFalse(is_setup_booking({}))

    def test_setup_matrix_value(self):
        self.assertEqual(setup_matrix_value(""), "SETUP")
        self.assertEqual(setup_matrix_value("BOOKED"), "BOOKED, SETUP")
        self.assertEqual(setup_matrix_value("DAD"), "DAD, SETUP")
        # Idempotent — never double up.
        self.assertEqual(setup_matrix_value("SETUP"), "SETUP")
        self.assertEqual(setup_matrix_value("BOOKED, SETUP"), "BOOKED, SETUP")

    def test_primary_event_title(self):
        base = {
            "dj_initials_bracket": "[WM]",
            "client_display": "The Sobrato Organization",
            "has_planner": False,
        }
        wedding = {**base, "event_type": "Wedding", "client_display": "Amy and Joe"}
        self.assertEqual(primary_event_title(wedding), "[WM] Amy and Joe")

        setup = {**base, "event_type": "Setup"}
        self.assertEqual(primary_event_title(setup),
                         "[WM] The Sobrato Organization Setup")

        # Don't double the word if the client name already carries it.
        already = {**base, "event_type": "Setup",
                   "client_display": "Sobrato Family Event Setup"}
        self.assertEqual(primary_event_title(already),
                         "[WM] Sobrato Family Event Setup")

        # Planner suffix still applies.
        with_planner = {**setup, "has_planner": True}
        self.assertEqual(primary_event_title(with_planner),
                         "[WM] The Sobrato Organization Setup (planner)")

    def test_setup_helper_short(self):
        # Rostered co-DJ in the DJ2 slot -> returned as the helper.
        self.assertEqual(
            setup_helper_short({"event_type": "Setup",
                                "dj2_full_name": "Paul Burchfield"}), "Paul")
        self.assertEqual(
            setup_helper_short({"event_type": "Setup",
                                "dj2_full_name": "Henry S. Kim"}), "Henry")
        # Roadie / non-rostered name -> not a helper.
        self.assertIsNone(
            setup_helper_short({"event_type": "Setup",
                                "dj2_full_name": "Ryan Roadie"}))
        # Empty DJ2, or not a setup at all -> None.
        self.assertIsNone(
            setup_helper_short({"event_type": "Setup", "dj2_full_name": ""}))
        self.assertIsNone(
            setup_helper_short({"event_type": "Wedding",
                                "dj2_full_name": "Paul Burchfield"}))

    def test_primary_event_title_two_person_setup(self):
        booking = {
            "dj_initials_bracket": "[WM]",
            "dj_initials": "WM",
            "client_display": "The Sobrato Organization",
            "has_planner": False,
            "event_type": "Setup",
            "dj2_full_name": "Paul Burchfield",
        }
        # Both DJs in the bracket so the calendar cross-check sees both.
        self.assertEqual(primary_event_title(booking),
                         "[WM/PB] The Sobrato Organization Setup")

    def test_setup_event_bracket(self):
        two_person = {
            "dj_initials": "WM", "dj_initials_bracket": "[WM]",
            "event_type": "Setup", "dj2_full_name": "Paul Burchfield",
        }
        self.assertEqual(setup_event_bracket(two_person), "[WM/PB]")
        solo = {**two_person, "dj2_full_name": ""}
        self.assertEqual(setup_event_bracket(solo), "[WM]")
        non_setup = {**two_person, "event_type": "Wedding"}
        self.assertEqual(setup_event_bracket(non_setup), "[WM]")

    def test_two_person_setup_marks_both_in_matrix(self):
        data = {
            "event_date": "2026-11-18",
            "client_name": "Sobrato Family Event Setup",
            "assigned_dj": "Woody Miraglia",
            "assigned_roadie_or_dj2": "Paul Burchfield",
            "venue_name": "Sobrato Development Property",
            "setup_time": "4:00",
            "clear_time": "10:00",
            "sound_type": "Standard Speakers",
            "has_ceremony_sound": False,
            "event_type": "Setup",
        }
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
        try:
            manager = GigBookingManager(dry_run=True, test_mode=True)
            success = manager.run(path)
            self.assertTrue(success)
            by_col = {w["col"]: w["value"] for w in manager.sheets.writes}
            self.assertEqual(by_col.get(COLUMN_MAPS[2026]["Woody"]), "SETUP")
            self.assertEqual(by_col.get(COLUMN_MAPS[2026]["Paul"]), "SETUP")
            # No BOOKED, no BACKUP anywhere.
            vals = list(by_col.values())
            self.assertNotIn("BOOKED", vals)
            self.assertNotIn("BACKUP", vals)
        finally:
            os.unlink(path)

    def test_setup_booking_writes_SETUP_and_skips_backup(self):
        import contextlib
        import io as _io

        data = {
            "event_date": "2026-11-18",
            "client_name": "Sobrato Family Event Setup",
            "assigned_dj": "Paul Burchfield",
            "venue_name": "Sobrato Development Property",
            "setup_time": "4:00",
            "clear_time": "10:00",
            "sound_type": "Standard Speakers",
            "has_ceremony_sound": False,
            "event_type": "Setup",
        }
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
        try:
            manager = GigBookingManager(dry_run=True, test_mode=True)
            buf = _io.StringIO()
            with contextlib.redirect_stdout(buf):
                success = manager.run(path)
            out = buf.getvalue()

            self.assertTrue(success)
            # Matrix gets SETUP, never BOOKED, and no BACKUP is written.
            values = [w["value"] for w in manager.sheets.writes]
            self.assertEqual(values, ["SETUP"])
            self.assertNotIn("BOOKED", values)
            self.assertNotIn("BACKUP", values)
            # Backup assessment is skipped for setups.
            self.assertNotIn("Backup assessment", out)
            # Setups are not bookings, so the inquiry-tracker form is skipped.
            self.assertIn("Skipping booking log form", out)
        finally:
            os.unlink(path)


def gig_booking_manager_mod():
    import gig_booking_manager
    return gig_booking_manager


class TestBookEventBackupStep(unittest.TestCase):
    """Book Event's backup step, end to end through run(), with every
    outbound call stubbed. Pins today's behaviour before the step moves to
    a shared assign_backup() (docs/plans/2026-11-11-one-backup-step.md)."""

    ROW = {"Henry": "", "Woody": "", "Paul": "", "Stefano": "", "Stephanie": "",
           "TBA": "", "AAG": "", "Felipe": ""}

    def setUp(self):
        self.backup_clash = []      # what the calendar says for the backup DJ
        self.backup_events = []     # create_allday_backup_event calls
        self.warnings = []
        self.dialog_choice = None
        self.dialog_calls = []

        def conflicts(date_obj, bracket):
            return [] if bracket == "[HK]" else list(self.backup_clash)

        def dialog(date_display, spots, candidates, existing):
            self.dialog_calls.append({"candidates": candidates, "existing": existing})
            return self.dialog_choice

        def backup_event(date_obj, dj, test_mode=False, app=None):
            self.backup_events.append(dj)
            return f"[{dj[:2].upper()}] BACKUP DJ"

        stubs = {
            "check_calendar_conflicts": conflicts,
            "show_backup_dialog": dialog,
            "create_allday_backup_event": backup_event,
            "create_timed_calendar_event": lambda *a, **k: "[HK] Test Couple",
            "delete_hold_calendar_event": lambda *a, **k: False,
            "show_warning_dialog": self.warnings.append,
            "show_notification": lambda *a, **k: None,
            "create_email_folder": lambda *a, **k: None,
            "make_music_link": lambda *a, **k: "music link: stubbed",
            "open_booking_log_form": lambda *a, **k: None,
        }
        for name, fn in stubs.items():
            p = mock.patch(f"gig_booking_manager.{name}", side_effect=fn)
            p.start()
            self.addCleanup(p.stop)

    def run_booking(self, row=None):
        import contextlib
        import io as _io
        data = {
            "event_date": "2027-01-23",
            "client_name": "Test Couple",
            "assigned_dj": "Henry Kim",
            "venue_name": "Oceano Hotel",
            "setup_time": "4:00",
            "clear_time": "10:00",
            "sound_type": "Standard Speakers",
            "has_ceremony_sound": False,
            "event_type": "Wedding",
        }
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
        self.addCleanup(os.unlink, path)
        self.manager = GigBookingManager(dry_run=False, test_mode=True)
        self.manager.sheets.set_mock_row(2027, 5, dict(self.ROW, **(row or {})))
        with contextlib.redirect_stdout(_io.StringIO()):
            ok = self.manager.run(path)
        self.assertTrue(ok)
        return self.manager

    def backup_writes(self):
        return [(w["col"], w["value"]) for w in self.manager.sheets.writes
                if "BACKUP" in w["value"]]

    def woody_col(self):
        from dj_core import COLUMN_MAPS
        return COLUMN_MAPS[2027]["Woody"]

    def test_pick_writes_matrix_and_event(self):
        self.dialog_choice = "Woody"
        self.run_booking()
        self.assertEqual(self.backup_writes(), [(self.woody_col(), "BACKUP")])
        self.assertEqual(self.backup_events, ["Woody"])
        self.assertEqual(self.warnings, [])

    def test_real_booking_blocks_backup(self):
        self.dialog_choice = "Woody"
        self.backup_clash = ["[WM] Smith Wedding"]
        self.run_booking()
        self.assertEqual(self.backup_writes(), [])
        self.assertEqual(self.backup_events, [])
        self.assertEqual(len(self.warnings), 1)

    def test_hand_made_backup_event_writes_matrix_only(self):
        self.dialog_choice = "Woody"
        self.backup_clash = ["[WM] BACKUP"]
        self.run_booking()
        self.assertEqual(self.backup_writes(), [(self.woody_col(), "BACKUP")])
        self.assertEqual(self.backup_events, [])
        self.assertEqual(self.warnings, [])

    def test_dad_duty_keeps_its_value(self):
        from dj_core import COLUMN_MAPS
        self.dialog_choice = "Felipe"
        self.run_booking(row={"Felipe": "DAD-DUTY"})
        self.assertEqual(self.backup_writes(), [(COLUMN_MAPS[2027]["Felipe"], "DAD-DUTY, BACKUP")])

    def test_existing_backup_is_passed_to_dialog(self):
        self.run_booking(row={"Paul": "BACKUP"})
        self.assertEqual(self.dialog_calls[0]["existing"], "Paul")
        self.assertEqual(self.backup_writes(), [])
        self.assertEqual(self.backup_events, [])

    def test_skip_writes_nothing(self):
        self.dialog_choice = None
        self.run_booking()
        self.assertEqual(self.backup_writes(), [])
        self.assertEqual(self.backup_events, [])
        self.assertIn("Backup: skipped", self.manager.actions)

    def test_cancel_skips_backup_and_booking_finishes(self):
        self.dialog_choice = "STOP"
        self.run_booking()
        self.assertEqual(self.backup_writes(), [])
        self.assertEqual(self.backup_events, [])
        self.assertEqual(gig_booking_manager_mod().create_timed_calendar_event.call_count, 1)

    def test_candidates_exclude_booked_dj(self):
        self.run_booking()
        names = [c[0] for c in self.dialog_calls[0]["candidates"]]
        self.assertNotIn("Henry", names)
        self.assertIn("Woody", names)


class TestBookEventAagReservation(unittest.TestCase):
    """Booking an Allied Arts Guild couple when a DJ is RESERVED for an AAG
    couple that day (RESERVED in the DJ's column + names in AAG couple).
    Booked to that DJ: RESERVED -> BOOKED as always. Booked to someone else,
    or unassigned: ask whether to clear the reserved DJ (Paul, 2026-11-11)."""

    ROW = {"Henry": "", "Woody": "OUT", "Paul": "RESERVED", "Stefano": "", "Stephanie": "",
           "TBA": "", "AAG": "", "Felipe": ""}

    def setUp(self):
        self.dialog_calls = []
        self.clear_answer = False
        stubs = {
            "check_calendar_conflicts": lambda d, br: [],
            "show_backup_dialog": lambda *a, **k: None,
            "create_allday_backup_event": lambda *a, **k: "x",
            "create_timed_calendar_event": lambda *a, **k: "x",
            "delete_hold_calendar_event": self.fake_delete_hold,
            "show_warning_dialog": lambda *a, **k: None,
            "show_notification": lambda *a, **k: None,
            "create_email_folder": lambda *a, **k: None,
            "make_music_link": lambda *a, **k: "music link: stubbed",
            "open_booking_log_form": lambda *a, **k: None,
            "show_multiple_booking_dialog": lambda *a, **k: True,
            "show_clear_aag_reservation_dialog": self.fake_clear_dialog,
            "show_clear_aag_couple_dialog": self.fake_couple_dialog,
        }
        self.couple_dialog_calls = []
        self.couple_answer = False
        self.hold_deletes = []
        for name, fn in stubs.items():
            p = mock.patch(f"gig_booking_manager.{name}", side_effect=fn)
            p.start()
            self.addCleanup(p.stop)

    def fake_clear_dialog(self, holder, couple, client, date_display):
        self.dialog_calls.append((holder, couple, client))
        return self.clear_answer

    def fake_couple_dialog(self, holder, couple, client, date_display):
        self.couple_dialog_calls.append((holder, couple, client))
        return self.couple_answer

    def fake_delete_hold(self, date_obj, bracket):
        self.hold_deletes.append(bracket)
        return False

    def run_booking(self, dj="Henry Kim", venue="Allied Arts Guild", couple="Kelly and Ryan", row=None):
        import contextlib
        import io as _io
        data = {"event_date": "2027-03-27", "client_name": "Kelly Smith and Ryan Jones",
                "assigned_dj": dj, "venue_name": venue, "setup_time": "4:00",
                "clear_time": "10:00", "sound_type": "Standard Speakers",
                "has_ceremony_sound": False, "event_type": "Wedding"}
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
        self.addCleanup(os.unlink, path)
        self.manager = GigBookingManager(dry_run=False, test_mode=True)
        self.manager.sheets.set_mock_row(2027, 5, dict(self.ROW, **(row or {})))
        self.manager.sheets.set_mock_aag_couple(2027, 5, couple)
        with contextlib.redirect_stdout(_io.StringIO()):
            self.assertTrue(self.manager.run(path))

    def writes(self):
        from dj_core import COLUMN_MAPS
        names = {v: k for k, v in COLUMN_MAPS[2027].items()}
        names[11] = "AAG couple"  # column K, kept out of COLUMN_MAPS on purpose
        return [(names[w["col"]], w["value"]) for w in self.manager.sheets.writes]

    def test_booked_to_the_reserved_dj_just_books(self):
        self.run_booking(dj="Paul Burchfield")
        self.assertIn(("Paul", "BOOKED"), self.writes())
        self.assertEqual(self.dialog_calls, [])

    # The reserved couple books with the reserved DJ: the names in the AAG
    # couple column are done. Same first names as the booking: cleared, no
    # dialog. Different names: ask (Paul, 2026-12-08).
    def test_matching_couple_clears_the_aag_couple_column_silently(self):
        self.run_booking(dj="Paul Burchfield")  # client "Kelly Smith and Ryan Jones", K "Kelly and Ryan"
        self.assertIn(("AAG couple", ""), self.writes())
        self.assertEqual(self.couple_dialog_calls, [])

    def test_different_couple_asks_and_keeps_on_no(self):
        self.run_booking(dj="Paul Burchfield", couple="Six and Daniel")
        self.assertEqual(self.couple_dialog_calls, [("Paul", "Six and Daniel", "Kelly and Ryan")])
        self.assertNotIn("AAG couple", [c for c, _ in self.writes()])
        self.assertIn(("Paul", "BOOKED"), self.writes())

    def test_different_couple_clears_on_yes(self):
        self.couple_answer = True
        self.run_booking(dj="Paul Burchfield", couple="Six and Daniel")
        self.assertIn(("AAG couple", ""), self.writes())

    def test_reserved_dj_not_aag_venue_leaves_the_couple_column(self):
        self.run_booking(dj="Paul Burchfield", venue="Kohl Mansion")
        self.assertNotIn("AAG couple", [c for c, _ in self.writes()])
        self.assertEqual(self.couple_dialog_calls, [])

    def test_other_dj_clear_also_clears_the_couple_column(self):
        self.clear_answer = True
        self.run_booking()
        self.assertIn(("Paul", ""), self.writes())
        self.assertIn(("AAG couple", ""), self.writes())

    def test_other_dj_keep_leaves_the_couple_column(self):
        self.run_booking()
        self.assertNotIn("AAG couple", [c for c, _ in self.writes()])

    # Hold events ("Hold to DJ", "OK to Book") are removed on any first booking
    # for the DJ, not only when the cell was RESERVED.
    def test_first_booking_on_a_blank_cell_removes_hold_events(self):
        self.run_booking(dj="Stefano Bortolin", venue="Kohl Mansion",
                         row={"Paul": "", "Stefano": ""}, couple="")
        self.assertEqual(self.hold_deletes, ["[SB]"])

    def test_first_booking_on_an_ok_cell_removes_hold_events(self):
        self.run_booking(dj="Stefano Bortolin", venue="Kohl Mansion",
                         row={"Paul": "", "Stefano": "OK"}, couple="")
        self.assertEqual(self.hold_deletes, ["[SB]"])

    def test_other_dj_asks_and_clears_on_yes(self):
        self.clear_answer = True
        self.run_booking()
        self.assertEqual(self.dialog_calls, [("Paul", "Kelly and Ryan", "Kelly and Ryan")])  # client_display = first names
        self.assertIn(("Henry", "BOOKED"), self.writes())
        self.assertIn(("Paul", ""), self.writes())

    def test_other_dj_keeps_on_no(self):
        self.run_booking()
        self.assertEqual(len(self.dialog_calls), 1)
        self.assertNotIn("Paul", [dj for dj, _ in self.writes()])

    def test_cleared_cell_gets_the_djs_default(self):
        self.clear_answer = True
        self.run_booking(row={"Paul": "", "Stefano": "RESERVED"})
        self.assertIn(("Stefano", ""), self.writes())  # Saturday default for Stefano is blank

    def test_unassigned_booking_asks(self):
        self.run_booking(dj="Unassigned")
        self.assertEqual(len(self.dialog_calls), 1)

    def test_not_aag_venue_does_not_ask(self):
        self.run_booking(venue="Kohl Mansion")
        self.assertEqual(self.dialog_calls, [])

    def test_plain_reserved_hold_does_not_ask(self):
        self.run_booking(couple="")
        self.assertEqual(self.dialog_calls, [])


class TestExistingBackup(unittest.TestCase):

    def test_no_backup(self):
        row_data = {"Henry": "", "Woody": "OUT", "Paul": "BOOKED"}
        self.assertIsNone(check_existing_backup(row_data))

    def test_has_backup(self):
        row_data = {"Henry": "", "Woody": "BACKUP", "Paul": "BOOKED"}
        self.assertEqual(check_existing_backup(row_data), "Woody")

    def test_multiple_backups(self):
        # Edge case — first one found wins
        row_data = {"Henry": "BACKUP", "Woody": "BACKUP", "Paul": "BOOKED"}
        self.assertEqual(check_existing_backup(row_data), "Henry")


# =============================================================================
# Booking Data Parsing Tests
# =============================================================================

class TestBookingParsing(unittest.TestCase):
    """Test parsing FM format and clean format booking JSON."""

    def _write_json(self, data):
        """Write JSON to a temp file and return the path."""
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
        return path

    def test_fm_format(self):
        data = {
            "FMeventDate": "11/18/2026",
            "FMstartTime": "4:00",
            "FMendTime": "10:00",
            "FMclient": "Test Booking and Delete Me",
            "FMvenue": "Fake Venue (TEST)",
            "FMvenueAddress": "123 Test Street***Testville, CA 99999",
            "FMDJ1": "Paul Burchfield",
            "FMDJ2": "",
            "FMsound": "Standard Speakers",
            "FMcersound": "1",
            "MailCoordinator": "Fake Planner <fake@test.com>",
        }
        path = self._write_json(data)
        try:
            booking = parse_booking_data(path)
            self.assertEqual(booking["dj_short_name"], "Paul")
            self.assertEqual(booking["dj_initials"], "PB")
            self.assertEqual(booking["dj_initials_bracket"], "[PB]")
            self.assertEqual(booking["client_display"], "Test and Delete")
            self.assertEqual(booking["venue_name"], "Fake Venue")
            self.assertEqual(booking["venue_street"], "123 Test Street")
            self.assertTrue(booking["has_ceremony"])
            self.assertTrue(booking["has_planner"])
            self.assertFalse(booking["is_unassigned"])
            self.assertEqual(booking["date"], datetime(2026, 11, 18))
        finally:
            os.unlink(path)

    def test_fm_format_preference_tag_stripped(self):
        data = {
            "FMeventDate": "05/23/2027",
            "FMstartTime": "6:00",
            "FMendTime": "10:00",
            "FMclient": "ⓅHK/PB-Fake Tagged and Test Client",
            "FMvenue": "Test Venue",
            "FMvenueAddress": "456 Nowhere Blvd***Faketown, CA 99998",
            "FMDJ1": "Unassigned",
            "FMDJ2": "Paul Burchfield",
            "FMsound": "Standard Speakers",
            "FMcersound": "0",
            "MailCoordinator": "",
        }
        path = self._write_json(data)
        try:
            booking = parse_booking_data(path)
            self.assertEqual(booking["client_full"], "Fake Tagged and Test Client")
            self.assertEqual(booking["client_display"], "Fake and Test")
        finally:
            os.unlink(path)

    def test_clean_format_preference_tag_stripped(self):
        data = {
            "event_date": "2027-05-23",
            "start_time": "6:00",
            "end_time": "10:00",
            "client_name": "ⓅHK-Fake Tagged and Test Client",
            "venue_name": "Test Venue",
            "assigned_dj": "Unassigned",
        }
        path = self._write_json(data)
        try:
            booking = parse_booking_data(path)
            self.assertEqual(booking["client_full"], "Fake Tagged and Test Client")
            self.assertEqual(booking["client_display"], "Fake and Test")
        finally:
            os.unlink(path)

    def test_nurture_preference_tag_stripped(self):
        from nurture_scheduler import parse_booking_for_nurture
        data = {
            "FMeventDate": "05/23/2027",
            "FMclient": "ⓅHK/PB-Fake Tagged and Test Client",
            "FMvenue": "Test Venue",
            "FMDJ1": "Unassigned",
            "FMemail1": "fake@test.com",
        }
        path = self._write_json(data)
        try:
            booking = parse_booking_for_nurture(path)
            self.assertEqual(booking["couple_name"], "Fake Tagged and Test Client")
        finally:
            os.unlink(path)

    def test_fm_format_unassigned(self):
        data = {
            "FMeventDate": "12/08/2026",
            "FMstartTime": "5:00",
            "FMendTime": "11:00",
            "FMclient": "Fake Unassigned and Test Client",
            "FMvenue": "Test Venue TBA",
            "FMvenueAddress": "456 Nowhere Blvd***Faketown, CA 99998",
            "FMDJ1": "Unassigned",
            "FMDJ2": "Paul Burchfield",
            "FMsound": "Standard Speakers",
            "FMcersound": "0",
            "MailCoordinator": "",
        }
        path = self._write_json(data)
        try:
            booking = parse_booking_data(path)
            self.assertEqual(booking["dj_short_name"], "Unassigned")
            self.assertEqual(booking["dj_initials"], "UP")
            self.assertTrue(booking["is_unassigned"])
            self.assertFalse(booking["has_planner"])
        finally:
            os.unlink(path)

    def test_clean_format(self):
        data = {
            "event_date": "2026-02-21",
            "client_name": "Catherine MacDougall and Jacob Asmuth",
            "assigned_dj": "Paul Burchfield",
            "venue_name": "Kohl Mansion",
            "venue_street": "2750 Adeline Drive",
            "venue_city_state_zip": "Burlingame, CA 94010",
            "setup_time": "4:00",
            "clear_time": "10:00",
            "sound_type": "Standard Speakers",
            "has_ceremony_sound": True,
            "planner_name": "Jutta Lammerts",
        }
        path = self._write_json(data)
        try:
            booking = parse_booking_data(path)
            self.assertEqual(booking["dj_short_name"], "Paul")
            self.assertEqual(booking["client_display"], "Catherine and Jacob")
            self.assertTrue(booking["has_ceremony"])
            self.assertTrue(booking["has_planner"])
        finally:
            os.unlink(path)

    def test_fm_format_venue_parenthetical_stripped(self):
        data = {
            "FMeventDate": "11/16/2026",
            "FMstartTime": "4:00",
            "FMendTime": "10:00",
            "FMclient": "Test Client",
            "FMvenue": "Fake Winery (Skyline TEST)",
            "FMvenueAddress": "789 Hilltop Road***Testburg, CA 99997",
            "FMDJ1": "Woody Miraglia",
            "FMDJ2": "",
            "FMsound": "Standard Speakers",
            "FMcersound": "0",
            "MailCoordinator": "",
        }
        path = self._write_json(data)
        try:
            booking = parse_booking_data(path)
            self.assertEqual(booking["venue_name"], "Fake Winery")
        finally:
            os.unlink(path)

    def test_clean_format_html_entities_decoded(self):
        # Reproduces the Calendar bug where "&" arrived as "&amp;" in titles.
        data = {
            "event_date": "2026-05-02",
            "client_name": "Little Hills Spring Social &amp; Showcase",
            "assigned_dj": "Paul Burchfield",
            "venue_name": "Little Hills &amp; Gardens",
            "venue_street": "",
            "venue_city_state_zip": "",
            "setup_time": "3:00",
            "clear_time": "9:00",
            "sound_type": "Standard Speakers",
            "has_ceremony_sound": False,
            "planner_name": "",
        }
        path = self._write_json(data)
        try:
            booking = parse_booking_data(path)
            self.assertEqual(booking["client_full"], "Little Hills Spring Social & Showcase")
            self.assertEqual(booking["client_display"], "Little Hills Spring Social & Showcase")
            self.assertEqual(booking["venue_name"], "Little Hills & Gardens")
        finally:
            os.unlink(path)

    def test_fm_format_html_entities_decoded(self):
        data = {
            "FMeventDate": "05/02/2026",
            "FMstartTime": "3:00",
            "FMendTime": "9:00",
            "FMclient": "Smith &amp; Jones",
            "FMvenue": "Anderson &amp; Co. Estate",
            "FMvenueAddress": "1 Main St***Faketown, CA 99999",
            "FMDJ1": "Paul Burchfield",
            "FMDJ2": "",
            "FMsound": "Standard Speakers",
            "FMcersound": "0",
            "MailCoordinator": "",
        }
        path = self._write_json(data)
        try:
            booking = parse_booking_data(path)
            self.assertEqual(booking["client_full"], "Smith & Jones")
            self.assertEqual(booking["client_display"], "Smith & Jones")
            self.assertEqual(booking["venue_name"], "Anderson & Co. Estate")
        finally:
            os.unlink(path)


# =============================================================================
# Mock Client Tests
# =============================================================================

class TestMockSheetsClient(unittest.TestCase):
    """Test the mock sheets client for dry-run functionality."""

    def test_default_row_data(self):
        mock = MockSheetsClient()
        data = mock.get_row_data(5, 2026)
        self.assertEqual(data["Henry"], "")
        self.assertEqual(data["Woody"], "")

    def test_custom_row_data(self):
        mock = MockSheetsClient()
        mock.set_mock_row(2026, 5, {"Henry": "BOOKED", "Woody": "OUT", "Paul": ""})
        data = mock.get_row_data(5, 2026)
        self.assertEqual(data["Henry"], "BOOKED")
        self.assertEqual(data["Woody"], "OUT")

    def test_write_tracking(self):
        mock = MockSheetsClient()
        mock.write_cell(5, 6, "BOOKED", 2026)
        mock.write_cell(5, 5, "BACKUP", 2026)
        self.assertEqual(len(mock.writes), 2)
        self.assertEqual(mock.writes[0]["value"], "BOOKED")
        self.assertEqual(mock.writes[1]["value"], "BACKUP")

    def test_bold_default(self):
        mock = MockSheetsClient()
        self.assertFalse(mock.is_cell_bold(2026, 5, 5))

    def test_bold_custom(self):
        mock = MockSheetsClient()
        mock.set_mock_bold(2026, 5, 5, True)
        self.assertTrue(mock.is_cell_bold(2026, 5, 5))


# =============================================================================
# Integration-Level Dry Run Tests
# =============================================================================

class TestDryRunFlow(unittest.TestCase):
    """Test the full flow using dry-run mode (no external calls)."""

    def setUp(self):
        # The conflict check reads the live calendar over CalDAV even in dry-run.
        # Stub it so these tests never touch the server and see an empty date.
        patcher = mock.patch("gig_booking_manager.check_calendar_conflicts", return_value=[])
        self.conflicts = patcher.start()
        self.addCleanup(patcher.stop)

    def _write_json(self, data):
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
        return path

    def test_normal_booking_dry_run(self):
        data = {
            "event_date": "2026-11-18",
            "client_name": "Test Booking and Delete Me",
            "assigned_dj": "Paul Burchfield",
            "venue_name": "Fake Venue",
            "venue_street": "123 Test Street",
            "venue_city_state_zip": "Testville, CA 99999",
            "setup_time": "4:00",
            "clear_time": "10:00",
            "sound_type": "Standard Speakers",
            "has_ceremony_sound": True,
            "planner_name": "Fake Planner",
        }
        path = self._write_json(data)
        try:
            manager = GigBookingManager(dry_run=True, test_mode=True)
            success = manager.run(path)
            self.assertTrue(success)

            # Verify the mock write happened
            self.assertEqual(len(manager.sheets.writes), 1)
            write = manager.sheets.writes[0]
            self.assertEqual(write["value"], "BOOKED")
            self.assertEqual(write["col"], COLUMN_MAPS[2026]["Paul"])
        finally:
            os.unlink(path)

    def test_conflict_detected_dry_run(self):
        data = {
            "event_date": "2026-11-18",
            "client_name": "Test Conflict Client",
            "assigned_dj": "Paul Burchfield",
            "venue_name": "Test Venue",
            "setup_time": "4:00",
            "clear_time": "10:00",
            "sound_type": "Standard Speakers",
            "has_ceremony_sound": False,
        }
        path = self._write_json(data)
        try:
            manager = GigBookingManager(dry_run=True, test_mode=True)
            # Pre-populate Paul's cell with BOOKED
            manager.sheets.set_mock_row(2026, 5, {
                "Henry": "", "Woody": "", "Paul": "BOOKED",
                "Stefano": "", "Felipe": "", "TBA": "", "Stephanie": "",
            })
            success = manager.run(path)
            self.assertFalse(success)  # Should halt on conflict
            self.assertEqual(len(manager.sheets.writes), 0)  # No writes
        finally:
            os.unlink(path)

    def test_unassigned_booking_dry_run(self):
        data = {
            "event_date": "2026-12-08",
            "client_name": "Fake Unassigned and Test Client",
            "assigned_dj": "Unassigned",
            "secondary_dj": "Paul Burchfield",
            "venue_name": "Test Venue TBA",
            "setup_time": "5:00",
            "clear_time": "11:00",
            "sound_type": "Standard Speakers",
            "has_ceremony_sound": False,
        }
        path = self._write_json(data)
        try:
            manager = GigBookingManager(dry_run=True, test_mode=True)
            success = manager.run(path)
            self.assertTrue(success)

            # Should write to TBA column, not a DJ column
            self.assertEqual(len(manager.sheets.writes), 1)
            write = manager.sheets.writes[0]
            self.assertEqual(write["value"], "BOOKED")
            self.assertEqual(write["col"], COLUMN_MAPS[2026]["TBA"])
        finally:
            os.unlink(path)

    def test_unassigned_tba_increment_dry_run(self):
        data = {
            "event_date": "2026-12-08",
            "client_name": "Test TBA Increment Client",
            "assigned_dj": "Unassigned",
            "venue_name": "Test Venue",
            "setup_time": "5:00",
            "clear_time": "11:00",
            "sound_type": "Standard Speakers",
            "has_ceremony_sound": False,
        }
        path = self._write_json(data)
        try:
            manager = GigBookingManager(dry_run=True, test_mode=True)
            # TBA already has one booking
            manager.sheets.set_mock_row(2026, 5, {
                "Henry": "", "Woody": "", "Paul": "",
                "Stefano": "", "Felipe": "", "TBA": "BOOKED", "Stephanie": "",
            })
            success = manager.run(path)
            self.assertTrue(success)

            write = manager.sheets.writes[0]
            self.assertEqual(write["value"], "BOOKED x 2")
        finally:
            os.unlink(path)

    def test_calendar_read_failure_halts_booking(self):
        """A calendar that can't be read must never pass as 'no conflicts'."""
        self.conflicts.side_effect = CalendarReadError("server down")
        data = {
            "event_date": "2026-11-18",
            "client_name": "Test Calendar Down Client",
            "assigned_dj": "Paul Burchfield",
            "venue_name": "Test Venue",
            "setup_time": "4:00",
            "clear_time": "10:00",
            "sound_type": "Standard Speakers",
            "has_ceremony_sound": False,
        }
        path = self._write_json(data)
        try:
            manager = GigBookingManager(dry_run=True, test_mode=True)
            success = manager.run(path)
            self.assertFalse(success)
            self.assertEqual(len(manager.sheets.writes), 0)
        finally:
            os.unlink(path)


# =============================================================================
# Calendar Conflict Check Tests
# =============================================================================

class TestCheckCalendarConflicts(unittest.TestCase):

    def check(self, events, bracket="[PB]"):
        with mock.patch("gig_booking_manager.calendar_read.fetch_events",
                        return_value=events) as fetch:
            result = check_calendar_conflicts(datetime(2026, 9, 24), bracket)
        return result, fetch

    def test_reads_gigs_and_unavailable_for_that_day(self):
        _, fetch = self.check([])
        names, start, end = fetch.call_args[0][:3]
        self.assertEqual(names, ["Gigs", "Unavailable"])
        self.assertEqual((start, end), (date(2026, 9, 24), date(2026, 9, 24)))

    def test_finds_dj_event(self):
        result, _ = self.check([(date(2026, 9, 24), "[PB] Nicole and Tommy")])
        self.assertEqual(result, ["[PB] Nicole and Tommy"])

    def test_ignores_other_djs_and_non_booking_entries(self):
        result, _ = self.check([
            (date(2026, 9, 24), "[HK] Starry Foundation SF"),
            (date(2026, 9, 24), "[PB] BACKUP DJ"),
            (date(2026, 9, 24), "[PB] DAD-DUTY"),
            (date(2026, 9, 24), "[PB] Hold to DJ Smith"),
            (date(2026, 9, 24), "[PB] OK to Book"),
        ])
        self.assertEqual(result, [])

    def test_finds_joint_events_in_either_bracket_format(self):
        result, _ = self.check([
            (date(2026, 9, 24), "[PB, WM] CASA of San Mateo County Fundraiser"),
            (date(2026, 9, 24), "[WM/HK] Memorial Service"),
        ], bracket="[WM]")
        self.assertEqual(result, ["[PB, WM] CASA of San Mateo County Fundraiser",
                                  "[WM/HK] Memorial Service"])

    def test_no_partial_initials_match(self):
        result, _ = self.check([(date(2026, 9, 24), "[PB/HK] Smith Wedding")], bracket="[P]")
        self.assertEqual(result, [])

    def test_ignores_events_starting_another_day(self):
        """An event running past midnight from the day before is not this day's booking."""
        result, _ = self.check([(date(2026, 9, 23), "[PB] Late Night Party")])
        self.assertEqual(result, [])

    def test_read_failure_raises_not_empty(self):
        with mock.patch("gig_booking_manager.calendar_read.fetch_events",
                        side_effect=CalendarReadError("server down")):
            with self.assertRaises(CalendarReadError):
                check_calendar_conflicts(datetime(2026, 9, 24), "[PB]")


# =============================================================================
# Column Map Validation Tests
# =============================================================================

class TestColumnMaps(unittest.TestCase):
    """Verify column mappings are correct for each year."""

    def test_2026_columns(self):
        cols = COLUMN_MAPS[2026]
        self.assertEqual(cols["Date"], 1)     # A
        self.assertEqual(cols["Henry"], 4)    # D
        self.assertEqual(cols["Woody"], 5)    # E
        self.assertEqual(cols["Paul"], 6)     # F
        self.assertEqual(cols["Stefano"], 7)  # G
        self.assertEqual(cols["Felipe"], 8)   # H
        self.assertEqual(cols["TBA"], 9)      # I
        self.assertEqual(cols["Stephanie"], 11)  # K
        self.assertEqual(cols["AAG"], 12)     # L

    def test_2027_columns(self):
        cols = COLUMN_MAPS[2027]
        self.assertEqual(cols["Stephanie"], 8)   # H (moved from K)
        self.assertEqual(cols["AAG"], 10)         # J (moved from L)
        self.assertEqual(cols["Felipe"], 12)      # L (moved from H)

    def test_all_years_have_required_columns(self):
        required = ["Date", "Henry", "Woody", "Paul", "Stefano", "TBA"]
        for year, cols in COLUMN_MAPS.items():
            for col in required:
                self.assertIn(col, cols, f"Missing {col} in {year} column map")


if __name__ == "__main__":
    unittest.main()


class FakeCalendarApp:
    """Stands in for calendar_read.CalendarWriter (create) and, installed with
    `with app.installed():`, for calendar_read.delete_events; records every edit."""

    def __init__(self, fail=None):
        self.deleted = []
        self.created = []
        self.fail = fail

    def __call__(self, calendar_name, uids):
        if self.fail:
            from calendar_read import CalendarWriteError
            raise CalendarWriteError(self.fail)
        self.deleted.extend(uids)
        return len(uids)

    def installed(self):
        import calendar_read
        return mock.patch.object(calendar_read, "delete_events", self)

    def create_event(self, title, start, end, location="", allday=False, invitee_email=None):
        if self.fail:
            from calendar_read import CalendarWriteError
            raise CalendarWriteError(self.fail)
        self.created.append(dict(title=title, start=start, end=end, location=location,
                                 allday=allday, invitee_email=invitee_email))


class TestDeleteHoldCalendarEvent(unittest.TestCase):
    """RESERVED -> BOOKED removes the 'Hold to DJ' event: found over CalDAV,
    deleted over CalDAV by uid as the scheduling account."""

    DATE = datetime(2026, 9, 26)

    @staticmethod
    def listing_of(*pairs):
        return lambda calendar_name, day: list(pairs)

    def test_hold_found_is_deleted_by_id(self):
        import gig_booking_manager
        app = FakeCalendarApp()
        with app.installed():
            deleted = gig_booking_manager.delete_hold_calendar_event(
            self.DATE, "[PB]",
            fetch_day=self.listing_of(("u7", "[PB] Hold to DJ"), ("u1", "[PB] Chen and Lee")))
        self.assertTrue(deleted)
        self.assertEqual(app.deleted, ["u7"])

    def test_ok_to_book_is_a_hold_too(self):
        """Stefano's 2027 availability is on the Gigs calendar as "[SB] OK to Book";
        once he is booked it goes, like Hold to DJ (Paul, 2026-12-08)."""
        import gig_booking_manager
        app = FakeCalendarApp()
        with app.installed():
            deleted = gig_booking_manager.delete_hold_calendar_event(
            self.DATE, "[SB]",
            fetch_day=self.listing_of(("u3", "[SB] OK to Book"), ("u4", "[SB] Hold to DJ"),
                                      ("u5", "[PB] OK to Book")))
        self.assertTrue(deleted)
        self.assertEqual(sorted(app.deleted), ["u3", "u4"])

    def test_no_hold_deletes_nothing(self):
        import gig_booking_manager
        app = FakeCalendarApp()
        with app.installed():
            deleted = gig_booking_manager.delete_hold_calendar_event(
            self.DATE, "[PB]", fetch_day=self.listing_of(("u8", "[HK] Hold to DJ")))
        self.assertFalse(deleted)
        self.assertEqual(app.deleted, [])

    def test_caldav_failure_is_false_and_writes_nothing(self):
        import gig_booking_manager
        from calendar_read import CalendarReadError
        app = FakeCalendarApp()
        def broken(calendar_name, day):
            raise CalendarReadError("server down")
        with app.installed():
            deleted = gig_booking_manager.delete_hold_calendar_event(self.DATE, "[PB]", fetch_day=broken)
        self.assertFalse(deleted)
        self.assertEqual(app.deleted, [])

    def test_write_failure_raises_instead_of_reading_as_no_hold(self):
        # Before 2026-11-03 this returned False and the booking carried on with
        # the hold still on the calendar and one log line nobody reads.
        import gig_booking_manager
        from calendar_read import CalendarWriteError
        app = FakeCalendarApp(fail="CalDAV: 500 Internal Server Error")
        with self.assertRaises(CalendarWriteError):
            with app.installed():
                gig_booking_manager.delete_hold_calendar_event(
                self.DATE, "[PB]", fetch_day=self.listing_of(("u7", "[PB] Hold to DJ")))


class TestCreateCalendarEvents(unittest.TestCase):
    """The two create functions build title, location and invitee and hand them
    to CalendarWriter.create_event; the iCalendar text itself is calendar_read's job."""

    def booking(self, dj="Woody"):
        initials = {"Woody": "WM", "Paul": "PB", "Unassigned": "UP"}[dj]
        return {
            "client_display": "Netta and Gawesha", "dj_initials_bracket": f"[{initials}]",
            "dj_short_name": dj, "has_planner": False, "event_type": "Wedding",
            "sound_type": "Standard Speakers", "venue_name": "Nestldown",
            "venue_street": "1 Nestldown Dr", "venue_city_state_zip": "Los Gatos, CA 95033",
            "dj2_full_name": "", "date": datetime(2027, 6, 17),
        }

    def test_timed_event_carries_title_location_and_dj_invite(self):
        import gig_booking_manager
        app = FakeCalendarApp()
        start, end = datetime(2027, 6, 17, 17, 0), datetime(2027, 6, 17, 22, 0)
        title = gig_booking_manager.create_timed_calendar_event(self.booking("Woody"), start, end, app=app)
        self.assertEqual(title, "[WM] Netta and Gawesha")
        self.assertEqual(app.created, [dict(
            title="[WM] Netta and Gawesha", start=start, end=end,
            location="Nestldown, 1 Nestldown Dr, Los Gatos, CA 95033",
            allday=False, invitee_email="woody@bigfundj.com")])

    def test_test_mode_invites_paul(self):
        import gig_booking_manager
        app = FakeCalendarApp()
        gig_booking_manager.create_timed_calendar_event(
            self.booking("Woody"), datetime(2027, 6, 17, 17), datetime(2027, 6, 17, 22),
            test_mode=True, app=app)
        self.assertEqual(app.created[0]["invitee_email"], "paul@bigfundj.com")

    def test_unassigned_booking_invites_nobody(self):
        import gig_booking_manager
        app = FakeCalendarApp()
        gig_booking_manager.create_timed_calendar_event(
            self.booking("Unassigned"), datetime(2027, 6, 17, 17), datetime(2027, 6, 17, 22), app=app)
        self.assertIsNone(app.created[0]["invitee_email"])

    def test_backup_event_is_allday_and_invites_the_backup(self):
        import gig_booking_manager
        app = FakeCalendarApp()
        title = gig_booking_manager.create_allday_backup_event(datetime(2027, 6, 17), "Henry", app=app)
        self.assertEqual(title, "[HK] BACKUP DJ")
        self.assertEqual(app.created[0]["title"], "[HK] BACKUP DJ")
        self.assertTrue(app.created[0]["allday"])
        self.assertEqual(app.created[0]["invitee_email"], "henry@bigfundj.com")
        self.assertEqual(app.created[0]["start"], datetime(2027, 6, 17))

    def test_create_failure_raises_runtime_error_as_before(self):
        import gig_booking_manager
        app = FakeCalendarApp(fail="boom")
        with self.assertRaises(RuntimeError) as cm:
            gig_booking_manager.create_allday_backup_event(datetime(2027, 6, 17), "Henry", app=app)
        self.assertIn("boom", str(cm.exception))


class TestShowWarningDialog(unittest.TestCase):
    """2026-11-03: the dialog's 60s timeout raised and ended a cancellation
    before the backup event, the turned-away check and the booking log form."""

    @mock.patch("gig_booking_manager.subprocess.run")
    def test_expiry_is_swallowed_and_printed(self, mock_run):
        import io, contextlib
        import gig_booking_manager
        import subprocess as sp
        mock_run.side_effect = sp.TimeoutExpired(cmd="osascript", timeout=1800)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            gig_booking_manager.show_warning_dialog("Cancel Booking — Calendar:\n\nCould not delete")
        self.assertIn("expired", out.getvalue().lower())
        self.assertIn("Cancel Booking — Calendar:", out.getvalue())

    @mock.patch("gig_booking_manager.subprocess.run")
    def test_waits_long_enough_to_step_away(self, mock_run):
        import gig_booking_manager
        gig_booking_manager.show_warning_dialog("x")
        self.assertEqual(mock_run.call_args.kwargs.get("timeout"), 1800)
