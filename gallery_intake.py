#!/usr/bin/env python3
"""
Gallery intake
==============
A photographer's gallery download (any folder name, usually in ~/Downloads)
becomes an archive folder on The Crate, with the wedding's text file inside:

  <archive>/09-12-26 - Amy and Brad - Swank Farm Barns/
      09-12-26 - Amy and Brad - Swank Farm Barns.txt
      Full Gallery/            (or Sneak Peeks/; a later delivery adds a subfolder)

Identification: the photos' EXIF gives the photographer (Artist/Copyright) and a
capture month-day. The year is not trusted (a camera clock said 2025 for a 2026
wedding, and the file date is the Lightroom export), so the Gig DB is asked
about that month-day in several years and the venue word in the folder name
breaks the tie. Paul confirms before anything is renamed.

iCloud: ~/Downloads is the iCloud one, so most files are dataless placeholders.
They are downloaded (brctl) and checked before the copy; the copy is verified by
name and size before the source is deleted.

Usage:
  python3 gallery_intake.py identify "~/Downloads/Swank Farms"          # JSON: metadata + candidates
  python3 gallery_intake.py run "~/Downloads/Swank Farms" --pick 1 --kind "Full Gallery" [--vendors v.json] [--source email.txt] [--venue "Swank Farms"] [--dry-run]
  python3 gallery_intake.py run FOLDER --date 2026-09-12 --couple "Amy and Brad" --client "..." --venue ... --dj Paul --kind ...
  python3 gallery_intake.py button [FOLDER]     # dialogs: pick the event and the delivery kind, then run
  python3 gallery_intake.py annotate MASTER_FOLDER --vendors v.json [--source email.txt] [--post URL]
  python3 gallery_intake.py adopt OLD_FOLDER --date 2025-04-05 --couple "Sophia and Clay" --venue ... --dj Paul [--kind ...] [--vendors v.json]

A vendors JSON file is a list of {"role", "name", "contact", "instagram", "website"}.
"""

import argparse
import html
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from datetime import date, datetime
from pathlib import Path

ARCHIVE_ROOT = Path("/Volumes/The Crate/MOVE TO EXTERNAL/BIG FUN/pictures and videos")
DOWNLOADS = Path.home() / "Downloads"
GIG_DATABASE_URL = "https://database.bigfundj.com/bigfunadmin/availabilityjson.php"
LOG_PATH = "/tmp/bigfun-gallery-intake.log"
SF_DATALESS = 0x40000000
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".dng", ".tif", ".tiff", ".gif", ".webp",
              ".mp4", ".mov", ".m4v", ".webm", ".avi"}
DELIVERY_KINDS = ["Full Gallery", "Sneak Peeks", "Video", "Other"]
EXIF_SAMPLE = 40            # photos read for metadata; enough to find the shoot day
DOWNLOAD_TIMEOUT = 1800     # seconds to wait for iCloud

DJ_NAME_MAP = {"henry": "Henry", "paul": "Paul", "stefano": "Stefano", "woody": "Woody",
               "felipe": "Felipe", "stephanie": "Stephanie"}

# words in a download folder name that never name a venue
_GENERIC_WORDS = {"wedding", "weddings", "download", "downloads", "album", "gallery", "sneak",
                  "peek", "peeks", "photos", "photo", "pictures", "images", "pt", "part", "final",
                  "highlights", "the", "and", "of", "at", "by"}


class IntakeError(Exception):
    pass


# =============================================================================
# Photo metadata
# =============================================================================

def image_files(folder):
    """Media files directly in the folder (and one level down), no dotfiles."""
    folder = Path(folder)
    out = []
    for p in sorted(folder.rglob("*")):
        if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in IMAGE_EXTS:
            if len(p.relative_to(folder).parts) <= 2:
                out.append(p)
    return out


