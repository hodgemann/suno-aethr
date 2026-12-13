"""Tests for verify_harvest.py. No network.

Run from this directory:  python3 -m unittest -v test_verify_harvest
"""
import contextlib
import copy
import io
import json
import importlib.util
import os
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SPEC = importlib.util.spec_from_file_location(
    "verify_harvest", os.path.join(HERE, "verify_harvest.py"))
V = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(V)


def good():
    return {
        "format": V.crawl.FORMAT,
        "creator": {"handle": "example"},
        "crawl": {"complete": True, "stopped_reason": None, "song_count": 1,
                  "comment_failures": 0},
        "songs": [{
            "id": "s1", "title": "T", "handle": "Example", "lyrics": "la\nla",
            "art": {"cover_image_url": "https://cdn.example/a.jpeg",
                    "cover_image_large_url": None,
                    "cover_video_url": "https://cdn.example/a.mp4"},
            "stats": {"comment_count": 1}, "comments_total": 1,
            "comments": [{"id": "c1", "author_handle": "x", "created_at": "t",
                          "reply_count": 1,
                          "replies": [{"id": "r1", "author_handle": "example",
                                       "created_at": "t2"}]}],
        }],
    }


class CheckFile(unittest.TestCase):
    def test_good_harvest_passes(self):
        self.assertEqual(V.check_file(good()), [])

    def test_each_problem_is_reported(self):
        cases = {
            "crawl incomplete": lambda d: d["crawl"].update(
                complete=False, stopped_reason="page 2 failed"),
            "song_count": lambda d: d["crawl"].update(song_count=2),
            "duplicate id": lambda d: d["songs"].append(
                copy.deepcopy(d["songs"][0])),
            "not the creator's": lambda d: d["songs"][0].update(
                handle="other"),
            "is a video": lambda d: d["songs"][0]["art"].update(
                cover_image_url="https://cdn.example/v.mp4"),
            "Suno counts 2": lambda d: d["songs"][0].update(
                comments_total=2),
            "replies, Suno counts 2": lambda d: d["songs"][0]["comments"][0]
            .update(reply_count=2),
            "comments not fetched": lambda d: d["songs"][0].update(
                comments=None, comments_error="boom"),
            "lacks a timestamp": lambda d: d["songs"][0]["comments"][0]
            ["replies"][0].pop("created_at"),
        }
        for needle, breaker in cases.items():
            data = good()
            breaker(data)
            found = " | ".join(V.check_file(data))
            self.assertIn(needle, found, needle)

    def test_stale_card_count_is_a_note(self):
        data = good()
        data["songs"][0]["stats"]["comment_count"] = 2
        notes = []
        self.assertEqual(V.check_file(data, notes), [])
        self.assertIn("card counts 2", notes[0])

    def test_old_format_is_refused(self):
        data = good()
        data["format"] = 2
        self.assertIn("re-run", V.check_file(data)[0])


SID = "24ddf87c-0834-47c5-afbe-c2657ff10856"
OTHER = "a92e4d54-07a7-4d4b-b452-0ccf24d6a776"


def song_page(prompt, other_prompt="other song's lyrics", rows=""):
    """A page shaped like Suno's: an i18n "prompt" label, this song's
    record, then a "More by" song with its own prompt."""
    def record(sid, p):
        return ('{"id":"%s","entity_type":"song_schema","metadata":%s}'
                % (sid, json.dumps({"tags": "x", "prompt": p},
                                   ensure_ascii=False)))
    stream = ('0:{"song":{"prompt":"Prompt"}}\n1:' + record(SID, prompt)
              + "\n2:" + record(OTHER, other_prompt) + "\n" + rows)
    return ("<script>self.__next_f.push([1," + json.dumps(stream)
            + "])</script>")


class PageLyrics(unittest.TestCase):
    def test_exact_match(self):
        text = "[Verse]\nアーッハー\nAin't no \"road\""
        self.assertIsNone(V.page_lyrics_problem(text, song_page(text), SID))

    def test_other_songs_and_labels_are_not_this_song(self):
        page = song_page("mine", other_prompt="theirs")
        self.assertIn("has 4 characters",
                      V.page_lyrics_problem("theirs", page, SID))
        self.assertIn("has 4 characters",
                      V.page_lyrics_problem("Prompt", page, SID))

    def test_empty_lyrics_must_be_empty_on_the_page(self):
        self.assertIsNone(V.page_lyrics_problem("", song_page(""), SID))
        self.assertIn("13 characters",
                      V.page_lyrics_problem("", song_page("[Verse]\nhello"),
                                            SID))

    def test_long_lyrics_in_a_text_row(self):
        text = "[Verse]\n\u2019curly\u2019 アーッハー\n" * 40
        size = format(len(text.encode("utf-8")), "x")
        page = song_page("$ad", rows="ad:T" + size + "," + text + '3:{"x":1}')
        self.assertIsNone(V.page_lyrics_problem(text, page, SID))
        self.assertIn("characters", V.page_lyrics_problem(text + "more",
                                                          page, SID))

    def test_record_missing(self):
        self.assertIn("not found", V.page_lyrics_problem(
            "x", song_page("x"), "bbbbbbbb-2222-4222-8222-222222222222"))


class IsVideo(unittest.TestCase):
    def test_query_and_fragment(self):
        self.assertTrue(V.is_video("https://cdn.example/v.mp4?x=1"))
        self.assertTrue(V.is_video("https://cdn.example/v.mp4#t=1"))
        self.assertFalse(V.is_video("https://cdn.example/a.jpeg"))


class Security(unittest.TestCase):
    def test_live_check_keeps_the_id_in_one_path_segment(self):
        urls = []

        def fake(req, timeout=None):
            urls.append(req.full_url)
            raise OSError("offline")
        data = good()
        data["songs"][0]["id"] = "../../api/x?y#"
        with mock.patch.object(V.urllib.request, "urlopen", fake), \
                contextlib.redirect_stdout(io.StringIO()):
            problems = V.check_live(data)
        self.assertEqual(urls, ["https://suno.com/song/..%2F..%2Fapi%2Fx%3Fy%23"])
        self.assertEqual(len(problems), 1)


if __name__ == "__main__":
    unittest.main()
