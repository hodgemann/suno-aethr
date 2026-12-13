"""Tests for wav_suno_match.py — stdlib unittest, no dependencies.

Run from this directory:  python3 -m unittest -v test_wav_suno_match

The module file name is not a valid import name, so it is loaded by path.
"""
import importlib.util
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SPEC = importlib.util.spec_from_file_location(
    "wav_suno_match", os.path.join(HERE, "wav_suno_match.py"))
M = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(M)

# Two songs, deliberately far apart in duration: the second one must not sit
# inside the +/-5s near tier of the first, or it becomes a competing candidate
# and the assertions below test the wrong thing.
SONGS = [
    {"id": "exact", "title": "Target Song", "url": "u",
     "created_at": "2025-06-01T00:00:00.000Z", "duration_seconds": 100.00,
     "is_remix": False},
    {"id": "other", "title": "Other Song", "url": "u",
     "created_at": "2025-06-01T00:00:00.000Z", "duration_seconds": 60.00,
     "is_remix": False},
]
TIERS = (0.5, 3.0, 5.0, 0.15)
IDX = M.build_catalog_index(SONGS)


def match(stem, dur, mtime="2025-06-01", short_tol=None):
    return M.match_file(stem, dur, *IDX, TIERS, mtime, short_tol)


def cand_ids(matches):
    """Songs listed as duration candidates. The title-only fallback lists a
    title hit with diff None — it is a "different recording" note, not a
    proposal, so it must not count here."""
    return [s["id"] for s, d in matches if d is not None]


class PhysicalRule(unittest.TestCase):
    """A WAV shorter than a published track by more than the measurement
    window cannot be a download of that track."""

    def test_short_file_is_not_the_track(self):
        # 0.6 s under a published 100.0 s song: outside the rounding window
        bucket, conf, matches, *_ = match("Target Song", 99.40)
        self.assertNotIn("exact", cand_ids(matches))
        self.assertNotIn(bucket, ("matched", "probable", "ambiguous", "near-miss"))
        self.assertEqual(bucket, "title-only")  # title matches, duration does not

    def test_within_window_still_matches(self):
        bucket, conf, matches, *_ = match("Target Song", 99.60)  # d = -0.40
        self.assertEqual((bucket, conf), ("matched", "matched-exact"))

    def test_longer_file_still_allowed(self):
        bucket, conf, matches, *_ = match("Target Song", 103.00)  # d = +3.00
        self.assertEqual((bucket, conf), ("matched", "matched-close"))

    def test_duration_only_short_file_not_proposed(self):
        bucket, conf, matches, *_ = match("Unrelated Title", 99.00)  # d = -1.00
        self.assertNotIn("exact", cand_ids(matches))
        self.assertNotEqual(conf, "probable-close")

    def test_renamed_download_regression(self):
        # exact duration, filename title matches nothing in the catalog
        bucket, conf, matches, *_ = match("Renamed Download", 100.00)
        self.assertEqual((bucket, conf), ("probable", "probable-renamed"))

    def test_rule_can_be_disabled(self):
        # --short-tol >= --dur-near disables the rule; the short song returns
        bucket, conf, matches, *_ = match("Target Song", 99.40, short_tol=1e9)
        self.assertIn("exact", cand_ids(matches))
        self.assertEqual((bucket, conf), ("matched", "matched-close"))

    def test_short_tol_is_configurable(self):
        # at a 3 s window the -1.0 s file is proposed again (the looser
        # variant the user may choose; --short-tol, not a code edit)
        bucket, conf, matches, *_ = match("Unrelated Title", 99.00, short_tol=3.0)
        self.assertIn("exact", cand_ids(matches))


# A file whose title corroborates one song must still surface a second song
# whose duration also fits — as a separate "alternates" channel, never merged
# into matches (that would turn a resolved row into an ambiguous tie).
ALT_SONGS = [
    {"id": "alpha", "title": "Alpha Song", "url": "u",
     "created_at": "2025-06-01T00:00:00.000Z", "duration_seconds": 100.00,
     "is_remix": False},
    {"id": "beta", "title": "Beta Song", "url": "u",
     "created_at": "2025-06-01T00:00:00.000Z", "duration_seconds": 100.30,
     "is_remix": False},
]
ALT_IDX = M.build_catalog_index(ALT_SONGS)


def alt_match(stem, dur, mtime="2025-06-01"):
    return M.match_file(stem, dur, *ALT_IDX, TIERS, mtime, None)