def read_photo_metadata(folder, sample=EXIF_SAMPLE):
    """{'photographer', 'capture_dates': {'YYYY-MM-DD': n}, 'camera', 'file_count'}.
    Reads EXIF from a spread of the JPEGs so one odd file does not decide anything."""
    from PIL import Image
    from PIL.ExifTags import TAGS
    files = image_files(folder)
    jpegs = [p for p in files if p.suffix.lower() in (".jpg", ".jpeg", ".tif", ".tiff", ".png", ".webp")]
    step = max(1, len(jpegs) // sample) if jpegs else 1
    dates, artists, cameras = Counter(), Counter(), Counter()
    for p in jpegs[::step][:sample]:
        try:
            ex = Image.open(p).getexif()
        except Exception:
            continue
        top = {TAGS.get(k, k): v for k, v in ex.items()}
        try:
            sub = {TAGS.get(k, k): v for k, v in ex.get_ifd(0x8769).items()}
        except Exception:
            sub = {}
        stamp = sub.get("DateTimeOriginal") or sub.get("DateTimeDigitized")
        if stamp and re.match(r"\d{4}:\d{2}:\d{2}", str(stamp)):
            dates[str(stamp)[:10].replace(":", "-")] += 1
        for key in ("Artist", "Copyright"):
            v = str(top.get(key) or "").strip().strip("\x00")
            if v:
                artists[v] += 1
                break
        model = " ".join(str(top.get(k) or "").strip() for k in ("Make", "Model")).strip()
        if model:
            cameras[model] += 1
    return {
        "photographer": _title(artists.most_common(1)[0][0]) if artists else None,
        "capture_dates": dict(dates.most_common()),
        "camera": cameras.most_common(1)[0][0] if cameras else None,
        "file_count": len(files),
    }


def _title(name):
    return name.title() if name.isupper() or name.islower() else name


# =============================================================================
# Which wedding is this
# =============================================================================

def candidate_dates(month_day, exif_year, download_year, today=None):
    """Dates to ask the Gig DB about for a capture month-day, most likely first,
    no duplicates, nothing after today. The EXIF year leads, but cameras drift
    (one said 2025 for a 2026 wedding), so its neighbours and the years around
    the download come too."""
    today = today or date.today()
    month, day = (int(x) for x in month_day.split("-"))
    years = []
    if exif_year:
        years += [exif_year, exif_year + 1, exif_year - 1]
    years += [download_year, download_year - 1]
    out = []
    for y in years:
        try:
            d = date(y, month, day)
        except ValueError:
            continue
        if d <= today and d not in out:
            out.append(d)
    return out


def couple_short(client_name):
    """'Amy Ferracane and Brad Dillard' -> 'Amy and Brad'. A name without a
    pair separator is returned as it is (a company, a single host)."""
    parts = re.split(r"\s+(?:and|&)\s+", client_name.strip(), maxsplit=1, flags=re.I)
    if len(parts) != 2:
        return client_name.strip()
    return f"{parts[0].split()[0]} and {parts[1].split()[0]}"


def dj_short(assigned_dj):
    full = (assigned_dj or "").strip()
    if not full or full.lower() == "unassigned":
        return "TBA"
    first = full.split()[0]
    return DJ_NAME_MAP.get(first.lower(), first)


def normalize_event(raw):
    client = html.unescape(raw.get("client_name", "") or "")
    return {
        "date": datetime.strptime(raw["event_date"], "%Y-%m-%d").date(),
        "venue": html.unescape(raw.get("venue_name", "") or "").strip(),
        "client": client.strip(),
        "couple": couple_short(client),
        "dj": dj_short(html.unescape(raw.get("assigned_dj", "") or "")),
        "event_type": (raw.get("event_type") or "").strip(),
    }


def gig_db_fetch(d):
    import requests
    resp = requests.get(f"{GIG_DATABASE_URL}?date={d.month}/{d.day}/{d.year}", timeout=15)
    resp.raise_for_status()
    return resp.json() or []


def fetch_events(dates, fetch=None):
    """Normalized events on each date, setups left out."""
    fetch = fetch or gig_db_fetch
    out = []
    for d in dates:
        for raw in fetch(d):
            ev = normalize_event(raw)
            if ev["event_type"].lower() == "setup":
                continue
            out.append(ev)
    return out


def _venue_words(folder_name):
    words = re.findall(r"[A-Za-z]{3,}", folder_name)
    return {w.lower() for w in words if w.lower() not in _GENERIC_WORDS}


def rank_events(events, folder_name, file_names=()):
    """Events whose venue shares a word with the folder name (or with the
    photographer's file names), or whose couple's first names appear run
    together in the folder name, come first; the rest keep their order. Each
    gets a 'venue_match' flag."""
    words = _venue_words(folder_name)
    for fn in list(file_names)[:5]:
        words |= _venue_words(Path(fn).stem)
    squashed = re.sub(r"[^a-z]", "", folder_name.lower())   # 'lauradylanswedding...'
    ranked = []
    for ev in events:
        venue_words = {w.lower() for w in re.findall(r"[A-Za-z]{3,}", ev["venue"])}
        match = bool(words & venue_words)
        firsts = [p.lower() for p in re.split(r"\s+and\s+", ev["couple"]) if p]
        if len(firsts) == 2 and (firsts[0] + firsts[1] in squashed or firsts[1] + firsts[0] in squashed):
            match = True   # the couple's first names run together in the folder name
        ranked.append(dict(ev, venue_match=match))
    return sorted(ranked, key=lambda e: not e["venue_match"])


def identify(folder, today=None, fetch=None):
    folder = Path(folder)
    meta = read_photo_metadata(folder)
    download_year = datetime.fromtimestamp(folder.stat().st_mtime).year
    candidates, asked = [], []
    for capture, _n in list(meta["capture_dates"].items())[:2]:
        y, m, d = capture.split("-")
        for cd in candidate_dates(f"{m}-{d}", int(y), download_year, today):
            if cd not in asked:
                asked.append(cd)
    if asked:
        candidates = rank_events(fetch_events(asked, fetch=fetch), folder.name,
                                 file_names=[p.name for p in image_files(folder)[:5]])
    return {"folder": str(folder), "metadata": meta, "download_year": download_year,
            "dates_asked": [d.isoformat() for d in asked], "candidates": candidates}


# =============================================================================
# Names and the text file
# =============================================================================

def folder_name(d, couple, venue):
    name = f"{d.strftime('%m-%d-%y')} - {couple} - {venue}"
    name = re.sub(r"\s*[/:\\]\s*", " - ", name)
    return re.sub(r"\s+", " ", name).strip()


def _vendor_lines(vendors):
    rows = []
    for v in vendors:
        name = v.get("name", "")
        if v.get("contact"):
            name += f" ({v['contact']})"
        handle = f"@{v['instagram'].lstrip('@')}" if v.get("instagram") else ""
        rows.append((v.get("role", "") or "", name, handle, v.get("website") or ""))
    w1 = max((len(r[0]) for r in rows), default=0)
    w2 = max((len(r[1]) for r in rows), default=0)
    lines = []
    for role, name, handle, site in rows:
        line = f"{role:<{w1}}   {name:<{w2}}   {handle}".rstrip()
        lines.append(line)
        if site:
            lines.append(" " * (w1 + 3) + site)
    return lines


def ig_tags(vendors):
    seen, tags = set(), []
    for v in vendors:
        h = (v.get("instagram") or "").lstrip("@").strip()
        if h and h.lower() not in seen:
            seen.add(h.lower())
            tags.append("@" + h)
    return " ".join(tags)


def render_text(event, vendors, source=None, deliveries=(), posts=()):
    d = event["date"]
    lines = [folder_name(d, event["couple"], event["venue"]),
             d.strftime("%A, %B %-d, %Y"),
             event.get("client") or event["couple"],
             event["venue"],
             f"DJ: {event['dj']}",
             f"Delivered: {', '.join(deliveries)}" if deliveries else "Delivered:",
             ""]
    if vendors:
        lines += ["VENDORS"] + _vendor_lines(vendors) + [""]
        tags = ig_tags(vendors)
        if tags:
            lines += ["IG TAGS (copy/paste)", tags, ""]
    lines += ["POSTS"] + list(posts) + [""]
    if source:
        lines += ["SOURCE", source.rstrip(), ""]
    return "\n".join(lines)


_SECTION_RE = re.compile(r"^(VENDORS|IG TAGS \(copy/paste\)|POSTS|SOURCE)$", re.M)


def parse_text(text):
    """The text file back into its parts: header lines, vendors block (raw lines),
    posts, source."""
    positions = [(m.start(), m.group(1)) for m in _SECTION_RE.finditer(text)]
    header_end = positions[0][0] if positions else len(text)
    header = text[:header_end].rstrip("\n").splitlines()
    sections = {}
    for i, (pos, name) in enumerate(positions):
        end = positions[i + 1][0] if i + 1 < len(positions) else len(text)
        body = text[pos:end].splitlines()[1:]
        sections[name] = "\n".join(body).strip("\n")
    posts = [l for l in sections.get("POSTS", "").splitlines() if l.strip()]
    return {"header": header, "vendors_raw": sections.get("VENDORS", ""),
            "posts": posts, "source": sections.get("SOURCE", "") or None}


def _header_event(header):
    """Rebuild the event dict from the header lines render_text wrote."""
    first = header[0]
    m = re.match(r"(\d{2}-\d{2}-\d{2}) - (.+?) - (.+)$", first)
    d = datetime.strptime(m.group(1), "%m-%d-%y").date()
    dj = next((l.split(":", 1)[1].strip() for l in header if l.startswith("DJ:")), "")
    delivered = next((l.split(":", 1)[1].strip() for l in header if l.startswith("Delivered:")), "")
    deliveries = [x.strip() for x in delivered.split(",") if x.strip()]
    return {"date": d, "couple": m.group(2), "venue": m.group(3), "client": header[2], "dj": dj}, deliveries


def update_text(text, deliveries_add=(), vendors=None, source_add=None, posts_add=()):
    """A second delivery, new vendors, another email or a post link folded into
    an existing text file. POSTS and SOURCE are kept; a VENDORS block is replaced
    only when vendors are given."""
    parts = parse_text(text)
    event, deliveries = _header_event(parts["header"])
    for k in deliveries_add:
        if k not in deliveries:
            deliveries.append(k)
    posts = parts["posts"] + [p for p in posts_add if p not in parts["posts"]]
    source = parts["source"]
    if source_add and source_add.strip() not in (source or ""):
        source = (source + "\n\n----\n\n" + source_add.rstrip()) if source else source_add.rstrip()
    if vendors is None:
        # keep the old block verbatim
        new = render_text(event, [], source=source, deliveries=deliveries, posts=posts)
        if parts["vendors_raw"]:
            old_block = text[text.index("VENDORS"):text.index("POSTS")]
            new = new.replace("POSTS", old_block + "POSTS", 1)
        return new
    return render_text(event, vendors, source=source, deliveries=deliveries, posts=posts)


# =============================================================================
# iCloud and the move
# =============================================================================

def _flags(p):
    return os.stat(p).st_flags


def dataless_files(folder, flags=_flags):
    return [p for p in image_files(folder) if flags(p) & SF_DATALESS]


def _read_one(p):
    with open(p, "rb") as fh:
        fh.read(1)


def ensure_downloaded(folder, flags=_flags, run=subprocess.run, read_one=_read_one, sleep=time.sleep,
                      timeout=DOWNLOAD_TIMEOUT, now=time.monotonic, log=None):
    """Materialize every evicted file in the folder and return True when none
    is dataless, False when the timeout passes first.

    `brctl download` on the folder does nothing (2026-12-02: 564 files sat
    dataless for minutes), so each file is asked for by name and then read
    one byte, which blocks until iCloud has it (about half a second a file)."""
    start = now()
    last = None
    while True:
        missing = dataless_files(folder, flags=flags)
        if not missing:
            return True
        if log and len(missing) != last:
            log(f"  waiting on iCloud: {len(missing)} files still to download")
            last = len(missing)
        if now() - start > timeout:
            return False
        for p in missing:
            if now() - start > timeout:
                return False
            run(["/usr/bin/brctl", "download", str(p)], capture_output=True)
            try:
                read_one(p)
            except OSError:
                pass
        sleep(1)


def archive_mounted(root=ARCHIVE_ROOT):
    return Path(root).is_dir()


def verify_copy(src, dst):
    """Same file names and sizes, dotfiles ignored."""
    def listing(folder):
        return {p.relative_to(folder): p.stat().st_size
                for p in Path(folder).rglob("*") if p.is_file() and not p.name.startswith(".")}
    return listing(src) == listing(dst)


def move_delivery(src, master, kind, dry_run=False, verify=verify_copy, log=None):
    """Copy the delivery folder to <master>/<kind>, verify, then delete the
    source. Refuses an existing destination. Returns the destination path."""
    src, master = Path(src), Path(master)
    dest = master / kind
    if dest.exists():
        raise IntakeError(f"Already there: {dest}")
    if dry_run:
        return dest
    master.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns(".DS_Store", ".*"))
    if not verify(src, dest):
        shutil.rmtree(dest, ignore_errors=True)
        raise IntakeError(f"Copy did not verify, source kept: {src}")
    shutil.rmtree(src)
    if log:
        log(f"  moved {src} -> {dest}")
    return dest


