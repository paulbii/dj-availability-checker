#!/usr/bin/env python3
"""
Tests for inquiry_mail_count: Paul's filed sales mail becomes one row per
couple who asked (event date, asked date, wedding or not, still deciding).

Only the pure pieces are pinned here, on small made-up messages: reading the
quoted history, the event date, the asked date, grouping messages into couples,
wedding vs other, and the rows the sheet gets. No IMAP and no Sheets.
"""

import unittest
from datetime import date

import inquiry_mail_count as imc


def msg(folder, subject, sent, frm="couple@gmail.com", to="info@bigfundj.com",
        body="", mid=None, irt="", refs=()):
    """A message as the fetch step hands it over."""
    return imc.parse_message(folder=folder, uid=str(abs(hash((folder, subject, sent, frm)))),
                             subject=subject, sent=sent, frm=[frm], to=[to],
                             mid=mid or f"<{abs(hash((subject, sent, frm)))}@x>",
                             irt=irt, refs=list(refs), body=body)


class Segments(unittest.TestCase):
    def test_own_text_stops_at_the_quote_and_the_original_is_the_bottom(self):
        body = ("Thanks, we'd like to book.\n\nOn Dec 2, 2026 at 1:42 PM Info <info@bigfundj.com> wrote:\n"
                "> Here are the details for Saturday, 05-01-27.\n>\n"
                "> On Dec 1, 2026, Liz <liz@gmail.com> wrote:\n> We're getting married May 1, 2027 at Kohl.\n")
        own, orig = imc.segments(body)
        self.assertEqual(own.strip(), "Thanks, we'd like to book.")
        self.assertIn("May 1, 2027", orig)
        self.assertNotIn("05-01-27", orig)

    def test_signature_is_cut_from_own_text(self):
        own, orig = imc.segments("We're full that day.\n\nSincerely,\n\nPaul Burchfield\n1-800-924-4386, ext. 707\n")
        self.assertEqual(own.strip(), "We're full that day.")
        self.assertEqual(orig, "")

    def test_outlook_header_block_starts_a_quote(self):
        body = "Sounds good.\n\nFrom: Info <info@bigfundj.com>\nSent: Tuesday, March 3, 2026 9:00 AM\nTo: Sam\nSubject: x\n\nOld text"
        own, orig = imc.segments(body)
        self.assertEqual(own.strip(), "Sounds good.")
        self.assertIn("Old text", orig)


class QuotedDates(unittest.TestCase):
    def test_gmail_apple_and_outlook_forms(self):
        text = ("On Wed, Dec 2, 2026 at 1:42 PM Liz wrote:\n"
                "On Nov 30, 2026 at 9:01:00 AM, Paul wrote:\n"
                "On 28 Nov 2026, at 10:00, Sam wrote:\n"
                "Sent: Friday, November 27, 2026 8:00 AM\n")
        self.assertEqual(sorted(imc.quoted_dates(text)),
                         [date(2026, 11, 27), date(2026, 11, 28), date(2026, 11, 30), date(2026, 12, 2)])

    def test_nothing_quoted(self):
        self.assertEqual(imc.quoted_dates("We'd love to work with you."), [])


