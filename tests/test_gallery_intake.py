#!/usr/bin/env python3
"""
Tests for gallery_intake: a photographer's download folder becomes an archive
folder on The Crate, with the wedding's text file inside it.

The pure pieces (which dates to ask the Gig DB about, ranking the answers,
the folder and text-file shapes, the second-delivery merge) are pinned here.
The file moves run on temp directories with the dataless check injected, so
nothing touches iCloud or the drive.
"""

import os
import tempfile
import unittest
from datetime import date
from pathlib import Path

import gallery_intake as gi


class CandidateDates(unittest.TestCase):
    def test_exif_year_first_then_neighbours_and_download_years(self):
        got = gi.candidate_dates("09-12", exif_year=2025, download_year=2026,
                                 today=date(2026, 12, 2))
        self.assertEqual(got[0], date(2025, 9, 12))
        self.assertIn(date(2026, 9, 12), got)
        self.assertIn(date(2024, 9, 12), got)
        self.assertEqual(len(got), len(set(got)), "no duplicates")

    def test_future_dates_are_dropped(self):
        got = gi.candidate_dates("09-12", exif_year=2026, download_year=2026,
                                 today=date(2026, 6, 1))
        self.assertNotIn(date(2026, 9, 12), got)
        self.assertNotIn(date(2027, 9, 12), got)
        self.assertIn(date(2025, 9, 12), got)

    def test_no_exif_year_still_tries_download_years(self):
        got = gi.candidate_dates("06-14", exif_year=None, download_year=2025,
                                 today=date(2025, 11, 29))
        self.assertEqual(got, [date(2025, 6, 14), date(2024, 6, 14)])


class Events(unittest.TestCase):
    RAW = {"event_date": "2026-09-12", "venue_name": "Swank Farm Barns",
           "client_name": "Amy Ferracane and Brad Dillard",
           "assigned_dj": "Paul Burchfield", "event_type": "Wedding"}

    def test_normalize_takes_first_names_and_dj_short_name(self):
        ev = gi.normalize_event(self.RAW)
        self.assertEqual(ev["date"], date(2026, 9, 12))
        self.assertEqual(ev["couple"], "Amy and Brad")
        self.assertEqual(ev["client"], "Amy Ferracane and Brad Dillard")
        self.assertEqual(ev["venue"], "Swank Farm Barns")
        self.assertEqual(ev["dj"], "Paul")

    def test_normalize_unescapes_html_and_keeps_unknown_dj_first_name(self):
        raw = dict(self.RAW, client_name="Symantha Pe&ntilde;a and Evan Perez",
                   assigned_dj="Alan Do")
        ev = gi.normalize_event(raw)
        self.assertEqual(ev["couple"], "Symantha and Evan")
        self.assertEqual(ev["dj"], "Alan")

    def test_unassigned_dj_is_tba(self):
        ev = gi.normalize_event(dict(self.RAW, assigned_dj="Unassigned"))
        self.assertEqual(ev["dj"], "TBA")

    def test_couple_short_single_name_and_ampersand(self):
        self.assertEqual(gi.couple_short("Jenny Eng & Josh Fong"), "Jenny and Josh")
        self.assertEqual(gi.couple_short("Acme Corp"), "Acme Corp")

    def test_fetch_events_asks_each_date_and_skips_setups(self):
        asked = []
        def fetch(d):
            asked.append(d)
            if d == date(2026, 9, 12):
                return [self.RAW, dict(self.RAW, event_type="Setup", venue_name="X")]
            return []
        events = gi.fetch_events([date(2025, 9, 12), date(2026, 9, 12)], fetch=fetch)
        self.assertEqual(asked, [date(2025, 9, 12), date(2026, 9, 12)])
        self.assertEqual([e["venue"] for e in events], ["Swank Farm Barns"])

    def test_rank_puts_folder_venue_match_first(self):
        events = [gi.normalize_event(dict(self.RAW, venue_name="Nestldown",
                                          client_name="Irene Kuang and Minh Tran")),
                  gi.normalize_event(self.RAW)]
        ranked = gi.rank_events(events, "Swank Farms")
        self.assertEqual(ranked[0]["venue"], "Swank Farm Barns")
        self.assertTrue(ranked[0]["venue_match"])
        self.assertFalse(ranked[1]["venue_match"])

    def test_rank_ignores_generic_folder_words(self):
        events = [gi.normalize_event(dict(self.RAW, venue_name="Kohl Mansion"))]
        ranked = gi.rank_events(events, "Kohl-Mansion-Wedding-2025 downloads")
        self.assertTrue(ranked[0]["venue_match"])
        ranked = gi.rank_events(events, "album-d440701452-downloads")
        self.assertFalse(ranked[0]["venue_match"])

    def test_rank_matches_couple_first_names_run_together_in_folder_name(self):
        """Pixieset-style downloads: 'lauradylansweddingsvendors-photo-download-1of1'."""
        events = [gi.normalize_event(dict(self.RAW, venue_name="Thomas Fogarty Winery",
                                          client_name="Suzanne Jenkins and Jack Xu")),
                  gi.normalize_event(dict(self.RAW, venue_name="San Francisco Zoo",
                                          client_name="Laura Goulet and Dylan DeBono"))]
        ranked = gi.rank_events(events, "lauradylansweddingsvendors-photo-download-1of1")
        self.assertEqual(ranked[0]["couple"], "Laura and Dylan")
        self.assertTrue(ranked[0]["venue_match"])
        self.assertFalse(ranked[1]["venue_match"])

    def test_rank_also_reads_venue_from_file_names(self):
        events = [gi.normalize_event(dict(self.RAW, venue_name="Kohl Mansion"))]
        ranked = gi.rank_events(events, "album-d440701452-downloads",
                                file_names=["Kohl-Mansion-Wedding-2025-1.jpg", "Kohl-Mansion-Wedding-2025-2.jpg"])
        self.assertTrue(ranked[0]["venue_match"])


