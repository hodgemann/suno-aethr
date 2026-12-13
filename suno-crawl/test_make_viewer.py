"""Tests for make_viewer.py. No network, no audio files.

Run from this directory:  python3 -m unittest -v test_make_viewer
"""
import contextlib
import importlib.util
import io
import json
import os
import re
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SPEC = importlib.util.spec_from_file_location(
    "make_viewer", os.path.join(HERE, "make_viewer.py"))
V = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(V)

SID = "3b62910e-5599-4702-84b2-1332dc0bfd4b"


class Matches(unittest.TestCase):
    def test_tsv_with_bare_names_ids_and_urls(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "m.tsv")
            with open(p, "w") as fh:
                fh.write("# comment\n\n"
                         f"Guilty Pleasures.wav\t{SID}\n"
                         f"/abs/Other Take.wav\thttps://suno.com/song/{SID}\n")
            m = V.read_matches(p, "/wavs/!Suno")
        self.assertEqual(m[SID], ["/wavs/!Suno/Guilty Pleasures.wav",
                                  "/abs/Other Take.wav"])

    def test_bare_name_needs_wav_dir(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "m.tsv")
            with open(p, "w") as fh:
                fh.write(f"a.wav\t{SID}\n")
            with self.assertRaises(SystemExit):
                V.read_matches(p, None)

    def test_link_is_relative_and_encoded(self):
        link = V.audio_link("/music/!New Songs/a+b #1.wav",
                            "/data/harvests")
        self.assertEqual(link, "../../music/%21New%20Songs/"
                               "a%2Bb%20%231.wav")


class Build(unittest.TestCase):
    def data(self):
        return {"format": V.crawl.FORMAT,
                "creator": {"handle": "example"},
                "crawl": {"complete": True},
                "songs": [{"id": SID, "title": "T",
                           "lyrics": "</script><script>alert(1)</script>",
                           "comments": [{"text": "<!-- x"}]}]}

    def test_data_cannot_close_the_script_tag(self):
        page, _ = V.build(self.data(), {}, "/tmp")
        block = re.search(r'<script type="application/json" id="data">'
                          r'(.*?)</script>', page, re.S).group(1)
        self.assertNotIn("<", block)
        self.assertEqual(json.loads(block)["songs"][0]["lyrics"],
                         "</script><script>alert(1)</script>")

    def test_audio_attached_and_unknown_ids_reported(self):
        other = "aaaaaaaa-1111-4111-8111-111111111111"
        page, unknown = V.build(
            self.data(), {SID: ["/w/a.wav"], other: ["/w/b.wav"]}, "/w")
        self.assertIn('"audio": [{"name": "a.wav", "src": "a.wav"}]', page)
        self.assertEqual(unknown, [other])

    def test_player_has_volume_starting_at_40_percent(self):
        page, _ = V.build(self.data(), {}, "/tmp")
        self.assertRegex(page, r'<input type="range" id="pVol" min="0" '
                               r'max="100" step="1" value="40"')
        self.assertIn('<span id="pVolN">40%</span>', page)
        self.assertIn("const VOL_DEFAULT = 0.4;", page)
        self.assertIn("A.volume = VOL_DEFAULT;", page)
        self.assertIn('id="pMute"', page)


class Security(unittest.TestCase):
    def test_harvest_text_is_never_read_as_a_marker(self):
        data = {"format": 3, "creator": {"handle": "__DATA__</title>"},
                "songs": [{"id": SID, "title": "__TITLE__"}]}
        page, _ = V.build(data, {}, "/tmp")
        title = page.split("<title>", 1)[1].split("</title>", 1)[0]
        self.assertEqual(title, "@__DATA__&lt;/title&gt; · song archive")
        self.assertEqual(page.count("<title>"), 1)
        script = page.split('id="data">', 1)[1].split("</script>", 1)[0]
        self.assertEqual(json.loads(script)["songs"][0]["title"], "__TITLE__")

    def test_song_with_null_id_still_builds(self):
        page, unknown = V.build({"creator": {}, "songs": [{"id": None}]},
                                {}, "/tmp")
        self.assertIn('"songs"', page)
        self.assertEqual(unknown, [])

    def test_page_name_taken_meanwhile_is_not_replaced(self):
        with tempfile.TemporaryDirectory() as d:
            harvest = os.path.join(d, "h.json")
            with open(harvest, "w") as fh:
                json.dump({"format": 3, "creator": {}, "songs": []}, fh)
            real = V.crawl.free_path

            def racing(path):
                got = real(path)
                if not os.path.exists(got) and got.endswith("h.html"):
                    open(got, "w").close()
                return got
            with mock.patch.object(V.crawl, "free_path", racing), \
                    mock.patch.object(V.sys, "argv", ["v", harvest]), \
                    contextlib.redirect_stdout(io.StringIO()):
                V.main()
            self.assertEqual(os.path.getsize(os.path.join(d, "h.html")), 0)
            self.assertTrue(os.path.getsize(os.path.join(d, "h_2.html")))


class Rebuild(unittest.TestCase):
    """A rebuild updates the page in use; other files are never replaced."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.harvest = os.path.join(self.d, "h.json")
        self.tsv = os.path.join(self.d, "m.tsv")
        with open(self.harvest, "w") as fh:
            json.dump({"format": 3, "creator": {"handle": "x"},
                       "songs": [{"id": SID, "title": "T"}]}, fh)

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, *extra):
        with mock.patch.object(V.sys, "argv", ["v", self.harvest, *extra]), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            V.main()
        return out.getvalue()

    def page(self, name="h.html"):
        with open(os.path.join(self.d, name), encoding="utf-8") as fh:
            return fh.read()

    def test_new_match_updates_the_same_page(self):
        self.make()
        self.assertNotIn("Take.wav", self.page())
        with open(self.tsv, "w") as fh:
            fh.write(f"Take.wav\t{SID}\n")
        out = self.make("--matches", self.tsv, "--wav-dir", self.d)
        self.assertIn("Take.wav", self.page())
        self.assertIn("1 playable", out)
        self.assertEqual(sorted(os.listdir(self.d)),
                         ["h.html", "h.json", "m.tsv"])

    def test_page_from_before_the_marker_is_rebuilt(self):
        old = V.TEMPLATE.replace(V.GENERATOR + "\n", "")
        with open(os.path.join(self.d, "h.html"), "w") as fh:
            fh.write(old.replace("__TITLE__", "@x · song archive"))
        self.make()
        self.assertIn(V.GENERATOR, self.page())
        self.assertFalse(os.path.exists(os.path.join(self.d, "h_2.html")))

    def test_other_file_at_the_path_is_kept(self):
        with open(os.path.join(self.d, "h.html"), "w") as fh:
            fh.write("<html>my own notes</html>")
        self.make()
        self.assertEqual(self.page(), "<html>my own notes</html>")
        self.assertIn(V.GENERATOR, self.page("h_2.html"))


if __name__ == "__main__":
    unittest.main()
