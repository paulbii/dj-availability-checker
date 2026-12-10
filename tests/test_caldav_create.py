#!/usr/bin/env python3
"""
Events are created and retitled-with-invite over CalDAV as the scheduling
account. Calendar.app is out of the buttons entirely.

2026-12-09: the server (now Fastmail behind caldav.love2tap.com) delivers
invitations itself: a VEVENT PUT with ORGANIZER scheduling@ and an ATTENDEE
came back SCHEDULE-STATUS=1.2 and Henry received and accepted it. The earlier
"CalDAV cannot invite" finding judged by email, which this server never sends
for either path. Calendar.app's `event id` also resolved to attendee copies
(see test_caldav_delete), so nothing is left for it to do.
"""

import unittest
from datetime import datetime, date
from unittest.mock import patch

import icalendar

import calendar_read
import gig_booking_manager
import assign_dj


class FakeResponse:
    def __init__(self, status): self.status = status


class FakeClient:
    def __init__(self, status=204):
        self.puts = []
        self.status = status

    def put(self, url, body, headers):
        self.puts.append((url, body, headers))
        return FakeResponse(self.status)


class FakeEvent:
    """A caldav Event stand-in: the parsed VCALENDAR, its URL and the client."""
    def __init__(self, uid, component=None, status=204):
        self.uid = uid
        self.url = f"https://example.test/gigs/{uid}.ics"
        self.client = FakeClient(status)
        cal = icalendar.Calendar()
        if component is not None:
            cal.add_component(component)
        self.icalendar_instance = cal

    @property
    def icalendar_component(self):
        return next(c for c in self.icalendar_instance.walk("VEVENT"))

    @property
    def saved(self):
        return len(self.client.puts)


class FakeCalendar:
    def __init__(self, events=()):
        self.events = {e.uid: e for e in events}
        self.saved_ics = []

    def save_event(self, ics):
        self.saved_ics.append(ics)
        cal = icalendar.Calendar.from_ical(ics)
        ev = next(c for c in cal.walk("VEVENT"))
        fe = FakeEvent(str(ev["UID"]), ev)
        self.events[fe.uid] = fe
        return fe

    def event_by_uid(self, uid):
        if uid not in self.events:
            from caldav.lib.error import NotFoundError
            raise NotFoundError(uid)
        return self.events[uid]


def _connect_with(cal):
    return lambda names: {names[0]: cal}


def _vevent(ics):
    return next(c for c in icalendar.Calendar.from_ical(ics).walk("VEVENT"))


class TestBuildVevent(unittest.TestCase):
    START, END = datetime(2027, 6, 17, 17, 0), datetime(2027, 6, 17, 22, 0)

    def test_timed_event_with_location_and_invitee(self):
        ics = calendar_read.build_event_ics("[WM] Netta and Gawesha", self.START, self.END,
                                            location="Nestldown, 1 Nestldown Dr, Los Gatos, CA 95033",
                                            invitee_email="woody@bigfundj.com")
        ev = _vevent(ics)
        self.assertEqual(str(ev["SUMMARY"]), "[WM] Netta and Gawesha")
        self.assertEqual(str(ev["LOCATION"]), "Nestldown, 1 Nestldown Dr, Los Gatos, CA 95033")
        self.assertEqual(ev["DTSTART"].dt.replace(tzinfo=None), self.START)
        self.assertEqual(ev["DTEND"].dt.replace(tzinfo=None), self.END)
        self.assertEqual(str(ev["DTSTART"].dt.tzinfo), "America/Los_Angeles")
        self.assertEqual(str(ev["ORGANIZER"]), "mailto:scheduling@bigfundj.com")
        att = ev["ATTENDEE"]
        self.assertEqual(str(att), "mailto:woody@bigfundj.com")
        self.assertEqual(att.params["RSVP"], "TRUE")
        self.assertEqual(att.params["PARTSTAT"], "NEEDS-ACTION")
        self.assertTrue(str(ev["UID"]))
        self.assertIn("DTSTAMP", ev)

    def test_no_invitee_means_no_attendee_but_still_an_organizer(self):
        ev = _vevent(calendar_read.build_event_ics("[UP] Netta and Gawesha", self.START, self.END))
        self.assertNotIn("ATTENDEE", ev)
        self.assertIn("ORGANIZER", ev)
        self.assertNotIn("LOCATION", ev)

    def test_allday_event_covers_one_day(self):
        ev = _vevent(calendar_read.build_event_ics("[HK] BACKUP DJ", datetime(2027, 6, 17), None,
                                                   allday=True, invitee_email="henry@bigfundj.com"))
        self.assertEqual(ev["DTSTART"].dt, date(2027, 6, 17))
        self.assertEqual(ev["DTEND"].dt, date(2027, 6, 18))
        self.assertEqual(ev["DTSTART"].params.get("VALUE"), "DATE")