class Naming(unittest.TestCase):
    def test_folder_name_shape(self):
        self.assertEqual(gi.folder_name(date(2026, 9, 12), "Amy and Brad", "Swank Farm Barns"),
                         "09-12-26 - Amy and Brad - Swank Farm Barns")

    def test_folder_name_strips_characters_finder_dislikes(self):
        self.assertEqual(gi.folder_name(date(2025, 6, 29), "Anna and Trent", "Flood Mansion / SF"),
                         "06-29-25 - Anna and Trent - Flood Mansion - SF")


class TextFile(unittest.TestCase):
    EVENT = {"date": date(2026, 9, 12), "couple": "Amy and Brad",
             "client": "Amy Ferracane and Brad Dillard", "venue": "Swank Farm Barns", "dj": "Paul"}
    VENDORS = [
        {"role": "Photography", "name": "Marcus Trawick", "instagram": "marcustrawickphoto",
         "website": "https://marcustrawick.com"},
        {"role": "Catering", "name": "Poetry in Motion Catering", "contact": "Karen Major"},
        {"role": "Venue", "name": "Swank Farms", "instagram": "swankfarms"},
    ]

    def test_render_has_header_vendors_tags_posts_source(self):
        text = gi.render_text(self.EVENT, self.VENDORS, source="Hi all, gallery link ...",
                              deliveries=["Full Gallery"])
        lines = text.splitlines()
        self.assertEqual(lines[0], "09-12-26 - Amy and Brad - Swank Farm Barns")
        self.assertIn("Amy Ferracane and Brad Dillard", text)
        self.assertIn("DJ: Paul", text)
        self.assertIn("Delivered: Full Gallery", text)
        self.assertIn("VENDORS", text)
        self.assertIn("Photography", text)
        self.assertIn("@marcustrawickphoto", text)
        self.assertIn("https://marcustrawick.com", text)
        self.assertIn("Poetry in Motion Catering (Karen Major)", text)
        self.assertIn("IG TAGS (copy/paste)\n@marcustrawickphoto @swankfarms", text)
        self.assertIn("POSTS\n", text)
        self.assertTrue(text.rstrip().endswith("SOURCE\nHi all, gallery link ..."))

    def test_render_without_vendors_or_source_omits_those_blocks(self):
        text = gi.render_text(self.EVENT, [], source=None, deliveries=["Sneak Peeks"])
        self.assertNotIn("VENDORS", text)
        self.assertNotIn("IG TAGS", text)
        self.assertNotIn("SOURCE", text)
        self.assertIn("POSTS", text)

    def test_update_keeps_posts_and_source_and_adds_delivery(self):
        first = gi.render_text(self.EVENT, self.VENDORS[:1], source="first email",
                               deliveries=["Sneak Peeks"])
        first = first.replace("POSTS\n", "POSTS\nhttps://www.instagram.com/p/abc/\n")
        second = gi.update_text(first, deliveries_add=["Full Gallery"],
                                vendors=self.VENDORS, source_add="second email")
        self.assertIn("Delivered: Sneak Peeks, Full Gallery", second)
        self.assertIn("https://www.instagram.com/p/abc/", second)
        self.assertIn("@marcustrawickphoto @swankfarms", second)
        self.assertIn("first email", second)
        self.assertIn("second email", second)
        self.assertEqual(second.count("SOURCE"), 1)

    def test_update_with_nothing_new_is_unchanged(self):
        first = gi.render_text(self.EVENT, self.VENDORS, source="e", deliveries=["Full Gallery"])
        self.assertEqual(gi.update_text(first), first)


