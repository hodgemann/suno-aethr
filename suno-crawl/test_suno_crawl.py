"""Parser tests for suno_crawl.py. No network.

Run from this directory:  python3 -m unittest -v test_suno_crawl
"""
import contextlib
import importlib.util
import io
import json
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


FIX = os.path.join(HERE, "fixtures")
with open(os.path.join(FIX, "feed-items.json")) as _fh:
    REAL = json.load(_fh)["items"]
with open(os.path.join(FIX, "comments-response.json")) as _fh:
    REAL_COMMENTS = json.load(_fh)["response"]


class SongRecord(unittest.TestCase):
    """Real feed records from the @hodgemann catalog."""

    def test_lyrics_are_metadata_prompt_even_when_has_vocal_is_false(self):
        ci = REAL["lyrics_vocal_false"]
        rec = M.song_record(ci)
        self.assertIs(ci["metadata"]["has_vocal"], False)
        self.assertEqual(rec["lyrics"], ci["metadata"]["prompt"])
        self.assertIn("Get out. Get out.", rec["lyrics"])
        self.assertIs(rec["generation"]["has_vocal"], False)

    def test_longest_lyrics_are_whole(self):
        ci = REAL["longest_lyrics_cover"]
        rec = M.song_record(ci)
        self.assertEqual(len(rec["lyrics"]), len(ci["metadata"]["prompt"]))
        self.assertEqual(rec["generation"]["task"], ci["metadata"]["task"])

    def test_instrumental_tag_is_kept_as_written(self):
        rec = M.song_record(REAL["instrumental_tag_vocal_true"])
        self.assertEqual(rec["lyrics"].strip().lower(), "[instrumental]")

    def test_caption_is_not_lyrics(self):
        for ci in REAL.values():
            rec = M.song_record(ci)
            self.assertEqual(rec["caption"], ci.get("caption"))
            if ci.get("caption"):
                self.assertNotEqual(rec["caption"], rec["lyrics"])

    def test_edit_type_is_recorded(self):
        rec = M.song_record(REAL["edit_crop"])
        self.assertEqual(rec["generation"]["type"], "edit_crop")

    def test_empty_prompt_is_empty_lyrics(self):
        rec = M.song_record(REAL["empty_prompt"])
        self.assertFalse((rec["lyrics"] or "").strip())

    def test_style_and_card_tags_are_separate(self):
        ci = REAL["no_style_card_tags"]
        rec = M.song_record(ci)
        self.assertEqual(rec["display_tags"], ci.get("display_tags"))
        self.assertEqual(rec["generation"]["style"], ci["metadata"]["tags"])

    def test_art_never_mixes_still_and_video(self):
        for ci in REAL.values():
            art = M.song_record(ci)["art"]
            self.assertEqual(art["cover_image_url"], ci.get("image_url"))
            self.assertEqual(art["cover_image_large_url"],
                             ci.get("image_large_url"))
            self.assertEqual(art["cover_video_url"],
                             ci.get("video_cover_url"))
        self.assertTrue(M.song_record(REAL["video_cover"])
                        ["art"]["cover_video_url"])

    def test_no_invented_fields(self):
        rec = M.song_record(REAL["lyrics_vocal_false"])
        self.assertNotIn("description_prompt", rec["generation"])
        self.assertNotIn("lyrics_prompt", rec)


class Comments(unittest.TestCase):
    """The real comment response for 'Get Out! Get Out! [Extended Lyrics]'."""

    def fetch(self, responses):
        calls = []

        def fake(url):
            calls.append(url)
            return responses.pop(0)
        with mock.patch.object(M, "http_get", fake), \
                mock.patch.object(M, "pause"):
            return M.fetch_comments("clip"), calls

    def test_real_thread(self):
        (comments, total), calls = self.fetch(
            [json.loads(json.dumps(REAL_COMMENTS))])
        self.assertEqual(total, REAL_COMMENTS["total_count"])
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(comments), REAL_COMMENTS["total_count"])
        first = comments[1]
        self.assertEqual(first["author_handle"], "commenter1")
        self.assertEqual(first["created_at"], "2026-07-08T18:23:14.719Z")
        self.assertEqual(first["reply_count"], 1)
        reply = first["replies"][0]
        self.assertEqual(reply["author_handle"], "hodgemann")
        self.assertEqual(reply["author_name"], "Hodge Mann")
        self.assertEqual(reply["text"], "I've fallen, and I can't get up!")
        self.assertNotIn("replies", reply)
        self.assertTrue(any(c["track_timestamp"] is not None
                            for c in comments))

    def test_comment_pages_and_reply_pages_are_followed(self):
        c1 = {"id": "c1", "user_handle": "a", "created_at": "t",
              "num_replies": 3, "replies": [{"id": "r1"}]}
        responses = [
            {"results": [c1], "nextCursor": "n1"},
            {"replies": [{"id": "r1"}, {"id": "r2"}],
             "replyContinuationToken": "k1"},
            {"replies": [{"id": "r3"}]},
            {"results": [{"id": "c2", "user_handle": "b"}]},
        ]
        (comments, _), calls = self.fetch(responses)
        self.assertEqual([c["id"] for c in comments], ["c1", "c2"])
        self.assertEqual([r["id"] for r in comments[0]["replies"]],
                         ["r1", "r2", "r3"])
        self.assertIn("cursor=k1", calls[2])
        self.assertIn("cursor=n1", calls[3])


