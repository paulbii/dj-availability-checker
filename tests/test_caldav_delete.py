#!/usr/bin/env python3
"""
Calendar events are deleted over CalDAV as the scheduling account (the
organizer), never through Calendar.app.

Bug being fixed (2026-12-09): Calendar.app's `event id "<uid>"` ignores the
`tell calendar "Gigs"` scope and returns the first event anywhere with that
UID. On Paul's Mac that is the attendee copy of the event (Paul's own account,
and Henry's, are set up there), and deleting an attendee copy is sent as a
DECLINE. Cancelling Paul's 1/23/27 Oceano booking declined his invitation and
left the Gigs event in place. Deleting the organizer's copy over CalDAV
removes the event and the server marks every attendee copy CANCELLED
(verified live on a throwaway event the same day).
"""

import unittest
from datetime import datetime
from unittest.mock import patch, MagicMock

import calendar_read
import cancel_booking
import gig_booking_manager


class FakeEvent:
    def __init__(self, uid, store):
        self.uid, self.store = uid, store

    def delete(self):
        self.store.deleted.append(self.uid)


class FakeCalendar:
    def __init__(self, uids):
        self.uids = set(uids)
        self.deleted = []

    def event_by_uid(self, uid):
        if uid not in self.uids:
            from caldav.lib.error import NotFoundError
            raise NotFoundError(uid)
        return FakeEvent(uid, self)


def _connect_with(cal):
    return lambda names: {names[0]: cal}


class TestDeleteEvents(unittest.TestCase):
    def test_deletes_each_uid_and_counts(self):
        cal = FakeCalendar(["A", "B", "C"])
        n = calendar_read.delete_events("Gigs", ["A", "C"], connect=_connect_with(cal))
        self.assertEqual(n, 2)
        self.assertEqual(cal.deleted, ["A", "C"])

    def test_unknown_calendar_is_an_error(self):
        with self.assertRaises(calendar_read.CalendarWriteError):
            calendar_read.delete_events("Nope", ["A"], connect=_connect_with(FakeCalendar(["A"])))

    def test_missing_uid_is_an_error_not_silence(self):
        cal = FakeCalendar(["A"])
        with self.assertRaises(calendar_read.CalendarWriteError):
            calendar_read.delete_events("Gigs", ["A", "ZZZ"], connect=_connect_with(cal))
        self.assertEqual(cal.deleted, ["A"])   # the one before the failure is gone

    def test_connection_failure_is_an_error(self):
        def broken(names):
            raise RuntimeError("no network")
        with self.assertRaises(calendar_read.CalendarWriteError):
            calendar_read.delete_events("Gigs", ["A"], connect=broken)

    def test_organizer_credentials_are_used(self):
        """The delete must go out as the scheduling account, whose calendar
        home Gigs lives in, so the server treats it as the organizer's delete."""
        self.assertEqual(calendar_read.CALDAV_WRITE_SERVICE, "bigfun-caldav-schedule")
        with patch.object(calendar_read, "_connect_with_service") as conn:
            conn.return_value = {"Gigs": FakeCalendar(["A"])}
            calendar_read.delete_events("Gigs", ["A"])
            conn.assert_called_once_with(calendar_read.CALDAV_WRITE_SERVICE, ["Gigs"])


class TestCancelBookingUsesCalDAV(unittest.TestCase):
    def test_delete_speaks_the_protocol(self):
        with patch.object(calendar_read, "delete_events", return_value=2) as d:
            self.assertEqual(cancel_booking._delete(["A", "B"]), ("deleted", 2))
            d.assert_called_once_with(cancel_booking.CALENDAR_NAME, ["A", "B"])

    def test_write_failure_is_error_never_not_found(self):
        with patch.object(calendar_read, "delete_events",
                          side_effect=calendar_read.CalendarWriteError("boom")):
            status, msg = cancel_booking._delete(["A"])
        self.assertEqual(status, "error")
        self.assertIn("boom", msg)

    def test_booking_event_deleted_over_caldav(self):
        listing = [("U1", "[PB] Cienna and Joseph"), ("U2", "[HK] Prom")]
        with patch.object(calendar_read, "delete_events", return_value=1) as d:
            status, n = cancel_booking.delete_booking_calendar_event(
                datetime(2027, 1, 23), "[PB]", ["[PB] Cienna and Joseph"], fetch_day=lambda c, d: listing)
        self.assertEqual((status, n), ("deleted", 1))
        d.assert_called_once_with(cancel_booking.CALENDAR_NAME, ["U1"])

    def test_calendar_app_no_longer_deletes(self):
        import importlib.util
        self.assertIsNone(importlib.util.find_spec("calendar_app"))   # module retired 2026-12-09
        self.assertFalse(hasattr(cancel_booking, "CalendarApp"))


class TestHoldDeleteUsesCalDAV(unittest.TestCase):
    def test_hold_deleted_over_caldav(self):
        listing = [("H1", "[SB] OK to Book"), ("X", "[SB] Coleen and Keigo")]
        with patch.object(calendar_read, "delete_events", return_value=1) as d:
            ok = gig_booking_manager.delete_hold_calendar_event(
                datetime(2027, 3, 27), "[SB]", fetch_day=lambda c, d: listing)
        self.assertTrue(ok)
        d.assert_called_once_with(gig_booking_manager.CALENDAR_NAME, ["H1"])

    def test_no_hold_means_false_and_no_delete(self):
        with patch.object(calendar_read, "delete_events") as d:
            ok = gig_booking_manager.delete_hold_calendar_event(
                datetime(2027, 3, 27), "[SB]", fetch_day=lambda c, d: [("X", "[SB] Coleen and Keigo")])
        self.assertFalse(ok)
        d.assert_not_called()

    def test_write_failure_raises_for_the_caller(self):
        with patch.object(calendar_read, "delete_events",
                          side_effect=calendar_read.CalendarWriteError("boom")):
            with self.assertRaises(calendar_read.CalendarWriteError):
                gig_booking_manager.delete_hold_calendar_event(
                    datetime(2027, 3, 27), "[SB]", fetch_day=lambda c, d: [("H1", "[SB] OK to Book")])


if __name__ == "__main__":
    unittest.main()