# =============================================================================
# Running it
# =============================================================================

def _log(line):
    stamp = datetime.now().strftime("%H:%M:%S")
    print(line, flush=True)
    try:
        with open(LOG_PATH, "a") as fh:
            fh.write(f"{stamp} {line}\n")
    except OSError:
        pass


def load_vendors(path):
    if not path:
        return None
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, list):
        raise IntakeError("vendors file must be a JSON list")
    return data


def find_master(archive_root, d, couple):
    """An archive folder already holding this wedding, whatever its suffix:
    '04-12-25 - Sarah and Connor' or '04-12-25 - Sarah and Connor - Kohl Mansion'."""
    prefix = f"{d.strftime('%m-%d-%y')} - {couple}"
    for p in sorted(Path(archive_root).iterdir()):
        if not p.is_dir():
            continue
        name = re.sub(r"\s+", " ", p.name).strip()
        if name == prefix or name.startswith(prefix + " - ") or name.startswith(prefix + " ("):
            return p
    return None


def _is_our_text(text):
    first = (text.splitlines() or [""])[0]
    return bool(re.match(r"\d{2}-\d{2}-\d{2} - .+ - .+$", first)) and "POSTS" in text


def _adopt_master(old, master, txt_new, dry_run, log):
    """Rename an old archive folder to the current shape and return the old
    freeform text (to keep as SOURCE), or None if the old file is already ours."""
    legacy = None
    old_txts = [p for p in old.glob("*.txt") if p.stem.startswith(old.name[:8])]
    if not old_txts:
        old_txts = [p for p in old.glob("*.txt")]
    text = old_txts[0].read_text(encoding="utf-8", errors="replace") if old_txts else None
    if old != master:
        log(f"  renaming {old.name} -> {master.name}")
        if not dry_run:
            old.rename(master)
    if old_txts and text is not None:
        src = master / old_txts[0].name
        if _is_our_text(text):
            if src != txt_new and not dry_run:
                src.rename(txt_new)
        else:
            legacy = text
            if not dry_run and src.exists() and src != txt_new:
                src.unlink()
    return legacy


