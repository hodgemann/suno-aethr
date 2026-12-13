"""Harvest matching, cover, and lyrics tests for aethr_post.py. No network.

Run from this directory:  python3 -m unittest -v test_aethr_post
"""
import contextlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
import wave
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SPEC = importlib.util.spec_from_file_location(
    "aethr_post", os.path.join(HERE, "aethr_post.py"))
M = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(M)

ID_A = "aaaaaaaa-1111-4111-8111-111111111111"
ID_B = "bbbbbbbb-2222-4222-8222-222222222222"
ID_C = "cccccccc-3333-4333-8333-333333333333"
LYRICS = "[Verse]\nNeon on the water\nWe were never here\n[Chorus]\nGlow"


def song(**kw):
    base = {"id": ID_A, "title": "Night Drive", "lyrics_prompt": LYRICS,
            "has_vocal": True,
            "cover_url": "https://cdn.example/image_large_a.jpeg",
            "cover_url_base": "https://cdn.example/image_a.jpeg",
            "video_cover_url": "https://cdn.example/video_cover_a.mp4",
            "video_url": "https://cdn.example/a.mp4"}
    base.update(kw)
    return base


class Matching(unittest.TestCase):
    def test_title_match_ignores_case_and_spacing(self):
        hit, how = M.match_song([song()], "night  drive ")
        self.assertEqual(hit["id"], ID_A)
        self.assertIn("title", how)

    def test_no_match(self):
        self.assertEqual(M.match_song([song()], "Other"), (None, None))

    def test_duplicate_title_needs_suno_id(self):
        songs = [song(), song(id=ID_B)]
        with self.assertRaises(SystemExit), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            M.match_song(songs, "Night Drive")
        self.assertIn(ID_B, err.getvalue())
        hit, _ = M.match_song(songs, "anything", ID_B)
        self.assertEqual(hit["id"], ID_B)

    def test_suno_id_from_url(self):
        hit, _ = M.match_song([song(), song(id=ID_B)], "x",
                              f"https://suno.com/song/{ID_B}")
        self.assertEqual(hit["id"], ID_B)

    def test_unknown_suno_id_stops(self):
        with self.assertRaises(SystemExit), \
                contextlib.redirect_stderr(io.StringIO()):
            M.match_song([song()], "Night Drive", ID_C)


class Cover(unittest.TestCase):
    def test_still_image_is_used(self):
        self.assertEqual(M.still_cover_url(song()),
                         "https://cdn.example/image_large_a.jpeg")

    def test_base_image_when_no_large(self):
        self.assertEqual(M.still_cover_url(song(cover_url=None)),
                         "https://cdn.example/image_a.jpeg")

    def test_video_is_never_a_cover(self):
        s = song(cover_url="https://cdn.example/v.mp4?x=1",
                 cover_url_base=None)
        self.assertIsNone(M.still_cover_url(s))
        s = song(cover_url="https://cdn.example/video_cover_a.mp4",
                 cover_url_base=None)
        self.assertIsNone(M.still_cover_url(s))
        self.assertIsNone(M.still_cover_url(
            song(cover_url=None, cover_url_base=None)))

    def test_sniff(self):
        self.assertEqual(M.sniff_image(b"\xff\xd8\xff\xe0rest"), "image/jpeg")
        self.assertEqual(M.sniff_image(b"\x89PNG\r\n\x1a\nrest"), "image/png")
        self.assertEqual(M.sniff_image(b"RIFF\0\0\0\0WEBPVP8 "), "image/webp")
        self.assertIsNone(M.sniff_image(b"\0\0\0\x18ftypmp42"))


class Lyrics(unittest.TestCase):
    def test_tagged_lyrics(self):
        text, _ = M.song_lyrics(song())
        self.assertEqual(text, LYRICS)

    def test_untagged_short_lines(self):
        text, _ = M.song_lyrics(song(lyrics_prompt="a\nb line\nc line\nd"))
        self.assertIsNotNone(text)

    def test_generation_prompt_is_not_lyrics(self):
        prompt = ("An upbeat synthwave track about driving at night, "
                  "female vocals, retro 80s drums and warm pads")
        self.assertIsNone(M.song_lyrics(song(lyrics_prompt=prompt))[0])

    def test_instrumental_prompt_is_not_lyrics(self):
        self.assertIsNone(M.song_lyrics(song(has_vocal=False))[0])

    def test_empty(self):
        self.assertIsNone(M.song_lyrics(song(lyrics_prompt=""))[0])
        self.assertIsNone(M.song_lyrics(song(lyrics_prompt=None))[0])