def alt_rec():
    """One keep-set record: title-corroborated for alpha, duration-compatible
    with beta, with a local copy (so it passes the relevance gate)."""
    return {
        "name": "Alpha Song.wav", "dest": "/tmp/Alpha Song.wav", "src": None,
        "size": 1, "mtime": "2025-06-01", "duration": 100.0,
        "confidence": "matched-exact", "mode": "matched", "notes": [],
        "evidence": "consistent", "confirmed": None,
        "candidates": [M.cand_view(ALT_SONGS[0], 0.0, "2025-06-01")],
        "alternates": [M.cand_view(ALT_SONGS[1], -0.3, "2025-06-01")],
    }


def alt_results(rec):
    results = {b: [] for b in ("matched", "probable", "near-miss", "ambiguous",
                               "near-duration", "title-only", "unmatched")}
    results["matched"].append(rec)
    return results


class DurationAlternates(unittest.TestCase):
    """P2-6: the title-corroborated branch returns early, so without an
    explicit alternates channel a file title-resolved to song A is never
    listed as a duration candidate for song B."""

    def test_corroborated_file_lists_the_other_song_as_alternate(self):
        bucket, conf, matches, _, alts = alt_match("Alpha Song", 100.00)
        self.assertEqual((bucket, conf), ("matched", "matched-exact"))
        self.assertEqual(cand_ids(matches), ["alpha"])
        self.assertEqual([s["id"] for s, _ in alts], ["beta"])
        self.assertAlmostEqual(alts[0][1], -0.30, places=6)

    def test_alternates_are_never_merged_into_matches(self):
        # merging them would make this an ambiguous tie instead of a match
        bucket, conf, matches, _, _ = alt_match("Alpha Song", 100.00)
        self.assertNotEqual(bucket, "ambiguous")
        self.assertEqual(len(matches), 1)

    def test_physical_rule_still_applies_to_alternates(self):
        # 99.20 is >0.5s shorter than beta (100.30): not beta's download
        _, _, _, _, alts = alt_match("Alpha Song", 99.20)
        self.assertNotIn("beta", [s["id"] for s, _ in alts])

    def test_plan_lists_alternates_without_proposing_them(self):
        by_song, no_source, no_reviewable = M.build_plan(
            alt_results(alt_rec()), ALT_SONGS, set())
        self.assertEqual(by_song["alpha"]["status"], "resolved")
        self.assertEqual([s["wav"] for s in by_song["alpha"]["sources"]],
                         ["Alpha Song.wav"])
        beta = by_song["beta"]
        self.assertEqual([s["wav"] for s in beta["sources"]], [])
        self.assertEqual([a["wav"] for a in beta["alternates"]],
                         ["Alpha Song.wav"])
        self.assertEqual(beta["status"], "decision")
        # surfaced, so it is neither "no candidate" nor "not reviewable"
        self.assertNotIn("beta", [s["id"] for s in no_source])
        self.assertNotIn("beta", [s["id"] for s in no_reviewable])

    def test_confirmed_alternate_becomes_a_real_source(self):
        rec = alt_rec()
        rec["confirmed"] = "beta"
        by_song, _, _ = M.build_plan(alt_results(rec), ALT_SONGS, set())
        self.assertEqual(by_song["beta"]["status"], "confirmed")
        self.assertEqual([s["wav"] for s in by_song["beta"]["sources"]],
                         ["Alpha Song.wav"])
        self.assertTrue(by_song["beta"]["sources"][0]["confirmed"])
        # the file is still proposed for the song its title corroborates
        self.assertEqual([s["wav"] for s in by_song["alpha"]["sources"]],
                         ["Alpha Song.wav"])
        self.assertFalse(by_song["alpha"]["sources"][0]["confirmed"])


class NoSourceLock(unittest.TestCase):
    """A user 'no local source' decision closes a song; it never returns as
    an open decision."""

    def setUp(self):
        self.results = {b: [] for b in ("matched", "probable", "near-miss",
                                        "ambiguous", "near-duration",
                                        "title-only", "unmatched")}
        song = dict(SONGS[0])
        self.results["ambiguous"].append({
            "name": "candidate.wav", "dest": "/tmp/candidate.wav", "src": None,
            "size": 1, "mtime": "2025-06-01", "duration": 100.0,
            "confidence": "ambiguous-duration", "mode": "ambiguous",
            "notes": [], "evidence": "consistent", "confirmed": None,
            "candidates": [M.cand_view(SONGS[0], 0.0, "2025-06-01")],
        })

    def test_decision_locks_the_song(self):
        by_song, _, _ = M.build_plan(self.results, SONGS, set())
        self.assertEqual(by_song["exact"]["status"], "decision")
        by_song, _, _ = M.build_plan(
            self.results, SONGS, set(),
            {"exact": {"date": "2026-12-11", "reason": "none of these"}})
        self.assertEqual(by_song["exact"]["status"], "no-source-decided")
        self.assertEqual(by_song["exact"]["no_source_decision"]["date"],
                         "2026-12-11")

    def test_lock_does_not_delete_another_songs_candidate(self):
        # cull is driven by the keep set, not by the lock: the file stays
        by_song, _, _ = M.build_plan(
            self.results, SONGS, set(),
            {"exact": {"date": "2026-12-11", "reason": "x"}})
        keep = {r["name"] for b in M.KEEP_BUCKETS for r in self.results[b]}
        self.assertIn("candidate.wav", keep)
        self.assertEqual(len(by_song["exact"]["sources"]), 1)