def run_intake(folder, event, kind, archive_root=ARCHIVE_ROOT, vendors=None, source=None,
               dry_run=False, downloader=ensure_downloaded, log=_log):
    """The whole step for one delivery folder. Returns the master folder path."""
    folder = Path(folder)
    if not folder.is_dir():
        raise IntakeError(f"No such folder: {folder}")
    if not archive_mounted(archive_root):
        raise IntakeError(f"The Crate is not mounted ({archive_root})")
    name = folder_name(event["date"], event["couple"], event["venue"])
    master = Path(archive_root) / name
    txt = master / f"{name}.txt"
    log(f"{'[DRY RUN] ' if dry_run else ''}{folder.name} -> {name} / {kind}")
    old = find_master(archive_root, event["date"], event["couple"])
    if (old or master) .joinpath(kind).exists():
        raise IntakeError(f"{name} already has a '{kind}' folder. Pick another kind.")
    if not dry_run:
        if not downloader(folder, log=log):
            raise IntakeError("iCloud did not finish downloading the folder. Try again later.")
    legacy = _adopt_master(old, master, txt, dry_run, log) if old else None
    if old and old != master and not dry_run:
        try:
            folder = master / folder.relative_to(old)   # the download was already inside the old folder
        except ValueError:
            pass
    move_delivery(folder, master, kind, dry_run=dry_run, log=log)
    if legacy is not None:
        new_text = render_text(event, vendors or [], source=legacy, deliveries=[kind])
        if source:
            new_text = update_text(new_text, source_add=source)
    elif txt.exists():
        new_text = update_text(txt.read_text(encoding="utf-8"), deliveries_add=[kind],
                               vendors=vendors, source_add=source)
    else:
        new_text = render_text(event, vendors or [], source=source, deliveries=[kind])
    if dry_run:
        log("  would write " + str(txt))
        log(new_text)
    else:
        txt.write_text(new_text, encoding="utf-8")
        log(f"  wrote {txt.name}")
    return master