class EventDates(unittest.TestCase):
    def test_subject_forms(self):
        self.assertEqual(imc.subject_event_date("Re: (SAT 06-19-27 Saratoga) BIG FUN Disc Jockeys"), date(2027, 6, 19))
        self.assertEqual(imc.subject_event_date("CONFIRMED: ( FRI 09-17-27 Nestldown) BIG FUN"), date(2027, 9, 17))
        self.assertEqual(imc.subject_event_date("booked: (Sat 9-19-2026 Sacred Heart) SHS"), date(2026, 9, 19))
        self.assertEqual(imc.subject_event_date("Re: SUNDAY (SUNDAY 09-13-26 Nestldown) BIG FUN"), date(2026, 9, 13))
        self.assertIsNone(imc.subject_event_date("Re: DJ quote"))

    def test_folder_names(self):
        self.assertEqual(imc.folder_event_date("BIG FUN/2027/05-22-27: Catherine and Joseph (planner)"), date(2027, 5, 22))
        self.assertEqual(imc.folder_event_date("BIG FUN/xCompleted/2026/06-05-26 [TS]: Kim and Michael"), date(2026, 6, 5))
        self.assertIsNone(imc.folder_event_date("BIG FUN/Sales/Full"))

    def test_reply_text(self):
        self.assertEqual(imc.reply_event_date("I'm sorry to say we're fully booked for Saturday, 05-01-27."), date(2027, 5, 1))
        self.assertIsNone(imc.reply_event_date("We're available that day."))

    def test_free_text_dates_never_before_the_asked_date(self):
        got = imc.free_text_dates("Getting married June 12 at Kohl, our engagement was 3/4/26", after=date(2026, 7, 1))
        self.assertEqual(got[0], date(2027, 6, 12))
        self.assertNotIn(date(2026, 3, 4), got)

    def test_free_text_year_given(self):
        self.assertEqual(imc.free_text_dates("Wedding on September 20th, 2027", after=date(2026, 5, 1))[0], date(2027, 9, 20))
        self.assertEqual(imc.free_text_dates("our date is 10/3/27", after=date(2026, 5, 1))[0], date(2027, 10, 3))


class Grouping(unittest.TestCase):
    def test_two_couples_sharing_a_planner_stay_apart(self):
        planner = "caitlin@caitlinmcdonaldevents.com"
        msgs = [
            msg("BIG FUN/Sales/Booked", "CONFIRMED: (SAT 05-01-27 Montalvo) BIG FUN", "2026-10-01", frm="a@gmail.com", to=planner),
            msg("BIG FUN/Sales/Booked", "CONFIRMED: (SAT 06-05-27 Kohl) BIG FUN", "2026-10-02", frm="b@gmail.com", to=planner),
            msg("BIG FUN/Sales/Full", "Re: (SAT 07-10-27 Fogarty) BIG FUN", "2026-10-03", frm="c@gmail.com", to=planner),
        ]
        rows = imc.build_rows(msgs)
        self.assertEqual(sorted(r["event_date"] for r in rows), ["2027-05-01", "2027-06-05", "2027-07-10"])

    def test_event_folder_is_one_couple(self):
        f = "BIG FUN/2027/05-22-27: Catherine and Joseph (planner)"
        msgs = [msg(f, "Chat between Paul and Catherine", "2026-11-30", frm="catherine@gmail.com"),
                msg(f, "VENUE NOTES: Conservatory", "2026-12-01", frm="info@bigfundj.com", to="henry@bigfundj.com"),
                msg(f, "Invitation: call", "2026-12-08", frm="joe@gmail.com")]
        rows = imc.build_rows(msgs)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["event_date"], "2027-05-22")

    def test_one_couple_across_potential_and_booked(self):
        msgs = [msg("BIG FUN/Sales/Potential", "Re: (SAT 08-07-27 Mavericks House) BIG FUN", "2026-11-01", frm="info@bigfundj.com", to="jack@gmail.com", mid="<a@x>"),
                msg("BIG FUN/Sales/Booked", "CONFIRMED: (SAT 08-07-27 Mavericks House) BIG FUN", "2026-11-12", frm="info@bigfundj.com", to="jack@gmail.com", mid="<b@x>", irt="<a@x>", refs=["<a@x>"])]
        rows = imc.build_rows(msgs)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "decided")

    def test_only_in_potential_is_open(self):
        rows = imc.build_rows([msg("BIG FUN/Sales/Potential", "Re: (THU 04-29-27 Nestldown) BIG FUN", "2026-12-07", body="Our wedding")])
        self.assertEqual(rows[0]["status"], "open")

    def test_a_couple_who_rebooked_on_a_new_date_is_two_rows(self):
        msgs = [msg("BIG FUN/Sales/Canceled", "CANCELED: (SAT 05-01-27 Kohl) BIG FUN", "2026-09-01", frm="info@bigfundj.com", to="sam@gmail.com"),
                msg("BIG FUN/Sales/Booked", "CONFIRMED: (SAT 09-04-27 Kohl) BIG FUN", "2026-10-01", frm="info@bigfundj.com", to="sam@gmail.com")]
        self.assertEqual(len(imc.build_rows(msgs)), 2)