class TestCreateEvent(unittest.TestCase):
    def test_saves_to_the_named_calendar_and_returns_the_uid(self):
        cal = FakeCalendar()
        uid = calendar_read.create_event("Gigs", "[WM] Netta and Gawesha",
                                         datetime(2027, 6, 17, 17), datetime(2027, 6, 17, 22),
                                         location="Nestldown", invitee_email="woody@bigfundj.com",
                                         connect=_connect_with(cal))
        self.assertEqual(len(cal.saved_ics), 1)
        self.assertEqual(str(_vevent(cal.saved_ics[0])["UID"]), uid)

    def test_unknown_calendar_and_failures_are_write_errors(self):
        with self.assertRaises(calendar_read.CalendarWriteError):
            calendar_read.create_event("Nope", "x", datetime(2027, 6, 17, 17), datetime(2027, 6, 17, 22),
                                       connect=_connect_with(FakeCalendar()))

        class Broken(FakeCalendar):
            def save_event(self, ics):
                raise RuntimeError("412 Precondition Failed")
        with self.assertRaises(calendar_read.CalendarWriteError) as cm:
            calendar_read.create_event("Gigs", "x", datetime(2027, 6, 17, 17), datetime(2027, 6, 17, 22),
                                       connect=_connect_with(Broken()))
        self.assertIn("412", str(cm.exception))

    def test_organizer_credentials_are_used(self):
        with patch.object(calendar_read, "_connect_with_service") as conn:
            conn.return_value = {"Gigs": FakeCalendar()}
            calendar_read.create_event("Gigs", "x", datetime(2027, 6, 17, 17), datetime(2027, 6, 17, 22))
            conn.assert_called_once_with(calendar_read.CALDAV_WRITE_SERVICE, ["Gigs"])


def _tba_component(with_organizer=False):
    ev = icalendar.Event()
    ev.add("UID", "U1"); ev.add("SUMMARY", "[UP] Netta and Gawesha")
    ev.add("DTSTART", datetime(2027, 6, 17, 17)); ev.add("DTEND", datetime(2027, 6, 17, 22))
    ev.add("SEQUENCE", 0)
    if with_organizer:
        ev.add("ORGANIZER", "mailto:scheduling@bigfundj.com")
    return ev