def adopt_existing(old, event, kind, vendors=None, source=None, dry_run=False, log=_log):
    """Restructure a wedding folder that is already on the drive: rename it to
    the current shape, move everything but the text file into <kind>/, and
    rewrite the text file with the old freeform text kept under SOURCE.
    Returns the master folder path."""
    old = Path(old)
    if not old.is_dir():
        raise IntakeError(f"No such folder: {old}")
    name = folder_name(event["date"], event["couple"], event["venue"])
    master = old.parent / name
    if (old / kind).exists():
        raise IntakeError(f"{old.name} already has a '{kind}' folder")
    if master != old and master.exists():
        raise IntakeError(f"Already there: {master}")
    txts = [p for p in old.glob("*.txt")]
    legacy = "\n\n----\n\n".join(t.read_text(encoding="utf-8", errors="replace").strip("\n") for t in txts) or None
    if legacy and _is_our_text(legacy):
        legacy = None   # already ours: nothing to carry over as source
    to_move = [p for p in old.iterdir() if p.suffix.lower() != ".txt" and not p.name.startswith(".")]
    log(f"{'[DRY RUN] ' if dry_run else ''}{old.name} -> {name} / {kind} ({len(to_move)} items moved in)")
    if dry_run:
        return master
    if master != old:
        old.rename(master)
    dest = master / kind
    dest.mkdir()
    for p in to_move:
        (master / p.name).rename(dest / p.name)
    for t in txts:
        (master / t.name).unlink()
    src = source
    if legacy:
        src = legacy + (("\n\n----\n\n" + source.rstrip()) if source else "")
    text = render_text(event, vendors or [], source=src, deliveries=[kind])
    (master / f"{name}.txt").write_text(text, encoding="utf-8")
    log(f"  wrote {name}.txt")
    return master


