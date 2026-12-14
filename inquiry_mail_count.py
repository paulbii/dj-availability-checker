#!/usr/bin/env python3
"""Count the couples who asked, from Paul's filed sales mail.

The Inquiry Tracker gets a row when a couple decides, so it can't say who has
asked by today. The mail can: Paul files every sales thread on Fastmail (his
outbox rule puts each reply in Sales/Potential the day he sends it; outcomes
go to Booked, Full, Nope, Cold, Canceled and the per-event folders), and he
keeps the whole thread in one message, so the quoted "On <date> ... wrote:"
lines carry each couple back to the day they first asked.

This job reads those folders (read-only: BODY.PEEK, readonly SELECT; it never
moves, flags or marks mail) and writes one row per couple to the
"Inquiries (mail)" tab of the Booking Snapshots sheet, which the operations
dashboard reads. Rows carry no names or email addresses.

    python inquiry_mail_count.py            update the tab
    python inquiry_mail_count.py --dry-run  read the mail, print the counts, leave the sheet alone

Rules, and how they were checked against the tracker (2026-12-12):
~/EA/projects/dashboard-2027/PLAN.md. Daily at 5:30 AM by launchd
(com.bigfundj.inquiry-mail-count.plist); after two failed runs in a row it
pushes one Reminder to the BIG FUN list.
"""
import argparse
import collections
import hashlib
import json
import re
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

COLUMNS = ["event_date", "asked_date", "kind", "status", "venue", "date_source", "key", "venue_key", "kind_source"]
TAB = "Inquiries (mail)"
BOOKING_SNAPSHOTS_SHEET_ID = "1JV5S1hbtYcXhVoeqsYVw_nhUvRoOlSBt5BYZ0ffxFkU"

# Paul, 2026-12-12: these folders, and not Waiting for Response, Action Required,
# QuickNote, Handoff (every handoff couple is also in Booked or an event folder)
# or the Inbox (new mail lands in the BIG FUN account, which isn't on Fastmail).
SALES_FOLDERS = ["Potential", "Booked", "Full", "Nope", "Cold", "Canceled"]
EVENT_FOLDER = re.compile(r"^BIG FUN/(?:\d{4}|xCompleted/\d{4}|xCanceled)/\d\d-\d\d-\d\d")

CACHE = Path.home() / ".local/share/dj-availability-checker/inquiry-mail-cache.json"
FAIL_FILE = Path.home() / ".inquiry-mail-count-failures"
ALERT_AFTER = 2
REMINDERS = "/opt/homebrew/bin/reminders"
MAX_LEAD_YEARS = 3          # a quoted date further before the event belongs to an older thread

OURS = re.compile(r"@(bigfundj\.com|love2tap\.com|lecternav\.com)$", re.I)
GENERIC = re.compile(r"^(messages@weddingwire|weddingvendors@zola|no-?reply|donotreply|notifications?@)", re.I)
AAG = re.compile(r"Allied Arts|Cafe Wisteria", re.I)   # venue handoffs: the dashboard leaves them out


# ---------------------------------------------------------------- reading text

QUOTE_START = re.compile(
    r"(?:\n|^)[\s>]*(?:On [^\n]{6,160}?wrote:|-{2,} ?Original Message ?-{2,}"
    r"|From: [^\n]+\n(?:[^\n]*\n){0,3}?[\s>]*(?:Sent|Date): )", re.I)
SIGNATURE = re.compile(
    r"\n\s*(?:Paul Burchfield|Paul B\.|-->Paul|Sincerely,|Cheers,|Warmly,|Best,|Thanks,|Thank you,|-- ?\n|Sent from my)", re.I)


def segments(body):
    """(own text, original inquiry): the message's own words above the quoted
    history, and the bottom of that history, each with any signature cut off."""
    parts = [re.sub(r"(?m)^\s*>+ ?", "", p) for p in QUOTE_START.split(body or "")]
    own = SIGNATURE.split(parts[0])[0]
    orig = SIGNATURE.split(parts[-1])[0] if len(parts) > 1 else ""
    return own, orig