class AskedDate(unittest.TestCase):
    def test_quoted_history_gives_the_first_contact(self):
        body = "Booked!\n\nOn Nov 2, 2026 at 9:00 AM Jack <jack@gmail.com> wrote:\n> We'd love a quote for 08-07-27."
        rows = imc.build_rows([msg("BIG FUN/Sales/Booked", "CONFIRMED: (SAT 08-07-27 Mavericks House) BIG FUN", "2026-11-12", body=body)])
        self.assertEqual(rows[0]["asked_date"], "2026-11-02")

    def test_quoted_dates_after_the_event_or_years_before_are_ignored(self):
        body = "Hi\n\nOn Jan 5, 2019 at 9:00 AM Old <old@gmail.com> wrote:\n> old thread"
        rows = imc.build_rows([msg("BIG FUN/Sales/Booked", "CONFIRMED: (SAT 08-07-27 Kohl) BIG FUN", "2026-11-12", body=body)])
        self.assertEqual(rows[0]["asked_date"], "2026-11-12")


class Kind(unittest.TestCase):
    def test_wedding_other_unknown(self):
        self.assertEqual(imc.classify_kind("Our wedding ceremony and reception at Kohl"), "wedding")
        self.assertEqual(imc.classify_kind("Company holiday party for 80 employees"), "other")
        self.assertEqual(imc.classify_kind("Is 05-01-27 open?"), "unknown")

    def test_couple_named_event_folder_counts_as_wedding(self):
        msgs = [msg("BIG FUN/2027/07-17-27: Amy and Brett", "CONFIRMED: (SAT 07-17-27 Mountain Terrace) BIG FUN", "2026-10-18",
                    body="See you at the party!")]
        self.assertEqual(imc.build_rows(msgs)[0]["kind"], "wedding")

    def test_aag_handoffs_are_left_out(self):
        msgs = [msg("BIG FUN/Sales/Booked", "CONFIRMED: (SAT 03-27-27 Allied Arts Guild) BIG FUN", "2026-12-08", body="your wedding")]
        self.assertEqual(imc.build_rows(msgs), [])

    def test_aag_events_that_are_not_weddings_are_ordinary_sales(self):
        msgs = [msg("BIG FUN/Sales/Booked", "CONFIRMED: (FRI 03-26-27 Allied Arts Guild) BIG FUN", "2026-12-08",
                    body="Our company holiday party for the team")]
        self.assertEqual([r["kind"] for r in imc.build_rows(msgs)], ["other"])

    def test_gig_db_event_type_beats_the_mail_guess(self):
        msgs = [msg("BIG FUN/Sales/Booked", "CONFIRMED: (SAT 06-12-27 Kohl) BIG FUN", "2026-12-08",
                    frm="Liz@Gmail.com", body="Our company party")]
        gig = [{"event_date": "2027-06-12", "venue_name": "Kohl Mansion", "event_type": "Wedding",
                "email1": "liz@gmail.com", "email2": ""}]
        row = imc.build_rows(msgs, gig)[0]
        self.assertEqual((row["kind"], row["kind_source"]), ("wedding", "gigdb"))
        self.assertEqual(imc.build_rows(msgs)[0]["kind_source"], "mail")

    def test_gig_db_aag_wedding_is_still_left_out(self):
        msgs = [msg("BIG FUN/Sales/Booked", "CONFIRMED: (SAT 03-27-27 Allied Arts Guild) BIG FUN", "2026-12-08",
                    frm="a@b.com", body="our party")]
        gig = [{"event_date": "2027-03-27", "venue_name": "Allied Arts Guild", "event_type": "Wedding",
                "email1": "a@b.com", "email2": ""}]
        self.assertEqual(imc.build_rows(msgs, gig), [])


