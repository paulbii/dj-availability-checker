#!/usr/bin/env python3
"""
The Streamlit app takes the year from the date typed, never from a dropdown.

Henry entered 2027/07/11 on 2026-12-08 and got the 2026 row, because the
year lived in a sidebar dropdown (default 2026) that his window had
collapsed. These tests pin the year to the date on every tab's inputs and
run the Check Date tab end to end with dj_core mocked.

2026-12-08, later the same day: the calendar widget went too. Dates are typed
as MM-DD-YY in a plain text box, and Enter runs the check (each tab's inputs
sit in a form), the way the terminal and GUI versions take a date.
"""

import sys
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from streamlit.testing.v1 import AppTest  # noqa: E402

import dj_core  # noqa: E402
import dj_app  # noqa: E402


class TestDateHelpers(unittest.TestCase):

    def test_single_date_carries_its_year(self):
        self.assertEqual(dj_app.sheet_and_month_day(date(2027, 7, 11)), ("2027", "07-11"))
        self.assertEqual(dj_app.sheet_and_month_day(date(2026, 1, 9)), ("2026", "01-09"))

    def test_heading_is_day_and_mm_dd_yy(self):
        self.assertEqual(dj_app.date_heading(date(2027, 7, 11)), "Sun 07-11-27")
        self.assertEqual(dj_app.date_heading(datetime(2026, 12, 8, 15, 0)), "Tue 12-08-26")

    def test_range_in_one_year(self):
        year, start, end = dj_app.same_year_range(date(2027, 6, 1), date(2027, 9, 30))
        self.assertEqual(year, "2027")
        self.assertEqual((start, end), (datetime(2027, 6, 1), datetime(2027, 9, 30)))

    def test_range_across_years_is_refused(self):
        with self.assertRaises(ValueError):
            dj_app.same_year_range(date(2026, 12, 1), date(2027, 1, 31))

    def test_range_backwards_is_refused(self):
        with self.assertRaises(ValueError):
            dj_app.same_year_range(date(2027, 9, 30), date(2027, 6, 1))

    def test_typed_date_mm_dd_yy(self):
        self.assertEqual(dj_app.parse_typed_date("07-11-27"), date(2027, 7, 11))
        self.assertEqual(dj_app.parse_typed_date("01-09-26"), date(2026, 1, 9))

    def test_typed_date_tolerates_other_spellings(self):
        for text in ("7-11-27", "07/11/27", "07/11/2027", "07-11-2027", " 07-11-27 "):
            self.assertEqual(dj_app.parse_typed_date(text), date(2027, 7, 11), text)

    def test_typed_date_needs_a_year(self):
        with self.assertRaises(ValueError):
            dj_app.parse_typed_date("07-11")

    def test_typed_date_refuses_nonsense_and_blank(self):
        for text in ("", "   ", None, "13-01-27", "next saturday", "07-32-27"):
            with self.assertRaises(ValueError, msg=repr(text)):
                dj_app.parse_typed_date(text)

    def test_typed_date_refuses_years_without_a_sheet(self):
        for text in ("07-11-25", "07-11-28"):
            with self.assertRaises(ValueError) as cm:
                dj_app.parse_typed_date(text)
            self.assertIn("2026", str(cm.exception))
            self.assertIn("2027", str(cm.exception))

    def test_typed_range_blank_end_is_dec_31_of_the_start_year(self):
        self.assertEqual(dj_app.typed_range("07-11-27", ""),
                         (date(2027, 7, 11), date(2027, 12, 31)))
        self.assertEqual(dj_app.typed_range("03-01-26", "03-31-26"),
                         (date(2026, 3, 1), date(2026, 3, 31)))

    def test_typed_range_blank_start_falls_back_only_when_told(self):
        self.assertEqual(dj_app.typed_range("", "", blank_start=date(2026, 1, 1)),
                         (date(2026, 1, 1), date(2026, 12, 31)))
        with self.assertRaises(ValueError):
            dj_app.typed_range("", "07-11-27")

    def test_default_date_stays_inside_the_sheets_we_have(self):
        self.assertEqual(dj_app.default_date(today=date(2026, 12, 8)), date(2026, 12, 8))
        self.assertEqual(dj_app.default_date(today=date(2025, 6, 1)), dj_app.FIRST_DATE)
        self.assertEqual(dj_app.default_date(today=date(2031, 6, 1)), dj_app.FIRST_DATE)


def _fake_date_data(sheet_name, month_day, *args):
    month, day = (int(p) for p in month_day.split("-"))
    date_obj = datetime(int(sheet_name), month, day)
    return {
        'formatted_date': date_obj.strftime("%a %-m/%-d"),
        'date_obj': date_obj,
        'selected_data': {'Date': date_obj.strftime("%a %-m/%-d"), 'TBA': '', 'AAG': ''},
        'gig_bookings': {'assigned': {}, 'unassigned': []},
        'availability': {
            'booked_count': 2, 'backup_count': 1, 'available_spots': 1,
            'available_booking': ['Paul'], 'available_backup': ['Paul'],
            'tba_bookings': 0, 'aag_reserved': False,
        },
        'aag_couple': '',
    }


class TestCheckDateTab(unittest.TestCase):
    """Runs dj_app.py under Streamlit's AppTest with the data layer mocked."""

    def check(self, typed):
        calls = []

        def date_data(sheet_name, month_day, *args):
            calls.append((sheet_name, month_day))
            return _fake_date_data(sheet_name, month_day)

        with mock.patch.object(dj_core, "init_google_sheets_from_dict",
                               return_value=(mock.Mock(), mock.Mock(), "sheet-id", mock.Mock())), \
             mock.patch.object(dj_core, "get_date_availability_data", side_effect=date_data), \
             mock.patch.object(dj_core, "get_venue_inquiries_for_date", return_value={}), \
             mock.patch.object(dj_core, "get_cache_info", return_value=None):
            at = AppTest.from_file(str(ROOT / "dj_app.py"), default_timeout=20)
            at.secrets["gcp_service_account"] = {"type": "service_account"}
            at.run()
            at.text_input(key="single_date").set_value(typed)
            [check] = [b for b in at.button if b.label == "Check Availability"]
            check.click()
            at.run()
        return at, calls

    def test_a_2027_date_reads_the_2027_sheet(self):
        at, calls = self.check("07-11-27")
        self.assertEqual(calls, [("2027", "07-11")])
        self.assertEqual([e.value for e in at.error], [])
        self.assertIn("Sun 07-11-27", at.subheader[0].value)

    def test_a_2026_date_reads_the_2026_sheet(self):
        at, calls = self.check("7-11-26")
        self.assertEqual(calls, [("2026", "07-11")])
        self.assertIn("Sat 07-11-26", at.subheader[0].value)

    def test_a_date_without_a_year_is_refused_before_any_lookup(self):
        at, calls = self.check("07-11")
        self.assertEqual(calls, [])
        self.assertEqual(len(at.error), 1)
        self.assertIn("MM-DD-YY", at.error[0].value)

    def test_no_year_dropdown_and_no_calendar_anywhere(self):
        at, _ = self.check("07-11-27")
        self.assertEqual([s.label for s in at.selectbox if s.label == "Year"], [])
        self.assertEqual(len(at.date_input), 0)
        self.assertEqual(at.text_input(key="single_date").value, "07-11-27")


if __name__ == "__main__":
    unittest.main()
