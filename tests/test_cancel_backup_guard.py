#!/usr/bin/env python3
"""
Cancel Booking must not offer to remove the backup DJ while another booking
remains on the same date.

Bug being fixed (2026-12-09): cancelling Paul's 1/23/27 Oceano event asked
whether to clear Woody's BACKUP, although Henry was still BOOKED that day and
Woody was covering him. find_backup_dj only looked for a BACKUP cell; nothing
looked at the other columns.
"""

import unittest
from datetime import date
from unittest.mock import patch, MagicMock

import cancel_booking
from gig_booking_manager import MockSheetsClient


def _row(**cells):
    row = {"Henry": "", "Woody": "", "Paul": "", "Stefano": "",
           "Stephanie": "", "TBA": "", "AAG": "", "Felipe": ""}
    row.update(cells)
    return row


class TestRemainingBookings(unittest.TestCase):
    def test_another_dj_booked_is_reported(self):
        row = _row(Henry="BOOKED", Woody="BACKUP", Paul="BOOKED")
        self.assertEqual(cancel_booking.remaining_bookings(row, "Paul"), ["Henry"])

    def test_tba_booking_counts(self):
        row = _row(Paul="BOOKED", TBA="BOOKED", Woody="BACKUP")
        self.assertEqual(cancel_booking.remaining_bookings(row, "Paul"), ["TBA"])

    def test_reserved_counts(self):
        row = _row(Paul="BOOKED", Stefano="RESERVED")
        self.assertEqual(cancel_booking.remaining_bookings(row, "Paul"), ["Stefano"])

    def test_cancelled_dj_own_cell_and_backup_are_ignored(self):
        row = _row(Paul="BOOKED", Woody="BACKUP", Stefano="OK", Felipe="DAD")
        self.assertEqual(cancel_booking.remaining_bookings(row, "Paul"), [])

    def test_compound_backup_cell_is_not_a_booking(self):
        row = _row(Paul="BOOKED", Felipe="DAD, BACKUP")
        self.assertEqual(cancel_booking.remaining_bookings(row, "Paul"), [])

    def test_setup_and_wedfaire_do_not_count(self):
        row = _row(Paul="BOOKED", Henry="SETUP", Woody="WEDFAIRE")
        self.assertEqual(cancel_booking.remaining_bookings(row, "Paul"), [])

    def test_aag_hold_does_not_count(self):
        row = _row(Paul="BOOKED", AAG="RESERVED")
        self.assertEqual(cancel_booking.remaining_bookings(row, "Paul"), [])

    def test_case_and_whitespace_tolerant(self):
        row = _row(Paul="BOOKED", Henry=" booked ")
        self.assertEqual(cancel_booking.remaining_bookings(row, "Paul"), ["Henry"])


def _booking():
    return {
        "date": date(2027, 1, 23), "year": 2027, "dj_short_name": "Paul",
        "dj_initials": "PB", "dj_initials_bracket": "[PB]",
        "date_display": "Sat 1/23", "venue_name": "Oceano Hotel",
        "client_display": "Cienna and Joseph", "event_type": "Wedding",
        "is_unassigned": False, "has_planner": False, "setup_helper": "",
    }


class TestCancelFlowBackupDialog(unittest.TestCase):
    """The dialog itself is the thing under test, so it is the one mock that
    matters; the calendar, form and notification are stubbed to keep the run
    off the real systems."""

    def _run(self, row):
        sheets = MockSheetsClient()
        sheets.set_mock_row(2027, 5, row)
        ask = MagicMock(return_value=False)
        with patch.object(cancel_booking, "parse_booking_data", return_value=_booking()), \
             patch.object(cancel_booking, "SheetsClient", return_value=sheets), \
             patch.object(cancel_booking, "ask_remove_backup", ask), \
             patch.object(cancel_booking, "CalendarApp", MagicMock()), \
             patch.object(cancel_booking, "delete_booking_calendar_event",
                          return_value=("deleted", 1)), \
             patch.object(cancel_booking, "show_notification"), \
             patch.object(cancel_booking, "open_cancel_form", return_value="url"), \
             patch.object(cancel_booking.BookingCanceller, "_check_turned_away"):
            canceller = cancel_booking.BookingCanceller(credentials_path="x", dry_run=False)
            canceller.run("fake.json")
        return ask, canceller

    def test_no_dialog_when_another_dj_is_still_booked(self):
        ask, canceller = self._run(_row(Henry="BOOKED", Woody="BACKUP", Paul="BOOKED"))
        ask.assert_not_called()
        self.assertTrue(any("Henry" in a and "kept" in a.lower() for a in canceller.actions),
                        canceller.actions)

    def test_dialog_shown_when_nothing_else_is_booked(self):
        ask, _ = self._run(_row(Woody="BACKUP", Paul="BOOKED"))
        ask.assert_called_once()


if __name__ == "__main__":
    unittest.main()