MONTH = r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"
QUOTED = [
    (re.compile(r"On (?:\w{3}, )?" + MONTH + r" (\d{1,2}), (\d{4})"), "mdy"),        # On Dec 2, 2026 / On Wed, Dec 2, 2026
    (re.compile(r"On (?:\w{3}, )?(\d{1,2}) " + MONTH + r" (\d{4})"), "dmy"),         # On 28 Nov 2026
    (re.compile(r"(?:Sent|Date):\s*(?:\w+, )?" + MONTH + r" (\d{1,2}), (\d{4})"), "mdy"),  # Outlook header block
]


def quoted_dates(text):
    out = []
    for pattern, order in QUOTED:
        for m in pattern.finditer(text or ""):
            try:
                if order == "dmy":
                    out.append(datetime.strptime(f"{m[1]} {m[2][:3]} {m[3]}", "%d %b %Y").date())
                else:
                    out.append(datetime.strptime(f"{m[1][:3]} {m[2]} {m[3]}", "%b %d %Y").date())
            except ValueError:
                pass
    return out


def _date(y, mo, d):
    y = int(y)
    y = y + 2000 if y < 100 else y
    try:
        return date(y, int(mo), int(d))
    except ValueError:
        return None


SUBJECT = re.compile(r"\(\s*(?:MON|TUE|WED|THU|FRI|SAT|SUN)[A-Z]*\.?,?\s+(\d{1,2})[-/](\d{1,2})[-/](\d{2,4})(?:\s+(.+?))?\)\s*(?:BIG FUN|$)", re.I)
SUBJECT_DATE = re.compile(r"\(\s*(?:MON|TUE|WED|THU|FRI|SAT|SUN)[A-Z]*\.?,?\s+(\d{1,2})[-/](\d{1,2})[-/](\d{2,4})", re.I)
FOLDER_DATE = re.compile(r"/(\d\d)-(\d\d)-(\d\d)[^/]*$")
REPLY_DATE = re.compile(r"\b(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),? (\d\d)-(\d\d)-(\d\d)\b")


def subject_event_date(subject):
    m = SUBJECT_DATE.search(subject or "")
    return _date(m[3], m[1], m[2]) if m else None


def subject_venue(subject):
    m = SUBJECT.search(subject or "")
    return (m[4] or "").strip() if m else ""


def unmatched_venues(names, venues=None):
    """Venue names neither a regular nor in the BIG FUN database, once each, for the log
    (add them to the database and they match from the next run)."""
    import dj_core
    seen = {}
    for name in names:
        key = dj_core.venue_key(name, venues=venues)
        if key and not dj_core.venue_is_known(name, venues=venues):
            seen.setdefault(key.lower(), key)
    return sorted(seen.values(), key=str.lower)


def text_venue(text):
    """The one regular venue the couple's inquiry names, or "" (shared list in dj_core)."""
    import dj_core
    return dj_core.match_venue(text)[0]


def folder_event_date(folder):
    if "/Sales/" in folder:
        return None
    m = FOLDER_DATE.search(folder)
    return _date(m[3], m[1], m[2]) if m else None


def reply_event_date(text):
    m = REPLY_DATE.search(text or "")
    return _date(m[3], m[1], m[2]) if m else None


FREE = [
    re.compile(r"\b(\d{1,2})-(\d{1,2})-(\d{2})\b"),
    re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b"),
]
FREE_MONTH = re.compile(r"\b" + MONTH + r"\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?", re.I)
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


