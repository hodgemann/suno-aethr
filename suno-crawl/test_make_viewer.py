"""Tests for make_viewer.py. No network, no audio files.

Run from this directory:  python3 -m unittest -v test_make_viewer
"""
import importlib.util
import json
import os
import re
import tempfile
import unittest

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


if __name__ == "__main__":
    unittest.main()
