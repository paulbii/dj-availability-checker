#!/usr/bin/env python3
"""
get_full_inquiries_for_date (dj_core): a blank Decision Date means the day the
row was logged (the tracker form says "leave blank for today's date"), so it
falls back to the Timestamp's date instead of showing '—'. Cancel Booking's
turned-away list filters on this date and was dropping those rows.
"""

import unittest
from unittest.mock import patch, MagicMock

import dj_core


def _row(ts, decision=""):
    return {"Timestamp": ts, "Event Date": "6/17/2027", "Venue (if known)": "Nestldown",
            "Resolution": "Full", "Inquiry Date": "", "Decision Date": decision}


def _fake_spreadsheet(rows):
    sheet = MagicMock()
    sheet.get_all_records.return_value = rows
    spreadsheet = MagicMock()
    spreadsheet.worksheet.return_value = sheet
    return spreadsheet


class TestFullInquiriesDecisionDate(unittest.TestCase):
    def _call(self, rows):
        with patch.object(dj_core, "open_spreadsheet_with_retry",
                          return_value=_fake_spreadsheet(rows)):
            return dj_core.get_full_inquiries_for_date("Thu 6/17", client=None, year=2027)

    def test_blank_decision_date_uses_timestamp_date(self):
        result = self._call([_row("11/3/2026 9:41:13")])
        self.assertEqual(result[0]["decision_date"], "11/3/2026")

    def test_entered_decision_date_is_kept(self):
        result = self._call([_row("11/3/2026 9:41:13", "10/30/2026")])
        self.assertEqual(result[0]["decision_date"], "10/30/2026")

    def test_blank_both_shows_dash(self):
        result = self._call([_row("")])
        self.assertEqual(result[0]["decision_date"], "—")


if __name__ == "__main__":
    unittest.main()