def free_text_dates(text, after):
    """Dates written any common way, on or after `after` and within three years."""
    out = []
    for pattern in FREE:
        for m in pattern.finditer(text or ""):
            d = _date(m[3], m[1], m[2])
            if d:
                out.append(d)
    for m in FREE_MONTH.finditer(text or ""):
        mo = MONTHS.index(m[1][:3].lower()) + 1
        for y in ([int(m[3])] if m[3] else [after.year, after.year + 1]):
            d = _date(y, mo, m[2])
            if d and d >= after:
                out.append(d)
                break
    return [d for d in out if after <= d <= date(after.year + MAX_LEAD_YEARS, 12, 31)]


WEDDING_WORDS = re.compile(
    r"\b(wedding|weddings|bride|groom|fianc[eé]e?|ceremony|married|marry|nuptials|elop\w*|newlywed|first dance|bridal|reception)\b", re.I)
OTHER_WORDS = re.compile(
    r"\b(birthday|bday|\d+(?:st|nd|rd|th) (?:birthday|party)|anniversary party|corporate|company|holiday party|office party"
    r"|team|employees?|offsite|conference|summit|gala|fundraiser|auction|school|prom|homecoming|graduation|grad party"
    r"|picnic|bar mitzvah|bat mitzvah|b'nai|quincea\w*|sweet (?:16|sixteen)|reunion|class of|memorial|celebration of life"
    r"|retirement|karaoke|silent disco|block party|festival|socials?|church|seder|sangeet|mehndi|garba|engagement party"
    r"|baby shower|alumni|av needs|video wall|networking|happy hour|open house|fun run|staff appreciation|invoice|training)\b", re.I)
COUPLE_FOLDER = re.compile(r": [A-Z][\w'-]*(?: [A-Z][\w'-]*)? and [A-Z]")


def classify_kind(text, couple_folder=False):
    w, o = len(WEDDING_WORDS.findall(text or "")), len(OTHER_WORDS.findall(text or ""))
    if w > o or (couple_folder and o <= w):
        return "wedding"
    return "other" if o else "unknown"


# ---------------------------------------------------------------- messages to couples

def parse_message(folder, uid, subject, sent, frm, to, mid, irt, refs, body):
    """One message, reduced to what grouping needs. `sent` is an ISO date or datetime string."""
    own, orig = segments(body)
    return {
        "folder": folder, "uid": uid, "subject": subject or "",
        "sent": str(sent)[:10],
        "addrs": sorted({a.lower() for a in list(frm) + list(to)
                         if a and not OURS.search(a) and not GENERIC.search(a)}),
        "mid": (mid or "").strip(), "irt": (irt or "").strip(), "refs": list(refs or []),
        "own": own[:4000], "orig": orig[:4000],
        "quoted": [str(d) for d in quoted_dates(body) if d.year >= 2014],
    }


def _strong_date(m):
    return folder_event_date(m["folder"]) or subject_event_date(m["subject"])


def build_rows(messages, gig_events=()):
    """One row per couple who asked: dated, and not a venue handoff. gig_events (from
    gig_events.load) settle wedding-or-not for couples we booked."""
    msgs = [dict(m) for m in messages]   # the caller's messages go into the cache untouched
    for m in msgs:
        m["_sent"] = date.fromisoformat(m["sent"])
        m["_ev"] = _strong_date(m)
        m["_src"] = "subject/folder" if m["_ev"] else None

    # Addresses seen on two or more event dates belong to planners, venues or
    # staff, and would chain unrelated couples together.
    seen = collections.defaultdict(set)
    for m in msgs:
        if m["_ev"]:
            for a in m["addrs"]:
                seen[a].add(m["_ev"])
    shared = {a for a, dates in seen.items() if len(dates) >= 2}
    for m in msgs:
        if not m["_ev"] and "/Sales/" in m["folder"]:
            d = reply_event_date(m["own"])
            if d and d >= m["_sent"]:
                m["_ev"], m["_src"] = d, "text"

    parent = list(range(len(msgs)))
    group_ev = [m["_ev"] for m in msgs]

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra == rb:
            return
        if group_ev[ra] and group_ev[rb] and group_ev[ra] != group_ev[rb]:
            return  # two different event dates are two couples (or one couple, twice)
        parent[ra] = rb
        group_ev[rb] = group_ev[rb] or group_ev[ra]

    links = collections.defaultdict(list)
    for i, m in enumerate(msgs):
        if folder_event_date(m["folder"]):
            links["folder:" + m["folder"]].append(i)
        for k in [m["mid"], m["irt"], *m["refs"]]:
            if k:
                links["id:" + k].append(i)
        for a in m["addrs"]:
            if a not in shared:
                links["addr:" + a].append(i)
    for key in sorted(links, key=lambda k: not k.startswith("folder:")):  # event folders first
        ids = links[key]
        for j in ids[1:]:
            union(ids[0], j)

    groups = collections.defaultdict(list)
    for i, m in enumerate(msgs):
        groups[find(i)].append(m)

    rows = []
    for g in groups.values():
        row = _summarize(g, gig_events)
        if row:
            rows.append(row)
    return sorted(rows, key=lambda r: (r["event_date"], r["asked_date"], r["key"]))