def annotate(master, vendors=None, source=None, posts=(), dry_run=False, log=_log):
    """Add vendors, an email or a post link to an existing master folder's text file."""
    master = Path(master)
    txt = master / f"{master.name}.txt"
    if not txt.exists():
        volume = Path(*master.parts[:3]) if master.parts[:2] == ("/", "Volumes") else None
        if volume and not volume.exists():
            raise IntakeError(f"{volume.name} is not mounted ({volume})")
        raise IntakeError(f"No text file in {master}")
    new_text = update_text(txt.read_text(encoding="utf-8"), vendors=vendors,
                           source_add=source, posts_add=posts)
    if dry_run:
        log(new_text)
    else:
        txt.write_text(new_text, encoding="utf-8")
        log(f"  updated {txt}")
    return txt


# ---- dialogs (button path) --------------------------------------------------

def _osascript(script, timeout=1800):
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout)
    return r.stdout.strip() if r.returncode == 0 else None


def _choose(prompt, items, title="Gallery Intake"):
    if not items:
        return None
    esc = lambda s: s.replace("\\", "\\\\").replace('"', '\\"')
    lst = ", ".join(f'"{esc(i)}"' for i in items)
    out = _osascript(f'choose from list {{{lst}}} with prompt "{esc(prompt)}" with title "{esc(title)}" '
                     f'default items {{"{esc(items[0])}"}}')
    return None if out in (None, "false") else out


