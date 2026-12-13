#!/usr/bin/env python3
"""
The rules for reading an Inquiry Tracker row, shared by every tool (dj_core).
Decided 2026-12-12 (EA decisions log): blank Decision Date = the day it was
logged; any Allied Arts Guild row is AAG; Event Type if typed, else the mail
count's answer, else unknown; one venue list with tiers.
"""

import unittest
from datetime import date

import dj_core


def row(**kw):
    base = {"Timestamp": "11/3/2026 9:41:13", "Event Date": "6/17/2027", "Venue (if known)": "",
            "Resolution": "Booked", "Decision Date": "", "Initial Contact": "", "Event Type": ""}
    base.update(kw)
    return base


class DecisionDate(unittest.TestCase):
    def test_typed_wins(self):
        self.assertEqual(dj_core.tracker_decision_date(row(**{"Decision Date": "10/30/2026"})),
                         (date(2026, 10, 30), "typed"))

    def test_blank_is_the_day_it_was_logged(self):
        self.assertEqual(dj_core.tracker_decision_date(row()), (date(2026, 11, 3), "logged"))

    def test_neither(self):
        self.assertEqual(dj_core.tracker_decision_date(row(Timestamp="")), (None, ""))

    def test_text_in_the_decision_column_falls_back(self):
        self.assertEqual(dj_core.tracker_decision_date(row(**{"Decision Date": "CordeValle Winery"})),
                         (date(2026, 11, 3), "logged"))


class Venues(unittest.TestCase):
    def test_spellings_match_one_venue_with_its_tier(self):
        for text, name, tier in [("Kohl", "Kohl Mansion", 1), ("Thomas Fogarty Winery", "Thomas Fogarty Winery", 1),
                                 ("Clos LaChance", "CordeValle Winery", 1), ("Montalvo", "Villa Montalvo", 1),
                                 ("Cafe Wisteria", "Allied Arts Guild", 1), ("Casa Real", "Casa Real", 2)]:
            self.assertEqual(dj_core.match_venue(text), (name, tier), text)

    def test_two_venues_or_none_is_no_match(self):
        self.assertEqual(dj_core.match_venue("Nestldown or Kohl"), ("", None))
        self.assertEqual(dj_core.match_venue("Saratoga Foothill Club"), ("", None))

    def test_links_do_not_count(self):
        self.assertEqual(dj_core.match_venue("see https://bigfundj.com/gallery/videos/hakone-dancing.mov"), ("", None))

    def test_venue_key_keeps_unknown_names(self):
        self.assertEqual(dj_core.venue_key(" Kohl "), "Kohl Mansion")
        self.assertEqual(dj_core.venue_key(" Saratoga Foothill Club "), "Saratoga Foothill Club")
        self.assertEqual(dj_core.venue_key(""), "")


class Aag(unittest.TestCase):
    def test_any_aag_row(self):
        self.assertTrue(dj_core.is_aag(row(**{"Venue (if known)": "Allied Arts Guild", "Initial Contact": "Client direct"})))
        self.assertTrue(dj_core.is_aag(row(**{"Initial Contact": "Venue - handoff"})))
        self.assertFalse(dj_core.is_aag(row(**{"Venue (if known)": "Little Hills", "Initial Contact": "Venue"})))


class Wedding(unittest.TestCase):
    def test_typed(self):
        self.assertEqual(dj_core.tracker_is_wedding(row(**{"Event Type": "Wedding"})), ("yes", "typed"))
        self.assertEqual(dj_core.tracker_is_wedding(row(**{"Event Type": "Corporate"}), "wedding"), ("no", "typed"))

    def test_untyped_uses_the_mail(self):
        self.assertEqual(dj_core.tracker_is_wedding(row(), "wedding"), ("yes", "mail"))
        self.assertEqual(dj_core.tracker_is_wedding(row(), "other"), ("no", "mail"))

    def test_untyped_and_no_mail_answer_is_unknown(self):
        self.assertEqual(dj_core.tracker_is_wedding(row(), "unknown"), ("unknown", ""))
        self.assertEqual(dj_core.tracker_is_wedding(row()), ("unknown", ""))
        self.assertEqual(dj_core.tracker_is_wedding(row(**{"Event Type": "Unknown"})), ("unknown", ""))


if __name__ == "__main__":
    unittest.main()
