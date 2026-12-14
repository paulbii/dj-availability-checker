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

    def test_only_aag_weddings_come_from_the_venue(self):
        # Paul 2026-12-13: AAG's non-wedding events are ordinary sales, booked and invoiced with us.
        self.assertFalse(dj_core.is_aag(row(**{"Venue (if known)": "Allied Arts Guild"}), wedding="no"))
        self.assertTrue(dj_core.is_aag(row(**{"Venue (if known)": "Allied Arts Guild"}), wedding="unknown"))


class Wedding(unittest.TestCase):
    def test_typed(self):
        self.assertEqual(dj_core.tracker_is_wedding(row(**{"Event Type": "Wedding"})), ("yes", "typed"))
        self.assertEqual(dj_core.tracker_is_wedding(row(**{"Event Type": "Corporate"}), "wedding"), ("no", "typed"))

    def test_untyped_uses_the_mail(self):
        self.assertEqual(dj_core.tracker_is_wedding(row(), "wedding"), ("yes", "mail"))
        self.assertEqual(dj_core.tracker_is_wedding(row(), "other"), ("no", "mail"))

    def test_gig_db_type_comes_after_typed_and_before_the_mail(self):
        self.assertEqual(dj_core.tracker_is_wedding(row(), "other", gig_type="Wedding"), ("yes", "gigdb"))
        self.assertEqual(dj_core.tracker_is_wedding(row(), "wedding", gig_type="Corporate"), ("no", "gigdb"))
        self.assertEqual(dj_core.tracker_is_wedding(row(**{"Event Type": "Birthday"}), gig_type="Wedding"), ("no", "typed"))

    def test_untyped_and_no_mail_answer_is_unknown(self):
        self.assertEqual(dj_core.tracker_is_wedding(row(), "unknown"), ("unknown", ""))
        self.assertEqual(dj_core.tracker_is_wedding(row()), ("unknown", ""))
        self.assertEqual(dj_core.tracker_is_wedding(row(**{"Event Type": "Unknown"})), ("unknown", ""))


if __name__ == "__main__":
    unittest.main()


class VenueMatching(unittest.TestCase):
    """venue_key against the BIG FUN database's venue list (names and former names),
    so the mail and the tracker give one key per venue however it was spelled."""
    VENUES = [
        ("Purple Orchid", ["Purple Orchid Winery Resort and Spa"]),
        ("Callippe Preserve Golf Course", []),
        ("Brazilian Room", []),
        ("Dynasty (Cupertino)", []),
        ("Dynasty Restaurant San Jose", []),
        ("Saratoga Foothill Club", []),
        ("The Club at Ruby Hill", []),
        ("San Francisco City Hall", []),
        ("Olympic Club", []),
        ("Olympic Club Lakeside Clubhouse", []),
        ("Sequoyah Country Club", []),
    ]

    def key(self, name):
        return dj_core.venue_key(name, venues=self.VENUES)

    def test_regular_venues_still_win(self):
        self.assertEqual(self.key("Casa Real at Ruby Hill"), "Casa Real")
        self.assertEqual(self.key("Kohl"), "Kohl Mansion")

    def test_a_former_name_gives_the_current_name(self):
        self.assertEqual(self.key("Purple Orchid Winery Resort and Spa"), "Purple Orchid")

    def test_filler_words_and_case_do_not_matter(self):
        self.assertEqual(self.key("purple orchid resort & spa"), "Purple Orchid")
        self.assertEqual(self.key("Callippe Preserve"), "Callippe Preserve Golf Course")
        self.assertEqual(self.key("the brazilian room"), "Brazilian Room")

    def test_a_close_misspelling_matches(self):
        self.assertEqual(self.key("Callipe Preserve"), "Callippe Preserve Golf Course")
        self.assertEqual(self.key("Saratoga Foothills Club"), "Saratoga Foothill Club")

    def test_common_shorthand_is_read_in_full(self):
        self.assertEqual(self.key("SF City Hall"), "San Francisco City Hall")
        self.assertEqual(self.key("Sequoyah CC"), "Sequoyah Country Club")

    def test_the_closest_of_two_related_venues_wins(self):
        self.assertEqual(self.key("Olympic Club (Lakeside)"), "Olympic Club Lakeside Clubhouse")
        self.assertEqual(self.key("Olympic Club"), "Olympic Club")

    def test_two_possible_venues_keep_the_name_as_written(self):
        self.assertEqual(self.key("Dynasty"), "Dynasty")

    def test_a_name_inside_a_longer_one_is_not_a_match(self):
        # UC Botanical Garden is not the Brazilian Room in Tilden Park
        self.assertEqual(self.key("UC Botanical Brazilian Room"), "UC Botanical Brazilian Room")

    def test_unknown_names_are_kept_and_a_date_prefix_is_dropped(self):
        self.assertEqual(self.key("Grand Dynasty"), "Grand Dynasty")
        self.assertEqual(self.key("or 05-24-27 Brindaire"), "Brindaire")
        self.assertEqual(self.key(""), "")

    def test_with_no_database_only_the_regulars_match(self):
        self.assertEqual(dj_core.venue_key("Purple Orchid Winery Resort and Spa", venues=[]),
                         "Purple Orchid Winery Resort and Spa")
        self.assertEqual(dj_core.venue_key("Kohl", venues=[]), "Kohl Mansion")

    def test_known_venue_says_whether_the_list_has_it(self):
        self.assertTrue(dj_core.venue_is_known("Callipe Preserve", venues=self.VENUES))
        self.assertTrue(dj_core.venue_is_known("Kohl", venues=[]))
        self.assertFalse(dj_core.venue_is_known("Grand Dynasty", venues=self.VENUES))


class VenueList(unittest.TestCase):
    def test_reads_names_and_former_names_from_the_database(self):
        import sqlite3, tempfile, os
        path = os.path.join(tempfile.mkdtemp(), "v.db")
        con = sqlite3.connect(path)
        con.execute("create table venues (name text, former_names text)")
        con.executemany("insert into venues values (?, ?)",
                        [("Purple Orchid", "Purple Orchid Winery Resort and Spa"), ("Brazilian Room", None), ("", None)])
        con.commit(); con.close()
        self.assertEqual(dj_core.load_venue_list(path),
                         [("Purple Orchid", ["Purple Orchid Winery Resort and Spa"]), ("Brazilian Room", [])])

    def test_a_missing_database_is_an_empty_list(self):
        self.assertEqual(dj_core.load_venue_list("/nonexistent/bigfun.db"), [])