class Dataless(unittest.TestCase):
    def test_lists_only_files_with_the_flag(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d, "a.jpg"), Path(d, "b.jpg")
            a.write_bytes(b"x"); b.write_bytes(b"y")
            flags = {str(a): 0x40000060, str(b): 0x40}
            got = gi.dataless_files(d, flags=lambda p: flags[str(p)])
            self.assertEqual(got, [a])

    def test_ensure_downloaded_asks_for_each_file_not_the_folder(self):
        """brctl download on a folder does nothing (checked 2026-12-02, 564 files sat
        dataless for minutes); per file, or a one-byte read, materializes it."""
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d, "a.jpg"), Path(d, "b.jpg")
            a.write_bytes(b"x"); b.write_bytes(b"y")
            state = {str(a): 0x40000060, str(b): 0x40000060}
            calls, reads = [], []
            def run(cmd, **kw):
                calls.append(cmd)
            def read_one(p):
                reads.append(p); state[str(p)] = 0x40
            ok = gi.ensure_downloaded(d, flags=lambda p: state[str(p)], run=run, read_one=read_one,
                                      sleep=lambda s: None, timeout=10)
            self.assertTrue(ok)
            self.assertEqual(sorted(reads), [a, b])
            self.assertEqual([c[:2] for c in calls], [["/usr/bin/brctl", "download"]] * 2)
            self.assertEqual(sorted(c[2] for c in calls), [str(a), str(b)])

    def test_ensure_downloaded_gives_up(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "a.jpg").write_bytes(b"x")
            clock = {"t": 0.0}
            def sleep(s): clock["t"] += s
            ok = gi.ensure_downloaded(d, flags=lambda p: 0x40000060, run=lambda *a, **k: None,
                                      read_one=lambda p: None, sleep=sleep, timeout=5, now=lambda: clock["t"])
            self.assertFalse(ok)


