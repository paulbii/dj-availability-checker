#!/usr/bin/env python3
"""
tracker_clean: the Inquiry Tracker becomes one cleaned row per tracker row
(decision date filled, wedding, AAG, venue key and tier, matching mail couple),
written to "Tracker (clean)" in Booking Snapshots. Pure pieces only.
"""

import unittest

import tracker_clean as tc

HEADER = ["Timestamp", "Event Date", "Venue (if known)", "Resolution", "Level of interaction",
          "Inquiry Date", "Decision Date", "Capacity Status (if Full)", "Initial Contact",
          "Didn't Book Reasons (if known)", "Event Type"]


def trow(ts="11/3/2026 9:41:13", ev="6/17/2027", venue="", res="Booked", level="", inq="",
         dec="", cap="", initial="", reasons="", etype=""):
    return [ts, ev, venue, res, level, inq, dec, cap, initial, reasons, etype]


def mrow(ev="2027-06-17", kind="wedding", venue="", key="k1"):
    return {"event_date": ev, "asked_date": "2026-10-01", "kind": kind, "status": "decided",
            "venue": venue, "date_source": "subject/folder", "key": key}


class Clean(unittest.TestCase):
    def build(self, rows, mail=()):
        return tc.build_clean_rows([HEADER] + rows, list(mail))

    def test_one_row_per_tracker_row_with_the_shared_rules(self):
        out = self.build([trow(venue="Kohl", inq="10/1/2026")], [mrow(venue="Kohl Mansion")])
        r = out[0]
        self.assertEqual(list(r), tc.CLEAN_COLUMNS)
        self.assertEqual((r["row"], r["event_date"], r["event_year"]), (2, "2027-06-17", 2027))
        self.assertEqual((r["decision_date"], r["decision_source"]), ("2026-11-03", "logged"))
        self.assertEqual(r["inquiry_date"], "2026-10-01")
        self.assertEqual((r["venue_key"], r["venue_tier"]), ("Kohl Mansion", 1))
        self.assertEqual((r["wedding"], r["wedding_source"], r["mail_key"]), ("yes", "mail", "k1"))
        self.assertEqual(r["aag"], "no")

    def test_mail_match_needs_the_same_venue_when_two_couples_share_a_date(self):
        mail = [mrow(venue="Nestldown", key="a", kind="other"), mrow(venue="Kohl", key="b")]
        self.assertEqual(self.build([trow(venue="Nestldown")], mail)[0]["mail_key"], "a")
        self.assertEqual(self.build([trow(venue="")], mail)[0]["mail_key"], "")

    def test_blank_venue_matches_the_only_couple_that_date(self):
        self.assertEqual(self.build([trow(venue="")], [mrow(key="x")])[0]["mail_key"], "x")

    def test_typed_event_type_and_aag(self):
        r = self.build([trow(venue="Allied Arts Guild", etype="Corporate")], [mrow()])[0]
        self.assertEqual((r["wedding"], r["wedding_source"], r["aag"]), ("no", "typed", "yes"))

    def test_unparseable_dates_stay_blank_and_reasons_are_left_out(self):
        r = self.build([trow(ev="sometime", reasons="Price")])[0]
        self.assertEqual((r["event_date"], r["event_year"]), ("", ""))
        self.assertNotIn("Price", [str(v) for v in r.values()])

    def test_two_couples_on_one_date_stay_two_rows(self):
        out = self.build([trow(ts="1/3/2023 10:00:00", ev="8/19/2023", venue="Fogarty", res="Full"),
                          trow(ts="1/22/2023 10:00:00", ev="8/19/2023", venue="Fogarty", res="Full")])
        self.assertEqual(len(out), 2)

    def test_a_booking_with_a_later_cancel_is_marked(self):
        out = self.build([trow(ts="2/20/2026 9:00:00", venue="Nestldown", res="Booked"),
                          trow(ts="11/3/2026 9:00:00", venue="Nestldown", res="Canceled"),
                          trow(ts="2/21/2026 9:00:00", venue="Kohl", res="Booked")])
        self.assertEqual([r["canceled_later"] for r in out], ["yes", "", ""])

    def test_rebooked_after_a_cancel_keeps_the_newest_booking(self):
        out = self.build([trow(ts="2/20/2026 9:00:00", venue="Nestldown", res="Booked"),
                          trow(ts="11/3/2026 9:00:00", venue="Nestldown", res="Canceled"),
                          trow(ts="12/1/2026 9:00:00", venue="Nestldown", res="Booked")])
        self.assertEqual([r["canceled_later"] for r in out], ["yes", "", ""])

    def test_blank_lines_are_skipped(self):
        self.assertEqual(self.build([[""] * len(HEADER)]), [])

    def test_columns_are_found_by_name_not_position(self):
        header = list(reversed(HEADER))
        out = tc.build_clean_rows([header, list(reversed(trow(venue="Kohl")))], [])
        self.assertEqual(out[0]["venue_key"], "Kohl Mansion")


if __name__ == "__main__":
    unittest.main()