class DryRun(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.wav = os.path.join(self.tmp.name, "Night Drive ++.wav")
        with wave.open(self.wav, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(8000)
            wf.writeframes(b"\0\0" * 8000)
        self.harvest = os.path.join(self.tmp.name, "h.json")
        with open(self.harvest, "w") as fh:
            json.dump({"songs": [song()]}, fh)

    def tearDown(self):
        self.tmp.cleanup()

    def run_post(self, harvest, title=None):
        out = io.StringIO()
        boom = mock.Mock(side_effect=AssertionError("network used"))
        with mock.patch.object(M.urllib.request, "urlopen", boom), \
                contextlib.redirect_stdout(out):
            M.cmd_post("tok", "uid", self.wav,
                       title or M.clean_title(self.wav), False, True,
                       harvest)
        boom.assert_not_called()
        return out.getvalue()

    def test_dry_run_with_match_sends_nothing(self):
        out = self.run_post(self.harvest)
        self.assertIn(ID_A, out)
        self.assertIn("would upload cover "
                      "https://cdn.example/image_large_a.jpeg", out)
        self.assertIn("lyrics would be sent", out)
        self.assertNotIn("mp4", out)

    def test_dry_run_without_match(self):
        out = self.run_post(self.harvest, "Something Else")
        self.assertIn("suno match: none", out)
        self.assertIn("lyrics would not be sent", out)
        self.assertNotIn("would upload cover", out)

    def test_dry_run_without_harvest(self):
        out = self.run_post(None)
        self.assertNotIn("suno match", out)
        self.assertIn("nothing sent", out)


class LivePathPayloads(DryRun):
    """The real post path against a fake server: what would be sent."""

    def fake(self, refuse_image=False):
        sent = []

        class Resp(io.BytesIO):
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def urlopen(req, timeout=None):
            body = req.data
            sent.append((req.get_method(), req.full_url, body))
            url = req.full_url
            if url.startswith("https://cdn.example/"):
                return Resp(b"\xff\xd8\xff\xe0" + b"j" * 100)
            if url.endswith("/api/create-r2-upload"):
                kind = json.loads(body)["kind"]
                if kind == "image" and refuse_image:
                    raise M.urllib.error.HTTPError(
                        url, 422, "x", {}, io.BytesIO(b'{"error":"no"}'))
                return Resp(json.dumps({
                    "uploadUrl": f"https://r2.example/put-{kind}",
                    "publicUrl": f"https://pub.example/{kind}"}).encode())
            if url.startswith("https://r2.example/"):
                return Resp(b"")
            if url.endswith("/rest/v1/releases"):
                return Resp(b'[{"id": "rel1"}]')
            if url.endswith("/rest/v1/tracks"):
                return Resp(b'[{"id": "trk1"}]')
            raise AssertionError(f"unexpected {url}")
        return sent, urlopen

    def post(self, refuse_image=False):
        sent, urlopen = self.fake(refuse_image)
        out = io.StringIO()
        with mock.patch.object(M.urllib.request, "urlopen", urlopen), \
                contextlib.redirect_stdout(out):
            M.cmd_post("tok", "uid", self.wav, M.clean_title(self.wav),
                       False, False, self.harvest)
        rows = {u.rsplit("/", 1)[1]: json.loads(b) for m, u, b in sent
                if m == "POST" and "/rest/v1/" in u}
        return sent, rows, out.getvalue()

    def test_cover_and_lyrics_are_sent_the_site_way(self):
        sent, rows, out = self.post()
        image = [json.loads(b) for m, u, b in sent
                 if u.endswith("create-r2-upload")
                 and json.loads(b)["kind"] == "image"][0]
        self.assertEqual(image["folder"], "covers")
        self.assertEqual(image["contentType"], "image/jpeg")
        self.assertTrue(image["moderationImage"].startswith(
            "data:image/jpeg;base64,"))
        self.assertTrue(image["fileName"].startswith("uid/covers/"))
        self.assertEqual(rows["releases"]["cover_image_url"],
                         "https://pub.example/image")
        self.assertEqual(rows["tracks"]["cover_image_url"],
                         "https://pub.example/image")
        self.assertEqual(rows["tracks"]["lyrics"], LYRICS)
        self.assertNotIn("lyrics", rows["releases"])
        self.assertFalse(any("mp4" in u for _, u, _ in sent))

    def test_refused_cover_falls_back_to_gradient(self):
        _, rows, out = self.post(refuse_image=True)
        self.assertIn("refused", out)
        self.assertNotIn("cover_image_url", rows["releases"])
        self.assertNotIn("cover_image_url", rows["tracks"])
        self.assertEqual(rows["tracks"]["lyrics"], LYRICS)


if __name__ == "__main__":
    unittest.main()