class Rows(unittest.TestCase):
    def test_row_shape_has_no_names_or_addresses(self):
        rows = imc.build_rows([msg("BIG FUN/Sales/Full", "Re: (SAT 06-19-27 Saratoga) BIG FUN", "2026-12-11",
                                   frm="katherine@yahoo.com", body="Our wedding")])
        self.assertEqual([k for k in rows[0] if not k.startswith("_")], imc.COLUMNS)  # _ keys stay on the Mac
        self.assertEqual(rows[0]["venue"], "Saratoga")
        self.assertNotIn("katherine", " ".join(str(rows[0][c]) for c in imc.COLUMNS))

    def test_undated_couple_is_not_a_row(self):
        self.assertEqual(imc.build_rows([msg("BIG FUN/Sales/Nope", "Re: Dj Services", "2026-02-04", body="Hello")]), [])

    def test_messages_are_not_changed_and_stay_json(self):
        import json
        m = [msg("BIG FUN/Sales/Full", "Re: (SAT 06-19-27 Saratoga) BIG FUN", "2026-12-11", body="wedding")]
        imc.build_rows(m)
        json.dumps(m)

    def test_venue_from_the_couples_email_when_the_subject_has_none(self):
        body = ("We're full that day.\n\nOn Dec 1, 2026, Emily <em@gmail.com> wrote:\n"
                "> We're getting married at Thomas Fogarty Winery on April 17, 2027.\n")
        rows = imc.build_rows([msg("BIG FUN/Sales/Full", "Re: Inquiry into April 17 Wedding", "2026-12-02", body=body)])
        self.assertEqual(rows[0]["venue"], "Thomas Fogarty Winery")
        self.assertEqual(rows[0]["date_source"], "text")

    def test_subject_venue_wins_over_the_email(self):
        body = "Hi\n\nOn Dec 1, 2026, Jo <jo@gmail.com> wrote:\n> Our wedding, maybe at Nestldown.\n"
        rows = imc.build_rows([msg("BIG FUN/Sales/Full", "Re: (SAT 06-19-27 Saratoga) BIG FUN", "2026-12-02", body=body)])
        self.assertEqual(rows[0]["venue"], "Saratoga")

    def test_no_venue_when_the_email_names_two_or_only_a_link(self):
        two = "Hi\n\nOn Dec 1, 2026, Jo <jo@gmail.com> wrote:\n> Wedding 06-19-27 at Nestldown or Kohl Mansion.\n"
        link = ("Hi\n\nOn Dec 1, 2026, Paul <info@bigfundj.com> wrote:\n> Wedding lights: "
                "https://bigfundj.com/gallery/videos/hakone-dancing.mov\n")
        for body in (two, link):
            rows = imc.build_rows([msg("BIG FUN/Sales/Full", "Re: (SAT 06-19-27) BIG FUN", "2026-12-02", body=body)])
            self.assertEqual(rows[0]["venue"], "")

    def test_key_is_stable(self):
        m = [msg("BIG FUN/Sales/Full", "Re: (SAT 06-19-27 Saratoga) BIG FUN", "2026-12-11", body="wedding")]
        self.assertEqual(imc.build_rows(m)[0]["key"], imc.build_rows(m)[0]["key"])