class Move(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.src = root / "Downloads" / "Swank Farms"
        self.src.mkdir(parents=True)
        for i in range(3):
            (self.src / f"p{i}.jpg").write_bytes(b"img" * (i + 1))
        (self.src / ".DS_Store").write_bytes(b"ds")
        self.archive = root / "Crate" / "pictures and videos"
        self.archive.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_move_creates_master_and_subfolder_and_removes_source(self):
        master = self.archive / "09-12-26 - Amy and Brad - Swank Farm Barns"
        dest = gi.move_delivery(self.src, master, "Full Gallery")
        self.assertEqual(dest, master / "Full Gallery")
        self.assertEqual(sorted(p.name for p in dest.iterdir() if not p.name.startswith(".")),
                         ["p0.jpg", "p1.jpg", "p2.jpg"])
        self.assertFalse(self.src.exists())

    def test_move_refuses_existing_subfolder(self):
        master = self.archive / "09-12-26 - Amy and Brad - Swank Farm Barns"
        (master / "Full Gallery").mkdir(parents=True)
        with self.assertRaises(gi.IntakeError):
            gi.move_delivery(self.src, master, "Full Gallery")
        self.assertTrue(self.src.exists())

    def test_move_keeps_source_when_copy_does_not_verify(self):
        master = self.archive / "x"
        with self.assertRaises(gi.IntakeError):
            gi.move_delivery(self.src, master, "Full Gallery",
                             verify=lambda a, b: False)
        self.assertTrue(self.src.exists())
        self.assertTrue((self.src / "p0.jpg").exists())

    def test_verify_copy_compares_names_and_sizes(self):
        other = Path(self.tmp.name) / "other"
        other.mkdir()
        for p in self.src.iterdir():
            (other / p.name).write_bytes(p.read_bytes())
        self.assertTrue(gi.verify_copy(self.src, other))
        (other / "p1.jpg").write_bytes(b"short")
        self.assertFalse(gi.verify_copy(self.src, other))

    def test_dry_run_moves_nothing(self):
        master = self.archive / "m"
        dest = gi.move_delivery(self.src, master, "Full Gallery", dry_run=True)
        self.assertEqual(dest, master / "Full Gallery")
        self.assertFalse(master.exists())
        self.assertTrue(self.src.exists())


class ExistingArchiveFolder(unittest.TestCase):
    """An old archive folder for the same wedding ('04-12-25 - Sarah and Connor',
    no venue, a freeform text file) must be reused, not duplicated."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.archive = Path(self.tmp.name) / "archive"
        self.old = self.archive / "04-12-25 - Sarah and Connor"
        self.old.mkdir(parents=True)
        (self.old / "04-12-25 - Sarah and Connor.txt").write_text("Sarah and Connor\nKohl\nFelipe\n", encoding="utf-8")
        (self.old / "IMG_1.jpg").write_bytes(b"old")
        self.src = Path(self.tmp.name) / "album-d440701452-downloads"
        self.src.mkdir()
        (self.src / "Kohl-Mansion-Wedding-2025-1.jpg").write_bytes(b"new")
        self.event = {"date": date(2025, 4, 12), "couple": "Sarah and Connor",
                      "client": "Sarah Smith and Connor Jones", "venue": "Kohl Mansion", "dj": "Felipe"}

    def tearDown(self):
        self.tmp.cleanup()

    def test_find_master_matches_date_and_couple_whatever_the_suffix(self):
        self.assertEqual(gi.find_master(self.archive, date(2025, 4, 12), "Sarah and Connor"), self.old)
        self.assertIsNone(gi.find_master(self.archive, date(2025, 4, 12), "Amy and Brad"))

    def test_run_intake_reuses_and_renames_the_old_folder(self):
        master = gi.run_intake(self.src, self.event, "Full Gallery", archive_root=self.archive,
                               downloader=lambda f, log=None: True, log=lambda s: None)
        self.assertEqual(master, self.archive / "04-12-25 - Sarah and Connor - Kohl Mansion")
        self.assertFalse(self.old.exists())
        self.assertTrue((master / "IMG_1.jpg").exists(), "old loose files stay where they were")
        self.assertTrue((master / "Full Gallery" / "Kohl-Mansion-Wedding-2025-1.jpg").exists())
        txt = (master / "04-12-25 - Sarah and Connor - Kohl Mansion.txt").read_text(encoding="utf-8")
        self.assertTrue(txt.startswith("04-12-25 - Sarah and Connor - Kohl Mansion\n"))
        self.assertIn("Delivered: Full Gallery", txt)
        self.assertIn("SOURCE\nSarah and Connor\nKohl\nFelipe", txt, "the old freeform file is kept as source")
        self.assertFalse((master / "04-12-25 - Sarah and Connor.txt").exists())

    def test_run_intake_source_already_inside_the_old_folder(self):
        """Paul dragged the download into the old archive folder himself."""
        nested = self.old / "album-d440701452-downloads"
        nested.mkdir()
        (nested / "Kohl-Mansion-Wedding-2025-9.jpg").write_bytes(b"nested")
        master = gi.run_intake(nested, self.event, "Full Gallery", archive_root=self.archive,
                               downloader=lambda f, log=None: True, log=lambda s: None)
        self.assertTrue((master / "Full Gallery" / "Kohl-Mansion-Wedding-2025-9.jpg").exists())
        self.assertFalse((master / "album-d440701452-downloads").exists())


class AdoptExisting(unittest.TestCase):
    """An old archive folder with loose photos, subfolders and a freeform text
    file is restructured in place: renamed, media moved into a kind subfolder,
    the old text kept as SOURCE."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.archive = Path(self.tmp.name) / "archive"
        self.old = self.archive / "04-05-25 - Sophia and Clay"
        (self.old / "Ceremony").mkdir(parents=True)
        (self.old / "Ceremony" / "c1.jpg").write_bytes(b"c")
        (self.old / "loose.jpg").write_bytes(b"l")
        (self.old / "04-05-25 - Sophia and Clay.txt").write_text("Sophia and Clay\nPaul\nPhoto: @someone\n", encoding="utf-8")
        (self.old / ".DS_Store").write_bytes(b"ds")
        self.event = {"date": date(2025, 4, 5), "couple": "Sophia and Clay",
                      "client": "Sophia A and Clay B", "venue": "St. Hilary", "dj": "Paul"}

    def tearDown(self):
        self.tmp.cleanup()

    def test_adopt_renames_moves_media_and_rewrites_text(self):
        master = gi.adopt_existing(self.old, self.event, "Full Gallery",
                                   vendors=[{"role": "Photography", "name": "@someone", "instagram": "someone"}],
                                   log=lambda s: None)
        self.assertEqual(master, self.archive / "04-05-25 - Sophia and Clay - St. Hilary")
        self.assertFalse(self.old.exists())
        self.assertTrue((master / "Full Gallery" / "Ceremony" / "c1.jpg").exists())
        self.assertTrue((master / "Full Gallery" / "loose.jpg").exists())
        self.assertFalse((master / "loose.jpg").exists())
        names = sorted(p.name for p in master.iterdir() if not p.name.startswith("."))
        self.assertEqual(names, ["04-05-25 - Sophia and Clay - St. Hilary.txt", "Full Gallery"])
        txt = (master / "04-05-25 - Sophia and Clay - St. Hilary.txt").read_text(encoding="utf-8")
        self.assertIn("Delivered: Full Gallery", txt)
        self.assertIn("@someone", txt)
        self.assertIn("SOURCE\nSophia and Clay\nPaul\nPhoto: @someone", txt)

    def test_adopt_refuses_when_kind_folder_exists(self):
        (self.old / "Full Gallery").mkdir()
        with self.assertRaises(gi.IntakeError):
            gi.adopt_existing(self.old, self.event, "Full Gallery", log=lambda s: None)

    def test_adopt_dry_run_changes_nothing(self):
        master = gi.adopt_existing(self.old, self.event, "Full Gallery", dry_run=True, log=lambda s: None)
        self.assertEqual(master.name, "04-05-25 - Sophia and Clay - St. Hilary")
        self.assertTrue(self.old.exists())
        self.assertTrue((self.old / "loose.jpg").exists())


class Guards(unittest.TestCase):
    def test_annotate_names_the_unmounted_drive(self):
        with self.assertRaises(gi.IntakeError) as cm:
            gi.annotate(Path("/Volumes/Nope/pictures and videos/06-14-25 - Katie and Alex - Kohl Mansion"),
                        vendors=[], log=lambda s: None)
        self.assertIn("not mounted", str(cm.exception))

    def test_archive_mounted_needs_the_folder(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(gi.archive_mounted(Path(d)))
            self.assertFalse(gi.archive_mounted(Path(d) / "nope"))

    def test_image_files_counts_media_only(self):
        with tempfile.TemporaryDirectory() as d:
            for n in ("a.jpg", "b.JPG", "c.mov", "d.txt", ".DS_Store"):
                Path(d, n).write_bytes(b"x")
            self.assertEqual(sorted(p.name for p in gi.image_files(d)), ["a.jpg", "b.JPG", "c.mov"])


if __name__ == "__main__":
    unittest.main()