def _summarize(g, gig_events=()):
    g = sorted(g, key=lambda m: m["_sent"])
    folders = {m["folder"] for m in g}
    subjects = " ".join(m["subject"] for m in g)
    aag = bool(AAG.search(subjects) or any(AAG.search(f) for f in folders))

    folder_dates = [folder_event_date(f) for f in folders if folder_event_date(f)]
    dated = [m for m in g if m["_ev"]]
    if folder_dates:
        event, source = folder_dates[0], "subject/folder"
    elif dated:
        event, _ = collections.Counter(m["_ev"] for m in dated).most_common(1)[0]
        source = next(m["_src"] for m in dated if m["_ev"] == event)
    else:
        event = None

    first_sent = g[0]["_sent"]
    quoted = [date.fromisoformat(q) for m in g for q in m["quoted"]]

    def asked_for(ev):
        ok = [q for q in quoted if not ev or (q <= ev and (ev - q).days < 365 * MAX_LEAD_YEARS)]
        return min([first_sent] + ok)

    if event is None:
        asked = asked_for(None)
        newest = g[-1]
        for text in [m["subject"] + " " + m["own"] for m in g] + [newest["orig"]]:
            found = free_text_dates(text, asked)
            if found:
                event, source = found[0], "text"
                break
        if event is None:
            return None
    asked = asked_for(event)

    newest = g[-1]
    # What the event is, from the mail up to the event: after it come invoices and
    # thank-yous, which read like business mail and made long booked threads "other".
    before = [m for m in g if m["_sent"] <= event] or g[:1]
    text = " ".join([subjects] + [f for f in folders if folder_event_date(f)]
                    + [m["own"] for m in before] + [before[-1]["orig"]])
    couple_folder = any(COUPLE_FOLDER.search(f) for f in folders if folder_event_date(f))
    first_ids = sorted(m["mid"] or m["folder"] + m["uid"] for m in g[:1])
    venue = (next((subject_venue(m["subject"]) for m in g if subject_venue(m["subject"])), "")
             or text_venue(" ".join(m["orig"] for m in g)))
    import dj_core
    import gig_events as ge
    emails = sorted({a for m in g for a in m["addrs"]})
    gig_type = ge.event_type_for(str(event), emails=emails, events=gig_events)
    if gig_type:
        kind, kind_source = ("wedding" if gig_type == "Wedding" else "other"), "gigdb"
    else:
        kind, kind_source = classify_kind(text, couple_folder), "mail"
    if aag and kind != "other":
        return None   # AAG weddings come from the venue; its other events are ordinary sales
    return {
        "event_date": str(event),
        "asked_date": str(asked),
        "kind": kind,
        "status": "open" if all(f.endswith("/Sales/Potential") for f in folders) else "decided",
        "venue": venue,
        "date_source": source,
        "key": hashlib.sha1("|".join(first_ids).encode()).hexdigest()[:12],
        "venue_key": dj_core.venue_key(venue),
        "kind_source": kind_source,
        "_emails": emails,   # stays on the Mac: write_tab writes COLUMNS only
    }


