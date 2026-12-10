#!/usr/bin/env python3
"""
Cancel Booking pre-fills the booking log form's "DJ (cancellations only)"
field with DJ1, so a Canceled row in the Inquiry Tracker records whose booking
it was. Book Event does not fill this field: many events are booked with no DJ
assigned and the tracker is never backfilled (Paul, 2026-12-09, after the
1/23/27 Oceano cancellation left Henry as the only DJ on the date).
"""

import unittest
from datetime import date
from urllib.parse import urlparse, parse_qs
from unittest.mock import patch

import cancel_booking
import gig_booking_manager


def _booking(dj="Paul"):
    return {"date": date(2027, 1, 23), "venue_name": "Oceano Hotel",
            "event_type": "Wedding", "dj_short_name": dj}


def _params(booking):
    with patch.object(cancel_booking.webbrowser, "open"):
        url = cancel_booking.open_cancel_form(booking)
    return parse_qs(urlparse(url).query)


class TestCancelFormDJ(unittest.TestCase):
    def test_dj_field_carries_dj1(self):
        q = _params(_booking("Paul"))
        self.assertEqual(q[cancel_booking.FORM_FIELDS["dj"]], ["Paul"])
        self.assertEqual(q[cancel_booking.FORM_FIELDS["status"]], ["Canceled"])

    def test_unassigned_booking_says_so(self):
        q = _params(_booking("Unassigned"))
        self.assertEqual(q[cancel_booking.FORM_FIELDS["dj"]], ["Unassigned"])

    def test_book_event_prefill_leaves_dj_blank(self):
        src = open(gig_booking_manager.__file__).read()
        # The only writer of the DJ field is Cancel Booking.
        self.assertNotIn("FORM_FIELDS['dj']", src)
        self.assertNotIn('FORM_FIELDS["dj"]', src)


if __name__ == "__main__":
    unittest.main()
