#!/usr/bin/env python3
"""gig_events: the Gig DB's events into the BIG FUN database each morning, and the
lookups that tell a booked couple's event type from it."""

import sqlite3
import unittest
from datetime import date

import gig_events as ge

DDL = """CREATE TABLE gig_events (event_date TEXT NOT NULL, client TEXT NOT NULL, venue_name TEXT NOT NULL DEFAULT '',
  event_type TEXT NOT NULL DEFAULT '', dj1 TEXT, dj2 TEXT, email1 TEXT, email2 TEXT, first_seen TEXT NOT NULL,
  last_seen TEXT NOT NULL, gone_since TEXT, PRIMARY KEY (event_date, client, venue_name))"""


def ev(d, client, venue="Kohl Mansion", kind="Wedding", e1="", e2=""):
    return {"event_date": d, "client_name": client, "venue_name": venue, "event_type": kind,
            "assigned_dj": "Paul Burchfield", "assigned_roadie_or_dj2": "", "email1": e1, "email2": e2}


class Fetch(unittest.TestCase):
    def test_one_call_a_week_covers_the_range_and_repeats_are_dropped(self):
        asked = []

        class Resp:
            status_code = 200
            def __init__(self, data): self._d = data
            def json(self): return self._d

        def get(url, timeout):
            asked.append(url.split("date=")[1])
            return Resp([ev("2027-01-05", "A and B")])     # every call returns the same event
        events = ge.fetch_events(date(2027, 1, 1), date(2027, 1, 31), get=get)
        self.assertEqual(asked, ["1/4/2027", "1/11/2027", "1/18/2027", "1/25/2027", "2/1/2027"])
        self.assertEqual(len(events), 1)

    def test_a_failed_call_raises_so_nothing_is_marked_gone(self):
        class Bad:
            status_code = 500
            def json(self): return []
        with self.assertRaises(RuntimeError):
            ge.fetch_events(date(2027, 1, 1), date(2027, 1, 10), get=lambda url, timeout: Bad())


class Store(unittest.TestCase):
    def setUp(self):
        self.con = sqlite3.connect(":memory:")
        self.con.execute(DDL)

    def rows(self):
        return {r[0]: r[1:] for r in self.con.execute(
            "SELECT client, event_type, first_seen, last_seen, gone_since FROM gig_events")}

    def test_new_seen_again_and_gone(self):
        span = (date(2027, 1, 1), date(2027, 12, 31))
        ge.store(self.con, [ev("2027-05-01", "A and B"), ev("2027-06-05", "C and D")], date(2026, 12, 13), *span)
        ge.store(self.con, [ev("2027-05-01", "A and B", kind="Wedding")], date(2026, 12, 14), *span)
        r = self.rows()
        self.assertEqual(r["A and B"], ("Wedding", "2026-12-13", "2026-12-14", None))
        self.assertEqual(r["C and D"], ("Wedding", "2026-12-13", "2026-12-13", "2026-12-14"))

    def test_a_gone_event_that_comes_back_is_listed_again(self):
        span = (date(2027, 1, 1), date(2027, 12, 31))
        ge.store(self.con, [ev("2027-06-05", "C and D")], date(2026, 12, 13), *span)
        ge.store(self.con, [], date(2026, 12, 14), *span)
        ge.store(self.con, [ev("2027-06-05", "C and D")], date(2026, 12, 15), *span)
        self.assertEqual(self.rows()["C and D"][3], None)

    def test_events_outside_the_pulled_range_are_left_alone(self):
        ge.store(self.con, [ev("2023-06-05", "Old")], date(2026, 12, 13), date(2023, 1, 1), date(2023, 12, 31))
        ge.store(self.con, [], date(2026, 12, 14), date(2027, 1, 1), date(2027, 12, 31))
        self.assertIsNone(self.rows()["Old"][3])


class Lookup(unittest.TestCase):
    EVENTS = [
        {"event_date": "2027-05-01", "venue_name": "Kohl Mansion", "event_type": "Wedding", "email1": "Ann@x.com", "email2": ""},
        {"event_date": "2027-05-01", "venue_name": "Nestldown", "event_type": "Corporate", "email1": "boss@co.com", "email2": ""},
        {"event_date": "2027-05-08", "venue_name": "Kohl Mansion", "event_type": "Wedding", "email1": "", "email2": ""},
        {"event_date": "2027-05-08", "venue_name": "Kohl", "event_type": "Birthday", "email1": "", "email2": ""},
    ]

    def test_by_email_on_the_same_date(self):
        self.assertEqual(ge.event_type_for("2027-05-01", emails={"ann@x.com"}, events=self.EVENTS), "Wedding")
        self.assertEqual(ge.event_type_for("2027-05-01", emails={"boss@co.com"}, events=self.EVENTS), "Corporate")

    def test_by_venue_when_one_event_there(self):
        self.assertEqual(ge.event_type_for("2027-05-01", venue_key="Nestldown", events=self.EVENTS), "Corporate")

    def test_two_events_at_one_venue_on_one_date_give_no_answer(self):
        self.assertEqual(ge.event_type_for("2027-05-08", venue_key="Kohl Mansion", events=self.EVENTS), "")

    def test_nothing_on_that_date(self):
        self.assertEqual(ge.event_type_for("2027-05-15", venue_key="Kohl Mansion", events=self.EVENTS), "")