SATURDAY_TAB = "Saturdays (checker)"
SATURDAY_COLUMNS = ["event_date", "peak", "spots", "booked", "aag_reserved", "spots_without_hold"]
PEAK_MONTHS = range(4, 11)   # April to October, as on the dashboard


def saturday_spots(data):
    """One row per Saturday from the checker's bulk availability data
    (dj_core.get_bulk_availability_data): open spots as the checker counts them
    from the DJ, TBA and AAG columns. The Matrix's NO SPOTS / 1 SPOT columns are
    never read (Paul, 2026-12-13: not credible)."""
    rows = []
    for d in data or []:
        day = d["date_obj"].date() if hasattr(d["date_obj"], "date") else d["date_obj"]
        if day.weekday() != 5:
            continue
        a = d["availability"]
        spots = int(a["available_spots"])
        if a.get("aag_reserved"):
            # The checker's own count (dj_core.analyze_availability) without its AAG RESERVED step:
            # DJs free to book, less TBA bookings, none at all when nobody can be the backup.
            free = max(0, len(a.get("available_booking", [])) - int(a.get("tba_bookings", 0)))
            if int(a.get("backup_count", 0)) == 0 and not a.get("available_backup"):
                free = 0
        else:
            free = spots
        rows.append({"event_date": day.isoformat(), "peak": "yes" if day.month in PEAK_MONTHS else "no",
                     "spots": spots, "booked": int(a["booked_count"]),
                     "aag_reserved": "yes" if a.get("aag_reserved") else "no", "spots_without_hold": free})
    return sorted(rows, key=lambda r: r["event_date"])


def read_saturdays(year):
    """The checker's Saturday counts for `year`, from the Availability Matrix."""
    import dj_core
    service, spreadsheet, sid = dj_core.init_google_sheets_auto()[:3]
    from datetime import datetime
    data = dj_core.get_bulk_availability_data(str(year), service, spreadsheet, sid,
                                              datetime(year, 1, 1), datetime(year, 12, 31))
    if data is None:
        raise RuntimeError(f"the checker could not read the {year} Matrix tab")
    return saturday_spots(data)


def sales_year(today):
    """The event year being sold: next year from September 1, else this year (same as the dashboard)."""
    return today.year + 1 if today.month >= 9 else today.year


def summary(rows, today):
    """Weddings asked by today for the sales year, and by the same date for the year before."""
    year = sales_year(today)
    try:
        last = today.replace(year=today.year - 1)
    except ValueError:
        last = today.replace(year=today.year - 1, day=28)
    weddings = [r for r in rows if r["kind"] != "other"]   # unknown counts as a wedding, as on the dashboard
    now = [r for r in weddings if r["event_date"][:4] == str(year) and r["asked_date"] <= str(today)]
    then = [r for r in weddings if r["event_date"][:4] == str(year - 1) and r["asked_date"] <= str(last)]
    return {"year": year, "asked": len(now), "asked_last_year": len(then),
            "open": sum(r["status"] == "open" for r in now)}


# ---------------------------------------------------------------- mail and sheet

def stamp():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def inquiry_folders(imap):
    typ, listing = imap.list('"BIG FUN"', "*")
    names = []
    for raw in listing or []:
        line = raw.decode() if isinstance(raw, bytes) else str(raw)
        if ' "/" ' not in line:
            continue
        names.append(line.split(' "/" ', 1)[1].strip().strip('"'))
    want = [f"BIG FUN/Sales/{s}" for s in SALES_FOLDERS if f"BIG FUN/Sales/{s}" in names]
    return want + sorted(n for n in names if EVENT_FOLDER.match(n))


