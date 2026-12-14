#!/usr/bin/env python3
"""
One cleaned copy of the Inquiry Tracker, for every tool.

Each tracker row becomes one row in the "Tracker (clean)" tab of Booking
Snapshots, with the shared reading rules from dj_core already applied: the
decision date filled in, wedding or not, Allied Arts Guild or not, one name
and tier per venue, and the matching couple in the "Inquiries (mail)" tab.
Paul enters the tracker as before; nothing new to fill in.

Rewritten each morning by inquiry_mail_count.py (launchd
com.bigfundj.inquiry-mail-count, 5:30), right after the mail tab.
Rules and field history: ~/EA/references/inquiry-tracker-field-guide.md
"""

from datetime import datetime

import dj_core

CLEAN_TAB = "Tracker (clean)"
CLEAN_COLUMNS = ["row", "logged", "event_date", "event_year", "resolution", "level", "inquiry_date",
                 "decision_date", "decision_source", "capacity_status", "initial_contact", "event_type",
                 "wedding", "wedding_source", "aag", "venue", "venue_key", "venue_tier", "mail_key",
                 "canceled_later", "replaced_on"]


def _iso(value):
    value = str(value or "").strip().split(" ")[0]
    for fmt in ("%m/%d/%Y", "%m/%d/%y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def _mail_match(event_date, key, by_date):
    """The mail couple for this tracker row: same event date and venue; or, with no
    venue on the row, the only couple who asked about that date."""
    candidates = by_date.get(event_date, [])
    if key:
        same = [m for m in candidates if dj_core.venue_key(m["venue"]) == key]
        return same[0] if len(same) == 1 else None
    return candidates[0] if len(candidates) == 1 else None


def build_clean_rows(values, mail_rows, gig_events=()):
    """values: the tracker sheet as get_all_values() gives it (header first).
    mail_rows: the mail count's rows (dicts with event_date, kind, venue, key; _emails if known).
    gig_events: Gig DB events (gig_events.load), for a booked couple's event type."""
    import gig_events as ge
    header = [h.strip() for h in values[0]]
    by_date = {}
    for m in mail_rows:
        by_date.setdefault(m["event_date"], []).append(m)
    out, logged_at = [], {}
    for n, cells in enumerate(values[1:], start=2):
        row = dict(zip(header, cells))
        if not any(str(v).strip() for v in row.values()):
            continue
        get = lambda k: str(row.get(k, "") or "").strip()
        logged_at[n] = dj_core._parse_tracker_timestamp(get("Timestamp"))
        event = _iso(get("Event Date"))
        venue = get("Venue (if known)")
        key = dj_core.venue_key(venue)
        mail = _mail_match(event, key, by_date) if event else None
        decided, source = dj_core.tracker_decision_date(row)
        gig_type = ""
        if event and get("Resolution") in ("Booked", "Canceled"):
            gig_type = ge.event_type_for(event, emails=(mail or {}).get("_emails", ()),
                                         venue_key=key, events=gig_events)
        wedding, wsource = dj_core.tracker_is_wedding(row, mail["kind"] if mail else None, gig_type)
        out.append({
            "row": n,
            "logged": _iso(get("Timestamp")),
            "event_date": event,
            "event_year": int(event[:4]) if event else "",
            "resolution": get("Resolution"),
            "level": get("Level of interaction"),
            "inquiry_date": _iso(get("Inquiry Date")),
            "decision_date": decided.isoformat() if decided else "",
            "decision_source": source,
            "capacity_status": get("Capacity Status (if Full)"),
            "initial_contact": get("Initial Contact"),
            "event_type": get("Event Type"),
            "wedding": wedding,
            "wedding_source": wsource,
            "aag": "yes" if dj_core.is_aag(row, wedding) else "no",
            "venue": venue,
            "venue_key": key,
            "venue_tier": dj_core.match_venue(venue)[1] or "",
            "mail_key": mail["key"] if mail else "",
            "canceled_later": "",
            "replaced_on": "",
        })
    _mark_cancellations(out, logged_at)
    _mark_relogged(out, logged_at)
    return out


def _mark_cancellations(out, logged):
    """A Booked row with a later Canceled row on the same date and venue is marked
    canceled_later (oldest bookings first). Every other row is its own inquiry:
    two couples who asked about one date are two rows."""
    groups = {}
    for r in out:
        groups.setdefault((r["event_date"], r["venue_key"].lower()), []).append(r)
    for rows in groups.values():
        booked = sorted((r for r in rows if r["resolution"] == "Booked"), key=lambda r: logged[r["row"]] or datetime.min)
        if not booked:
            continue
        first = logged[booked[0]["row"]]
        cancels = sum(1 for r in rows if r["resolution"] == "Canceled"
                      and logged[r["row"]] and first and logged[r["row"]] > first)
        for r in booked[:cancels]:
            r["canceled_later"] = "yes"


def _mark_relogged(out, logged):
    """One couple logged twice (a correction or an update: Cold, then Didn't Book;
    or Full, then a later answer after Paul reached back when a date opened up).
    Two outcome rows on the same date and venue are one couple when they share an
    Inquiry Date or both match the only couple who emailed about that date and
    venue. A later booking replaces an older row only on a shared Inquiry Date,
    since another couple can book a date a lost couple asked about. The newest
    row is the couple's outcome; each older row gets replaced_on, the date the
    next one was logged, so an as-of count still sees the older row before then.
    Bookings are never replaced; cancellations and rows with no venue are left
    alone: two of those on one date can be two couples."""
    groups = {}
    for r in out:
        if r["event_date"] and r["venue_key"] and r["resolution"] != "Canceled":
            groups.setdefault((r["event_date"], r["venue_key"].lower()), []).append(r)
    for rows in groups.values():
        rows.sort(key=lambda r: logged[r["row"]] or datetime.min)
        for i, older in enumerate(rows):
            if older["resolution"] == "Booked":
                continue
            for newer in rows[i + 1:]:
                same_inquiry = older["inquiry_date"] and older["inquiry_date"] == newer["inquiry_date"]
                same_couple = (older["mail_key"] and older["mail_key"] == newer["mail_key"]
                               and newer["resolution"] != "Booked")
                if same_inquiry or same_couple:
                    older["replaced_on"] = newer["logged"]
                    break


def read_tracker(gc):
    sheet = dj_core.open_spreadsheet_with_retry(gc, dj_core.INQUIRIES_SPREADSHEET_ID)
    return sheet.worksheet(dj_core.INQUIRIES_SHEET_NAME).get_all_values()