def _ask_text(prompt, default="", title="Gallery Intake"):
    esc = lambda s: s.replace("\\", "\\\\").replace('"', '\\"')
    return _osascript(f'text returned of (display dialog "{esc(prompt)}" default answer "{esc(default)}" '
                      f'with title "{esc(title)}")')


def _alert(text, title="Gallery Intake"):
    esc = text.replace("\\", "\\\\").replace('"', '\\"')
    _osascript(f'display dialog "{esc}" with title "{title}" buttons {{"OK"}} default button 1 with icon caution')


def _notify(text):
    esc = text.replace('"', '\\"')
    _osascript(f'display notification "{esc}" with title "Gallery Intake"', timeout=10)


def download_folders(root=DOWNLOADS, minimum=5):
    """Folders in Downloads holding at least `minimum` media files, newest first."""
    out = []
    for p in Path(root).iterdir():
        if p.is_dir() and not p.name.startswith(".") and len(image_files(p)) >= minimum:
            out.append(p)
    return sorted(out, key=lambda p: p.stat().st_mtime, reverse=True)


def finder_selection():
    out = _osascript('tell application "Finder" to set sel to selection as alias list\n'
                     'set outText to ""\nrepeat with a in sel\n'
                     'set outText to outText & POSIX path of a & linefeed\nend repeat\nreturn outText')
    paths = [Path(l.rstrip("/")) for l in (out or "").splitlines() if l.strip()]
    return [p for p in paths if p.is_dir()]


def button(folder=None, dry_run=False):
    """Pick the folder (argument, Finder selection, or a chooser), identify, confirm, run."""
    if folder is None:
        picked = finder_selection()
        if len(picked) == 1:
            folder = picked[0]
        else:
            names = [p.name for p in download_folders()]
            if not names:
                _alert("No photo folders in Downloads, and nothing selected in Finder.")
                return 1
            choice = _choose("Which download folder?", names)
            if not choice:
                return 0
            folder = DOWNLOADS / choice
    folder = Path(folder)
    if not archive_mounted():
        _alert(f"The Crate is not mounted:\n{ARCHIVE_ROOT}")
        return 1
    info = identify(folder)
    meta = info["metadata"]
    labels, events = [], []
    for ev in info["candidates"]:
        star = "★ " if ev["venue_match"] else ""
        labels.append(f"{star}{ev['date'].strftime('%m-%d-%y')}  {ev['couple']}  ·  {ev['venue']}  ·  DJ {ev['dj']}")
        events.append(ev)
    labels.append("None of these (type it in)")
    shot = ", ".join(f"{d} ({n})" for d, n in list(meta["capture_dates"].items())[:3]) or "no capture dates"
    prompt = (f"{folder.name}: {meta['file_count']} files, shot {shot}"
              + (f", by {meta['photographer']}" if meta["photographer"] else "") + ".\n\nWhich wedding?")
    choice = _choose(prompt, labels)
    if not choice:
        return 0
    if choice == labels[-1]:
        typed = _ask_text("Date (YYYY-MM-DD), couple, venue, DJ, separated by |",
                          "2026-09-12 | Amy and Brad | Swank Farm Barns | Paul")
        if not typed:
            return 0
        d, couple, venue, dj = [x.strip() for x in typed.split("|")]
        event = {"date": datetime.strptime(d, "%Y-%m-%d").date(), "couple": couple,
                 "client": couple, "venue": venue, "dj": dj}
    else:
        event = events[labels.index(choice)]
    venue = _ask_text("Venue name for the folder (shorten if you like):", event["venue"])
    if venue is None:
        return 0
    event = dict(event, venue=venue.strip() or event["venue"])
    kind = _choose("What is this delivery?", DELIVERY_KINDS)
    if not kind:
        return 0
    try:
        master = run_intake(folder, event, kind, dry_run=dry_run,
                            vendors=None, source=None)
    except IntakeError as exc:
        _alert(str(exc))
        return 1
    if meta["photographer"]:
        # the photographer is known from the files even when no vendor email is in hand
        try:
            annotate(master, vendors=[{"role": "Photography", "name": meta["photographer"]}],
                     dry_run=dry_run)
        except IntakeError:
            pass
    _notify(f"{master.name} / {kind} is on The Crate.")
    subprocess.run(["open", str(master)], capture_output=True)
    return 0