class Fixes(unittest.TestCase):
    def test_nil_source_id_is_none(self):
        ci = REAL["lyrics_vocal_false"]
        self.assertEqual(ci["metadata"].get("cover_clip_id", M.NIL_ID)[:8],
                         "00000000")
        rec = M.song_record(ci)
        self.assertIsNone(rec["generation"]["cover_clip_id"])
        self.assertEqual(M.clip_ref("abc"), "abc")

    def test_repeated_cursor_stops(self):
        page = {"results": [{"id": "c"}], "nextCursor": "same"}
        with mock.patch.object(M, "http_get", lambda url: page), \
                mock.patch.object(M, "pause"):
            with self.assertRaises(RuntimeError):
                M.fetch_comments("clip")
        c = {"id": "c", "num_replies": 5, "replies": []}
        rp = {"replies": [{"id": "r"}], "replyContinuationToken": "t"}
        with mock.patch.object(M, "http_get", lambda url: rp), \
                mock.patch.object(M, "pause"):
            with self.assertRaises(RuntimeError):
                M.fetch_replies(c)


class Pause(unittest.TestCase):
    def test_pause_varies_and_never_goes_under_the_minimum(self):
        waits = []
        with mock.patch.object(M.time, "sleep", waits.append):
            for _ in range(200):
                M.pause()
        self.assertGreaterEqual(min(waits), M.PAUSE_MIN)
        self.assertLessEqual(max(waits), M.PAUSE_MAX)
        self.assertGreater(len(set(waits)), 100)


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


class Security(unittest.TestCase):
    def test_output_name_taken_meanwhile_moves_on(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "suno-x.json")
            real = M.free_path
            calls = []

            def racing(path):
                got = real(path)
                if not calls:
                    open(got, "w").close()  # another run takes the name now
                calls.append(got)
                return got
            with mock.patch.object(M, "free_path", racing):
                fh, out = M.create_new(p)
            with fh:
                fh.write("new")
            self.assertEqual(out, os.path.join(d, "suno-x_2.json"))
            with open(p) as other:
                self.assertEqual(other.read(), "")

    def test_repeating_feed_cursor_stops_incomplete(self):
        calls = []

        def fake(body):
            calls.append(body.get("cursor"))
            if len(calls) > 5:
                raise AssertionError("still paging")
            return {"feed": {"items": [{"content_item": {
                "id": f"s{len(calls)}", "handle": "example"}}],
                "next_cursor": "same"}}
        with mock.patch.object(M, "http_json", fake), \
                mock.patch.object(M, "pause"), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            songs, pages, complete, why = M.harvest("example", "uid", 1, None)
        self.assertEqual((len(songs), pages, complete), (2, 2, False))
        self.assertIn("cursor repeated", why)

    def test_ids_stay_one_path_segment(self):
        urls = []
        with mock.patch.object(M, "http_get",
                               lambda u: urls.append(u) or {}), \
                mock.patch.object(M, "pause"):
            M.fetch_comments("../../api/x?y=1#")
            M.fetch_replies({"id": "../r?z", "num_replies": 1})
        self.assertEqual(urls[0], M.API + "/api/gen/..%2F..%2Fapi%2Fx%3Fy%3D1%23"
                         "/comments")
        self.assertTrue(urls[1].startswith(
            M.API + "/api/comment/..%2Fr%3Fz/replies?"))
        self.assertEqual(M.segment("plain-id_1.x"), "plain-id_1.x")


class HandleCheck(unittest.TestCase):
    def run_main(self, handle):
        sent = []
        with mock.patch.object(M, "fetch_profile",
                               lambda h: sent.append(h) or ""), \
                mock.patch.object(M.sys, "argv",
                                  ["suno_crawl.py", f"--handle={handle}"]), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            try:
                M.main()
            except SystemExit:
                pass
        return sent, err.getvalue()

    def test_illegal_handle_sends_nothing(self):
        for bad in ("foo/bar", "a b", "x?y", "a.b", "ab", "a" * 41, "",
                    "na\u00efve", "-dash", "../x"):
            sent, err = self.run_main(bad)
            self.assertEqual(sent, [], bad)
            self.assertIn("not a Suno handle", err)

    def test_real_handles_pass(self):
        for good in ("hodgemann", "Some_Artist42", "abc", "a" * 40):
            self.assertTrue(M.HANDLE_RE.fullmatch(good), good)

    def test_at_sign_is_accepted(self):
        sent, err = self.run_main("@example")
        self.assertEqual(sent, ["example"])
        self.assertNotIn("not a Suno handle", err)


if __name__ == "__main__":
    unittest.main()