class SaturdaySpots(unittest.TestCase):
    """The dashboard's "Peak Saturdays full" card: the checker's count from the DJ
    columns (D-L), never the Matrix's NO SPOTS / 1 SPOT columns (Paul, 2026-12-13)."""

    def day(self, d, spots, booked=1, aag=False, can_book=(), tba=0, backups=1, can_backup=("Felipe",)):
        return {"date_obj": __import__("datetime").datetime.combine(d, __import__("datetime").time()),
                "availability": {"available_spots": spots, "booked_count": booked, "aag_reserved": aag,
                                 "available_booking": list(can_book), "tba_bookings": tba,
                                 "backup_count": backups, "available_backup": list(can_backup)}}

    def test_spots_if_the_aag_hold_were_released(self):
        rows = imc.saturday_spots([
            self.day(date(2027, 7, 3), 0, aag=True, can_book=["Henry"]),          # full only because of the hold
            self.day(date(2027, 7, 24), 1, aag=True, can_book=["Henry", "Paul"]),
            self.day(date(2027, 4, 17), 0, can_book=[]),                          # no hold: same as spots
            self.day(date(2027, 7, 17), 0, aag=True, can_book=["Paul"], tba=1),   # a TBA booking takes it
            self.day(date(2027, 9, 18), 0, aag=True, can_book=["Paul"], backups=0, can_backup=[]),  # no backup
        ])
        self.assertEqual({r["event_date"]: r["spots_without_hold"] for r in rows},
                         {"2027-07-03": 1, "2027-07-24": 2, "2027-04-17": 0, "2027-07-17": 0, "2027-09-18": 0})

    def test_one_row_per_saturday_with_the_checkers_spots(self):
        data = [self.day(date(2027, 4, 17), 0, 2), self.day(date(2027, 4, 18), 0),   # a Sunday: left out
                self.day(date(2027, 3, 20), 1), self.day(date(2027, 7, 3), 0, 1, True)]
        rows = imc.saturday_spots(data)
        self.assertEqual([(r["event_date"], r["peak"], r["spots"], r["booked"], r["aag_reserved"]) for r in rows],
                         [("2027-03-20", "no", 1, 1, "no"), ("2027-04-17", "yes", 0, 2, "no"),
                          ("2027-07-03", "yes", 0, 1, "yes")])
        self.assertEqual(list(rows[0]), imc.SATURDAY_COLUMNS)


if __name__ == "__main__":
    unittest.main()


class VenueKey(unittest.TestCase):
    def test_each_row_carries_the_shared_venue_key(self):
        self.assertIn("venue_key", imc.COLUMNS)
        rows = imc.build_rows([msg("BIG FUN/Sales/Booked", "CONFIRMED: (SAT 08-07-27 Kohl) BIG FUN", "2026-11-12", body="Our wedding")])
        self.assertEqual((rows[0]["venue"], rows[0]["venue_key"]), ("Kohl", "Kohl Mansion"))

    def test_unmatched_venues_lists_names_the_database_lacks_once(self):
        venues = [("Purple Orchid", ["Purple Orchid Winery Resort and Spa"])]
        names = ["Purple Orchid", "Grand Dynasty", "", "grand dynasty", "Kohl", "Brindaire"]
        self.assertEqual(imc.unmatched_venues(names, venues=venues), ["Brindaire", "Grand Dynasty"])


class KindFromMailBeforeTheEvent(unittest.TestCase):
    def test_invoice_mail_after_the_event_does_not_make_a_wedding_other(self):
        subject = "CONFIRMED: (SAT 03-07-26 SF City Hall) BIG FUN"
        msgs = [msg("BIG FUN/Sales/Booked", subject, "2025-11-01", body="Our wedding ceremony and reception")]
        msgs += [msg("BIG FUN/Sales/Booked", "Re: " + subject, f"2026-03-{d:02d}",
                     body="Your invoice is attached. Invoice due in 30 days. Thank you from our team and company.")
                 for d in range(10, 20)]
        self.assertEqual(imc.build_rows(msgs)[0]["kind"], "wedding")