def fetch_messages(imap, folders, since, cache):
    """Every message since `since` in `folders`, parsed; only mail not already in
    the cache is downloaded. The cache is keyed by folder, UIDVALIDITY and UID."""
    import email
    import imaplib
    from email.header import decode_header, make_header
    from email.utils import getaddresses, parsedate_to_datetime

    def dec(v):
        try:
            return str(make_header(decode_header(v or "")))
        except Exception:  # noqa: BLE001 - a broken header keeps its raw text
            return v or ""

    out, fresh = [], {}
    for folder in folders:
        typ, _ = imap.select(f'"{folder}"', readonly=True)
        if typ != "OK":
            continue
        validity = (imap.response("UIDVALIDITY")[1] or [b""])[0]
        validity = validity.decode() if isinstance(validity, bytes) else str(validity)
        old = cache.get(folder, {})
        known = old.get("msgs", {}) if old.get("uidvalidity") == validity else {}
        typ, data = imap.uid("SEARCH", None, "SINCE", since.strftime("%d-%b-%Y"))
        uids = [u.decode() for u in (data[0] or b"").split()]
        keep = {u: known[u] for u in uids if u in known}
        missing = [u for u in uids if u not in known]
        for i in range(0, len(missing), 100):
            typ, rows = imap.uid("FETCH", ",".join(missing[i:i + 100]), "(UID INTERNALDATE BODY.PEEK[])")
            for r in rows or []:
                if not isinstance(r, tuple):
                    continue
                uid = re.search(rb"UID (\d+)", r[0]).group(1).decode()
                msg = email.message_from_bytes(r[1])
                try:
                    sent = parsedate_to_datetime(msg["Date"]).date().isoformat()
                except Exception:  # noqa: BLE001 - fall back to the server's arrival date
                    t = imaplib.Internaldate2tuple(r[0])
                    sent = date(t.tm_year, t.tm_mon, t.tm_mday).isoformat() if t else since.isoformat()
                plain = html = ""
                for part in msg.walk():
                    kind = part.get_content_type()
                    if kind not in ("text/plain", "text/html"):
                        continue
                    try:
                        text = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
                    except Exception:  # noqa: BLE001 - skip an undecodable part
                        continue
                    if kind == "text/plain" and not plain:
                        plain = text
                    if kind == "text/html" and not html:
                        html = text
                body = plain or re.sub(r"<[^>]+>", " ", html)
                body = re.sub(r"[ \t]+", " ", body)[:40000]
                keep[uid] = parse_message(
                    folder=folder, uid=uid, subject=dec(msg["Subject"]), sent=sent,
                    frm=[a for _, a in getaddresses([msg.get("From", "")])],
                    to=[a for _, a in getaddresses([msg.get("To", ""), msg.get("Cc", "")])],
                    mid=msg.get("Message-ID"), irt=msg.get("In-Reply-To"),
                    refs=(msg.get("References") or "").split(), body=body)
        fresh[folder] = {"uidvalidity": validity, "msgs": keep}
        out.extend(keep.values())
    return out, fresh


def load_cache():
    try:
        return json.loads(CACHE.read_text())
    except (OSError, ValueError):
        return {}


def save_cache(cache):
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    tmp = CACHE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache))
    tmp.replace(CACHE)


def sheets_client():
    import gspread
    from google.oauth2.service_account import Credentials
    creds = Credentials.from_service_account_file(
        str(Path(__file__).with_name("your-credentials.json")),
        scopes=["https://www.googleapis.com/auth/spreadsheets"])
    return gspread.authorize(creds)