class CullSafety(unittest.TestCase):
    """cull_copy_dir must log what it removes and never touch the log."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.results = {b: [] for b in M.KEEP_BUCKETS}
        self.results["matched"].append({"name": "keep.wav"})

    def put(self, name, body="x"):
        with open(os.path.join(self.tmp, name), "w") as fh:
            fh.write(body)

    def test_dry_run_keeps_file_and_logs(self):
        self.put("gone.wav")
        self.put("keep.wav")
        n, _ = M.cull_copy_dir(self.results, self.tmp, no_cull=True)
        self.assertEqual(n, 1)
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "gone.wav")))
        with open(os.path.join(self.tmp, M.CULL_LOG_NAME)) as fh:
            log = fh.read()
        self.assertIn("gone.wav", log)
        self.assertIn("dry-run", log)

    def test_delete_and_log(self):
        self.put("gone.wav")
        self.put("keep.wav")
        n, _ = M.cull_copy_dir(self.results, self.tmp)
        self.assertEqual(n, 1)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "gone.wav")))
        with open(os.path.join(self.tmp, M.CULL_LOG_NAME)) as fh:
            self.assertIn("deleted", fh.read())

    def test_log_and_notes_survive_culling(self):
        # the log lives inside the copy dir: a second cull must not eat it,
        # and neither must a stray note file
        self.put("cull-log.tsv", "old\n")
        self.put("NOTES.md", "note\n")
        M.cull_copy_dir(self.results, self.tmp)
        with open(os.path.join(self.tmp, "cull-log.tsv")) as fh:
            self.assertEqual(fh.read(), "old\n")
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "NOTES.md")))


class ReviewPageDesign(unittest.TestCase):
    """The review page must not fake a decision, and must say what a pick is
    worth. The v5 page lost a decision this way: the best-evidence radio came
    pre-checked, so "a radio is selected" read as "my choice is recorded",
    while the choice lived only in that browser's localStorage and was
    unreadable from outside it."""

    def setUp(self):
        # one ambiguous song: a real decision card with one proposed candidate
        self.results = {b: [] for b in ("matched", "probable", "near-miss",
                                        "ambiguous", "near-duration",
                                        "title-only", "unmatched")}
        self.results["ambiguous"].append({
            "name": "candidate.wav", "dest": "/tmp/candidate.wav", "src": None,
            "size": 1, "mtime": "2025-06-01", "duration": 100.0,
            "confidence": "ambiguous-duration", "mode": "ambiguous",
            "notes": [], "evidence": "consistent", "confirmed": None,
            "candidates": [M.cand_view(SONGS[0], 0.0, "2025-06-01")],
        })

    def page(self):
        by_song, no_reviewable, no_source = M.build_plan(
            self.results, SONGS, set())
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "review-test.html")
            M.write_review_html(by_song, no_reviewable, no_source, out,
                                "review-test", "review-test.json")
            with open(out) as fh:
                return fh.read()

    def test_no_radio_is_preselected(self):
        page = self.page()
        self.assertNotIn(" checked", page)
        # the matcher's suggestion is labelled, not clicked for the reviewer
        self.assertIn("matcher's proposal", page)

    def test_radio_carries_its_filename(self):
        # picks are stored by filename: card numbers and candidate order move
        # when the page is regenerated, a stored index then selects another file
        self.assertIn('data-wav="candidate.wav"', self.page())

    def test_page_shows_the_pick_and_warns_it_is_browser_only(self):
        page = self.page()
        self.assertIn('data-pickline-idx=', page)
        self.assertIn('id="lockbar"', page)
        self.assertIn("saved in THIS BROWSER only", page)
        self.assertIn('id="jsr"', page)


if __name__ == "__main__":
    unittest.main()
