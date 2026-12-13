"""Parser tests for suno_crawl.py. No network.

Run from this directory:  python3 -m unittest -v test_suno_crawl
"""
import contextlib
import importlib.util
import io
import os
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SPEC = importlib.util.spec_from_file_location(
    "suno_crawl", os.path.join(HERE, "suno_crawl.py"))
M = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(M)

# The live profile page embeds JSON with escaped quotes. Song cards repeat
# the avatar. The banner is cover_photo_url on the profile record.
HTML = (
    r'\"user_id\":\"11111111-1111-4111-8111-111111111111\"'
    r'{\"handle\":\"other\",\"avatar_image_url\":\"https://cdn.example/other.jpeg\"}'
    r'{\"handle\":\"example\",\"display_name\":\"Example\",'
    r'\"avatar_image_url\":\"https://cdn.example/avatar.jpeg\",'
    r'\"cover_photo_url\":\"https://cdn.example/banner.webp\"}'
)


class ProfileImages(unittest.TestCase):
    def test_user_id_avatar_and_banner(self):
        self.assertEqual(M.user_id_from_html(HTML),
                         "11111111-1111-4111-8111-111111111111")
        avatar, banner = M.profile_images(HTML, "example")
        self.assertEqual(avatar, "https://cdn.example/avatar.jpeg")
        self.assertEqual(banner, "https://cdn.example/banner.webp")

    def test_other_handle_does_not_take_the_banner(self):
        avatar, banner = M.profile_images(HTML, "other")
        self.assertEqual(avatar, "https://cdn.example/other.jpeg")
        self.assertIsNone(banner)

    def test_missing_banner_keeps_the_avatar(self):
        html = r'\"handle\":\"example\",\"avatar_image_url\":\"https://cdn.example/a.jpeg\"'
        avatar, banner = M.profile_images(html, "example")
        self.assertEqual(avatar, "https://cdn.example/a.jpeg")
        self.assertIsNone(banner)

    def test_handle_match_is_case_insensitive(self):
        avatar, banner = M.profile_images(HTML, "Example")
        self.assertEqual(avatar, "https://cdn.example/avatar.jpeg")
        self.assertEqual(banner, "https://cdn.example/banner.webp")


class SongRecord(unittest.TestCase):
    ITEM = {"id": "s1", "title": "T", "handle": "example",
            "image_url": "https://cdn.example/s.jpeg",
            "image_large_url": "https://cdn.example/l.jpeg",
            "video_cover_url": "https://cdn.example/c.mp4",
            "video_url": "https://cdn.example/v.mp4",
            "display_tags": "pop",
            "media_urls": [{"url": "https://cdn.example/a.m4a"}],
            "play_count": 3,
            "metadata": {"prompt": "[Verse]\nline",
                         "gpt_description_prompt": "a sad piano song",
                         "tags": "sad piano, female vocal",
                         "negative_tags": "drums", "duration": 61.5}}

    def test_sections_and_labels(self):
        rec = M.song_record(self.ITEM)
        self.assertEqual(rec["lyrics"], "[Verse]\nline")
        self.assertEqual(rec["display_tags"], "pop")
        self.assertEqual(rec["generation"]["description_prompt"],
                         "a sad piano song")
        self.assertEqual(rec["generation"]["style"], "sad piano, female vocal")
        self.assertEqual(rec["generation"]["excluded_styles"], "drums")
        self.assertEqual(rec["art"], {
            "cover_image_url": "https://cdn.example/s.jpeg",
            "cover_image_large_url": "https://cdn.example/l.jpeg",
            "cover_video_url": "https://cdn.example/c.mp4"})
        self.assertEqual(rec["media"]["video_url"], "https://cdn.example/v.mp4")
        self.assertEqual(rec["media"]["audio_streams"],
                         ["https://cdn.example/a.m4a"])
        self.assertEqual(rec["stats"]["play_count"], 3)
        self.assertEqual(rec["duration_seconds"], 61.5)

    def test_missing_large_image_is_not_filled_from_small(self):
        item = dict(self.ITEM, image_large_url=None)
        self.assertIsNone(M.song_record(item)["art"]["cover_image_large_url"])


class Creator(unittest.TestCase):
    def test_wrong_creator(self):
        songs = [{"handle": "other"}, {"handle": "other2"}]
        self.assertEqual(M.wrong_creator(songs, "example"),
                         ["other", "other2"])
        self.assertEqual(M.wrong_creator(songs + [{"handle": "Example"}],
                                         "example"), [])
        self.assertEqual(M.wrong_creator([], "example"), [])


class Harvest(unittest.TestCase):
    def run_pages(self, pages, max_pages=None):
        calls = iter(pages)

        def fake(body):
            nxt = next(calls)
            if isinstance(nxt, Exception):
                raise nxt
            return nxt
        page = lambda n, cur: {"feed": {"items": [
            {"content_item": {"id": f"s{i}", "handle": "example"}}
            for i in range(n)], "next_cursor": cur}}
        pages[:] = [p if isinstance(p, Exception) else page(*p)
                    for p in pages]
        calls = iter(pages)
        with mock.patch.object(M, "http_json", fake), \
                mock.patch.object(M.time, "sleep"), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            return M.harvest("example", "uid", 2, max_pages)

    def test_whole_catalog_is_complete(self):
        songs, pages, complete, why = self.run_pages([(2, "c1"), (1, None)])
        self.assertEqual((len(songs), pages, complete, why), (3, 2, True, None))

    def test_failed_page_is_marked_incomplete(self):
        songs, pages, complete, why = self.run_pages(
            [(2, "c1"), OSError("boom")])
        self.assertEqual((len(songs), pages, complete), (2, 1, False))
        self.assertIn("page 2 failed", why)

    def test_max_pages_is_marked_incomplete(self):
        songs, pages, complete, why = self.run_pages(
            [(2, "c1"), (2, "c2")], max_pages=1)
        self.assertEqual((len(songs), complete, why),
                         (2, False, "--max-pages 1"))

    def test_max_pages_reaching_the_end_is_complete(self):
        _, _, complete, _ = self.run_pages([(2, None)], max_pages=1)
        self.assertTrue(complete)


class FreePath(unittest.TestCase):
    def test_never_overwrites(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "suno-x.json")
            self.assertEqual(M.free_path(p), p)
            open(p, "w").close()
            self.assertEqual(M.free_path(p), os.path.join(d, "suno-x_2.json"))
            open(os.path.join(d, "suno-x_2.json"), "w").close()
            self.assertEqual(M.free_path(p), os.path.join(d, "suno-x_3.json"))


if __name__ == "__main__":
    unittest.main()