class TestRetitleAndInvite(unittest.TestCase):
    def test_sets_summary_adds_attendee_and_organizer_bumps_sequence_and_saves(self):
        fe = FakeEvent("U1", _tba_component())
        cal = FakeCalendar([fe])
        calendar_read.retitle_and_invite("Gigs", "U1", "[WM] Netta and Gawesha", "woody@bigfundj.com",
                                         connect=_connect_with(cal))
        ev = fe.icalendar_component
        self.assertEqual(str(ev["SUMMARY"]), "[WM] Netta and Gawesha")
        self.assertEqual(str(ev["ORGANIZER"]), "mailto:scheduling@bigfundj.com")
        self.assertEqual(str(ev["ATTENDEE"]), "mailto:woody@bigfundj.com")
        self.assertEqual(ev["ATTENDEE"].params["RSVP"], "TRUE")
        self.assertEqual(int(ev["SEQUENCE"]), 1)
        self.assertEqual(fe.saved, 1)

    def test_existing_organizer_is_kept_not_doubled(self):
        fe = FakeEvent("U1", _tba_component(with_organizer=True))
        calendar_read.retitle_and_invite("Gigs", "U1", "[WM] x", "woody@bigfundj.com",
                                         connect=_connect_with(FakeCalendar([fe])))
        organizers = fe.icalendar_component.get("ORGANIZER")
        self.assertFalse(isinstance(organizers, list), organizers)

    def test_refused_put_is_a_write_error(self):
        fe = FakeEvent("U1", _tba_component(), status=403)
        with self.assertRaises(calendar_read.CalendarWriteError) as cm:
            calendar_read.retitle_and_invite("Gigs", "U1", "[WM] x", "woody@bigfundj.com",
                                             connect=_connect_with(FakeCalendar([fe])))
        self.assertIn("403", str(cm.exception))

    def test_put_body_is_the_whole_edited_calendar(self):
        fe = FakeEvent("U1", _tba_component())
        calendar_read.retitle_and_invite("Gigs", "U1", "[WM] Netta and Gawesha", "woody@bigfundj.com",
                                         connect=_connect_with(FakeCalendar([fe])))
        url, body, headers = fe.client.puts[0]
        self.assertEqual(url, fe.url)
        sent = next(c for c in icalendar.Calendar.from_ical(body).walk("VEVENT"))
        self.assertEqual(str(sent["SUMMARY"]), "[WM] Netta and Gawesha")
        self.assertEqual(str(sent["ATTENDEE"]), "mailto:woody@bigfundj.com")
        self.assertNotIn("If-Match", {k.title() for k in headers})

    def test_missing_uid_is_a_write_error(self):
        with self.assertRaises(calendar_read.CalendarWriteError):
            calendar_read.retitle_and_invite("Gigs", "ZZZ", "[WM] x", "woody@bigfundj.com",
                                             connect=_connect_with(FakeCalendar()))


class TestCalendarWriter(unittest.TestCase):
    def test_writer_targets_gigs(self):
        w = calendar_read.CalendarWriter()
        with patch.object(calendar_read, "create_event", return_value="U9") as c, \
             patch.object(calendar_read, "retitle_and_invite") as r:
            w.create_event("[HK] BACKUP DJ", datetime(2027, 6, 17), None, allday=True,
                           invitee_email="henry@bigfundj.com")
            w.retitle_and_invite("U1", "[HK] x", "henry@bigfundj.com")
        c.assert_called_once_with("Gigs", "[HK] BACKUP DJ", datetime(2027, 6, 17), None,
                                  location="", allday=True, invitee_email="henry@bigfundj.com")
        r.assert_called_once_with("Gigs", "U1", "[HK] x", "henry@bigfundj.com")


class TestButtonsUseCalDAV(unittest.TestCase):
    def test_book_event_defaults_to_the_caldav_writer(self):
        with patch.object(calendar_read, "create_event", return_value="U9") as c:
            gig_booking_manager.create_allday_backup_event(datetime(2027, 6, 17), "Henry")
        self.assertEqual(c.call_args[0][:2], ("Gigs", "[HK] BACKUP DJ"))

    def test_book_event_write_failure_is_the_usual_runtime_error(self):
        with patch.object(calendar_read, "create_event",
                          side_effect=calendar_read.CalendarWriteError("boom")):
            with self.assertRaises(RuntimeError) as cm:
                gig_booking_manager.create_allday_backup_event(datetime(2027, 6, 17), "Henry")
        self.assertIn("boom", str(cm.exception))

    def test_calendar_app_is_gone(self):
        import importlib.util, os
        self.assertIsNone(importlib.util.find_spec("calendar_app"))
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for name in ("gig_booking_manager.py", "assign_dj.py", "cancel_booking.py", "backup_assigner.py"):
            src = open(os.path.join(here, name)).read()
            self.assertNotIn("CalendarApp", src, name)


if __name__ == "__main__":
    unittest.main()
