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
    """A FORMAT 2 song record, as suno_crawl.song_record writes it."""
    base = {"id": ID_A, "title": "Night Drive", "lyrics": LYRICS,
            "caption": "Thanks to everyone who helped.",
            "generation": {"style": "synthwave", "has_vocal": False},
            "art": {"cover_image_url": "https://cdn.example/image_a.jpeg",
                    "cover_image_large_url":
                        "https://cdn.example/image_large_a.jpeg",
                    "cover_video_url":
                        "https://cdn.example/video_cover_a.mp4"},
            "media": {"video_url": "https://cdn.example/a.mp4",
                      "audio_streams": []}}
    art = kw.pop("art", None)
    base.update(kw)
    if art is not None:
        base["art"] = {**base["art"], **art}
    return base


def harvest(*songs, **crawl):
    return {"format": 3, "creator": {"handle": "example"},
            "crawl": {"complete": True, "stopped_reason": None, **crawl},
            "songs": list(songs)}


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


class Fixes(unittest.TestCase):
    def test_duplicate_suno_id_stops(self):
        with self.assertRaises(SystemExit), \
                contextlib.redirect_stderr(io.StringIO()):
            M.match_song([song(), song(title="Other")], "x", ID_A)

    def test_only_web_links_are_fetched(self):
        boom = mock.Mock(side_effect=AssertionError("opened"))
        with mock.patch.object(M.urllib.request, "urlopen", boom):
            data, why = M.fetch_still("file:///etc/passwd")
        self.assertIsNone(data)
        self.assertIn("not a web link", why)
        boom.assert_not_called()

    def test_oversized_cover_is_not_read_whole(self):
        reads = []

        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, n=-1):
                reads.append(n)
                return b"\xff\xd8\xff" + b"x" * (n - 3)
        with mock.patch.object(M.urllib.request, "urlopen",
                               lambda *a, **k: Resp()):
            data, why = M.fetch_still("https://cdn.example/big.jpeg")
        self.assertIsNone(data)
        self.assertEqual(reads, [M.SITE_IMAGE_MAX + 1])
        self.assertIn("cover limit", why)


class Cover(unittest.TestCase):
    def test_still_image_is_used(self):
        self.assertEqual(M.still_cover_url(song()),
                         "https://cdn.example/image_large_a.jpeg")

    def test_base_image_when_no_large(self):
        s = song(art={"cover_image_large_url": None})
        self.assertEqual(M.still_cover_url(s),
                         "https://cdn.example/image_a.jpeg")

    def test_video_is_never_a_cover(self):
        s = song(art={"cover_image_large_url": "https://cdn.example/v.mp4?x=1",
                      "cover_image_url": None})
        self.assertIsNone(M.still_cover_url(s))
        s = song(art={"cover_image_large_url":
                      "https://cdn.example/video_cover_a.mp4",
                      "cover_image_url": None})
        self.assertIsNone(M.still_cover_url(s))
        self.assertIsNone(M.still_cover_url(
            song(art={"cover_image_large_url": None,
                      "cover_image_url": None})))

    def test_sniff(self):
        self.assertEqual(M.sniff_image(b"\xff\xd8\xff\xe0rest"), "image/jpeg")
        self.assertEqual(M.sniff_image(b"\x89PNG\r\n\x1a\nrest"), "image/png")
        self.assertEqual(M.sniff_image(b"RIFF\0\0\0\0WEBPVP8 "), "image/webp")
        self.assertIsNone(M.sniff_image(b"\0\0\0\x18ftypmp42"))


class Lyrics(unittest.TestCase):
    def test_lyrics_field_is_sent_as_is(self):
        self.assertEqual(M.song_lyrics(song())[0], LYRICS)
        one_line = "just one line"
        self.assertEqual(M.song_lyrics(song(lyrics=one_line))[0], one_line)

    def test_caption_is_never_lyrics(self):
        self.assertIsNone(M.song_lyrics(song(lyrics=""))[0])
        self.assertIsNone(M.song_lyrics(song(lyrics=None))[0])

    def test_scraper_record_round_trip(self):
        spec = importlib.util.spec_from_file_location(
            "suno_crawl", os.path.join(HERE, "..", "suno-crawl",
                                       "suno_crawl.py"))
        crawl = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(crawl)
        rec = crawl.song_record({
            "id": ID_A, "title": "Night Drive",
            "image_url": "https://cdn.example/s.jpeg",
            "image_large_url": "https://cdn.example/l.jpeg",
            "video_cover_url": "https://cdn.example/c.mp4",
            "caption": "a note", "metadata": {"prompt": LYRICS}})
        self.assertEqual(M.song_lyrics(rec)[0], LYRICS)
        self.assertEqual(M.still_cover_url(rec), "https://cdn.example/l.jpeg")
        self.assertEqual(crawl.FORMAT, M.HARVEST_FORMAT)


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
            json.dump(harvest(song()), fh)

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

    def test_old_harvest_is_not_read(self):
        with open(self.harvest, "w") as fh:
            json.dump({"songs": [{"id": ID_A, "title": "Night Drive",
                                  "lyrics_prompt": "old",
                                  "cover_url": "https://cdn.example/x.jpeg"}]},
                      fh)
        out = self.run_post(self.harvest)
        self.assertIn("older suno_crawl.py", out)
        self.assertIn("lyrics would not be sent", out)
        self.assertNotIn("would upload cover", out)

    def test_incomplete_harvest_is_reported(self):
        with open(self.harvest, "w") as fh:
            json.dump(harvest(song(), complete=False,
                              stopped_reason="page 3 failed"), fh)
        out = self.run_post(self.harvest)
        self.assertIn("incomplete catalog (page 3 failed)", out)
        self.assertIn("lyrics would be sent", out)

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

    def test_failed_track_insert_removes_the_release(self):
        sent, urlopen = self.fake()

        def failing(req, timeout=None):
            if req.full_url.endswith("/rest/v1/tracks"):
                sent.append((req.get_method(), req.full_url, req.data))
                raise M.urllib.error.HTTPError(
                    req.full_url, 400, "x", {}, io.BytesIO(b'{"m":"bad"}'))
            if req.get_method() == "DELETE":
                sent.append(("DELETE", req.full_url, None))
                return io.BytesIO(b"")
            return urlopen(req, timeout)
        with mock.patch.object(M.urllib.request, "urlopen", failing), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                M.cmd_post("tok", "uid", self.wav, M.clean_title(self.wav),
                           False, False, self.harvest)
        deletes = [u for m, u, _ in sent if m == "DELETE"]
        self.assertEqual(len(deletes), 1)
        self.assertIn("releases?id=eq.rel1", deletes[0])

    def test_refused_cover_falls_back_to_gradient(self):
        _, rows, out = self.post(refuse_image=True)
        self.assertIn("refused", out)
        self.assertNotIn("cover_image_url", rows["releases"])
        self.assertNotIn("cover_image_url", rows["tracks"])
        self.assertEqual(rows["tracks"]["lyrics"], LYRICS)


if __name__ == "__main__":
    unittest.main()