# ---- CLI --------------------------------------------------------------------

def _event_from_args(args, info=None):
    if args.pick is not None:
        if not info or not info["candidates"]:
            raise IntakeError("No candidates to pick from")
        ev = info["candidates"][args.pick - 1]
    else:
        if not (args.date and args.couple and args.venue):
            raise IntakeError("Give --pick N, or --date, --couple and --venue")
        ev = {"date": datetime.strptime(args.date, "%Y-%m-%d").date(), "couple": args.couple,
              "client": args.client or args.couple, "venue": args.venue, "dj": args.dj or "TBA"}
    if args.venue and args.pick is not None:
        ev = dict(ev, venue=args.venue)
    if args.dj and args.pick is not None:
        ev = dict(ev, dj=args.dj)
    return ev


def _json_default(o):
    return o.isoformat() if isinstance(o, date) else str(o)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("identify", help="metadata and Gig DB candidates as JSON")
    p.add_argument("folder")

    p = sub.add_parser("run", help="rename, write the text file, move to The Crate")
    p.add_argument("folder")
    p.add_argument("--pick", type=int, help="candidate number from identify (1-based)")
    p.add_argument("--date"); p.add_argument("--couple"); p.add_argument("--client")
    p.add_argument("--venue"); p.add_argument("--dj")
    p.add_argument("--kind", default="Full Gallery", help="subfolder name: Full Gallery, Sneak Peeks, Video")
    p.add_argument("--vendors", help="JSON list of vendors")
    p.add_argument("--source", help="text file with the vendor email")
    p.add_argument("--archive-root", default=str(ARCHIVE_ROOT))
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("adopt", help="restructure a wedding folder already on the drive")
    p.add_argument("folder")
    p.add_argument("--date", required=True); p.add_argument("--couple", required=True); p.add_argument("--client")
    p.add_argument("--venue", required=True); p.add_argument("--dj")
    p.add_argument("--kind", default="Full Gallery")
    p.add_argument("--vendors"); p.add_argument("--source")
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("annotate", help="add vendors, an email or a post link to a master folder")
    p.add_argument("master")
    p.add_argument("--vendors"); p.add_argument("--source")
    p.add_argument("--post", action="append", default=[])
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("button", help="the Stream Deck path, with dialogs")
    p.add_argument("folder", nargs="?")
    p.add_argument("--dry-run", action="store_true")

    args = ap.parse_args(argv)
    try:
        if args.cmd == "identify":
            print(json.dumps(identify(args.folder), indent=1, default=_json_default, ensure_ascii=False))
        elif args.cmd == "run":
            info = identify(args.folder) if args.pick is not None else None
            event = _event_from_args(args, info)
            source = Path(args.source).read_text(encoding="utf-8") if args.source else None
            run_intake(args.folder, event, args.kind, archive_root=Path(args.archive_root),
                       vendors=load_vendors(args.vendors), source=source, dry_run=args.dry_run)
        elif args.cmd == "adopt":
            event = {"date": datetime.strptime(args.date, "%Y-%m-%d").date(), "couple": args.couple,
                     "client": args.client or args.couple, "venue": args.venue, "dj": args.dj or "TBA"}
            source = Path(args.source).read_text(encoding="utf-8") if args.source else None
            adopt_existing(args.folder, event, args.kind, vendors=load_vendors(args.vendors), source=source,
                           dry_run=args.dry_run)
        elif args.cmd == "annotate":
            source = Path(args.source).read_text(encoding="utf-8") if args.source else None
            annotate(args.master, vendors=load_vendors(args.vendors), source=source,
                     posts=args.post, dry_run=args.dry_run)
        elif args.cmd == "button":
            return button(args.folder, dry_run=args.dry_run)
    except IntakeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
