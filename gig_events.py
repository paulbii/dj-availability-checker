#!/usr/bin/env python3
"""
Every event in the FileMaker Gig DB, kept in the BIG FUN database's gig_events table.

Read-only against the Gig DB: the availability endpoint (availabilityMDjson.php,
about a week of events a call, no browser). Run each morning from
inquiry_mail_count.py before the tracker is cleaned, so a booked couple's event
type comes from the event record, not a guess from the mail (decided 2026-12-13,
EA decisions log). An event the Gig DB stops listing keeps its row, with
gone_since set (cancelled, or moved to another date).

    python gig_events.py            pull 2023 to next year, store, print counts
"""

import sqlite3
import sys
from datetime import date, timedelta

import requests

import dj_core

FIRST_YEAR = 2023


def fetch_events(start, end, get=requests.get):
    """Every Gig DB event from `start` to `end` (dates), one endpoint call per week.
    Raises RuntimeError if any call fails, so a partial pull never marks events gone."""
    seen, out = set(), []
    center = start + timedelta(days=3)
    while center - timedelta(days=3) <= end:
        url = f"{dj_core.GIG_DATABASE_MD_URL}?date={center.month}/{center.day}/{center.year}"
        try:
            resp = get(url, timeout=20)
            data = resp.json() if resp.status_code == 200 else None
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"Gig DB call failed for {center}: {type(e).__name__}") from e
        if data is None:
            raise RuntimeError(f"Gig DB call failed for {center}: HTTP {resp.status_code}")
        for e in data or []:
            k = (e.get("event_date", ""), (e.get("client_name") or "").strip(), (e.get("venue_name") or "").strip())
            if k[0] and k not in seen:
                seen.add(k)
                out.append(e)
        center += timedelta(days=7)
    return out


def store(con, events, today, start, end):
    """Insert new events, refresh ones seen again, and mark gone the ones in
    [start, end] the pull no longer lists. One transaction."""
    t = today.isoformat()
    with con:
        listed = set()
        for e in events:
            key = (e["event_date"], (e.get("client_name") or "").strip(), (e.get("venue_name") or "").strip())
            listed.add(key)
            vals = ((e.get("event_type") or "").strip(), e.get("assigned_dj") or None,
                    e.get("assigned_roadie_or_dj2") or None, (e.get("email1") or "").strip() or None,
                    (e.get("email2") or "").strip() or None)
            cur = con.execute("UPDATE gig_events SET event_type=?, dj1=?, dj2=?, email1=?, email2=?, last_seen=?, "
                              "gone_since=NULL WHERE event_date=? AND client=? AND venue_name=?", vals + (t,) + key)
            if cur.rowcount == 0:
                con.execute("INSERT INTO gig_events (event_date, client, venue_name, event_type, dj1, dj2, email1, "
                            "email2, first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?,?,?)", key + vals + (t, t))
        for key in con.execute("SELECT event_date, client, venue_name FROM gig_events WHERE gone_since IS NULL "
                               "AND event_date BETWEEN ? AND ?", (start.isoformat(), end.isoformat())).fetchall():
            if tuple(key) not in listed:
                con.execute("UPDATE gig_events SET gone_since=? WHERE event_date=? AND client=? AND venue_name=?",
                            (t,) + tuple(key))


def load(db_path=None, include_gone=True):
    """Gig DB events: [{event_date, venue_name, event_type, email1, email2, ...}]. With
    include_gone (the default) also the ones it no longer lists: a cancelled booking
    still tells us what kind of event it was."""
    db_path = db_path or dj_core.BIGFUN_DB
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        where = "" if include_gone else " WHERE gone_since IS NULL"
        return [dict(r) for r in con.execute("SELECT * FROM gig_events" + where)]
    finally:
        con.close()


def event_type_for(event_date, venue_key="", emails=(), events=()):
    """The Gig DB event type for a couple: the event on that date with one of their
    email addresses; else the one event on that date at that venue. "" if none or unclear."""
    # A Setup record is the day-before load-in for another event, never a couple's own.
    same_day = [e for e in events if e["event_date"] == event_date and e.get("event_type") != "Setup"]
    emails = {a.lower() for a in emails if a}
    if emails:
        hits = {e["event_type"] for e in same_day
                if {str(e.get("email1") or "").lower(), str(e.get("email2") or "").lower()} & emails}
        if len(hits) == 1:
            return hits.pop()
    if venue_key:
        here = [e for e in same_day if dj_core.venue_key(e["venue_name"]) == venue_key]
        if len(here) == 1:
            return here[0]["event_type"]
    return ""


def refresh(today=None, db_path=None):
    """Pull FIRST_YEAR through next year and store it. Returns (events pulled, listed now, gone)."""
    today = today or date.today()
    start, end = date(FIRST_YEAR, 1, 1), date(today.year + 2, 12, 31)
    events = fetch_events(start, end)
    con = sqlite3.connect(db_path or dj_core.BIGFUN_DB)
    try:
        store(con, events, today, start, end)
        listed, gone = con.execute("SELECT sum(gone_since IS NULL), sum(gone_since IS NOT NULL) FROM gig_events").fetchone()
    finally:
        con.close()
    return len(events), listed or 0, gone or 0


if __name__ == "__main__":
    pulled, listed, gone = refresh()
    print(f"{pulled} events pulled; {listed} listed, {gone} no longer in the Gig DB")
    sys.exit(0)