def write_tab(gc, rows, ran_at, tab=TAB, columns=COLUMNS):
    import gspread
    sheet = gc.open_by_key(BOOKING_SNAPSHOTS_SHEET_ID)
    try:
        ws = sheet.worksheet(tab)
    except gspread.WorksheetNotFound:
        ws = sheet.add_worksheet(tab, rows=len(rows) + 10, cols=len(columns) + 3)
    values = [columns + ["", "Last run", ran_at]] + [[r[c] for c in columns] for r in rows]
    ws.clear()
    ws.update(values, "A1", value_input_option="RAW")


def alert(message):
    try:
        subprocess.run([REMINDERS, "add", "BIG FUN", "Inquiry mail count is failing",
                        "--notes", f"{message} Log: ~/Library/Logs/bigfun/inquiry-mail-count.log"],
                       check=True, capture_output=True, timeout=30)
        return True
    except Exception:  # noqa: BLE001 - the log line still records the failure
        return False


def record_failure(message):
    count = int(FAIL_FILE.read_text().strip() or 0) + 1 if FAIL_FILE.exists() else 1
    FAIL_FILE.write_text(str(count))
    if count == ALERT_AFTER and alert(message):
        print(f"{stamp()} reminder pushed after {count} failures in a row")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="read the mail and print the counts; write nothing")
    args = ap.parse_args(argv)

    import imaplib
    import dj_core
    today = date.today()
    since = date(sales_year(today) - 3, 6, 1)
    try:
        creds = dj_core.load_imap_credentials()
        if not creds:
            raise RuntimeError("no IMAP password in Keychain (bigfun-imap)")
        imap = imaplib.IMAP4_SSL(creds["host"], creds["port"])
        imap.login(creds["username"], creds["password"])
        try:
            folders = inquiry_folders(imap)
            messages, fresh = fetch_messages(imap, folders, since, load_cache())
        finally:
            imap.logout()
        save_cache(fresh)   # local only, saved even on a dry run so the next run starts warm
        import gig_events
        try:
            pulled, _, _ = gig_events.refresh(today)
        except Exception as e:  # noqa: BLE001 - yesterday's copy still answers
            print(f"{stamp()} Gig DB pull failed ({type(e).__name__}); using the stored events")
        events = gig_events.load()
        rows = build_rows(messages, events)
        s = summary(rows, today)
        import tracker_clean
        gc = sheets_client()
        clean = tracker_clean.build_clean_rows(tracker_clean.read_tracker(gc), rows, events)
        saturdays = read_saturdays(sales_year(today))
        if not args.dry_run:
            ran_at = stamp()
            write_tab(gc, rows, ran_at)
            write_tab(gc, clean, ran_at, tracker_clean.CLEAN_TAB, tracker_clean.CLEAN_COLUMNS)
            write_tab(gc, saturdays, ran_at, SATURDAY_TAB, SATURDAY_COLUMNS)
    except Exception as e:  # noqa: BLE001 - one line in the log, non-zero exit
        print(f"{stamp()} FAILED: {type(e).__name__}: {str(e).splitlines()[0] if str(e) else ''}")
        if not args.dry_run:
            record_failure(f"The run crashed: {type(e).__name__}.")
        return 1

    FAIL_FILE.unlink(missing_ok=True)
    # Only the weddings the dashboard's venue table compares: last year's and this year's.
    years = {str(sales_year(today) - 1), str(sales_year(today))}
    missing = unmatched_venues([r["venue"] for r in rows if r["event_date"][:4] in years and r["kind"] != "other"]
                               + [r["venue"] for r in clean if str(r["event_year"]) in years and r["wedding"] != "no"])
    if missing:
        print(f"{stamp()} {len(missing)} venues not in the BIG FUN database (add them to match): "
              + "; ".join(missing))
    print(f"{stamp()} {len(folders)} folders, {len(messages)} messages, {len(rows)} couples, "
          f"{len(clean)} tracker rows cleaned; "
          f"{s['year']} weddings asked by today: {s['asked']} ({s['open']} still deciding), "
          f"{s['year'] - 1} at this point: {s['asked_last_year']}{' (dry run, nothing written)' if args.dry_run else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
