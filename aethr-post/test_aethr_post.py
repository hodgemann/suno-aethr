"""Harvest matching, cover, and lyrics tests for aethr_post.py. No network.

Run from this directory:  python3 -m unittest -v test_aethr_post
"""
import contextlib
import http.server
import importlib.util
import io
import json
import os
import tempfile
import threading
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

    def test_only_https_links_are_fetched(self):
        boom = mock.Mock(side_effect=AssertionError("opened"))
        with mock.patch.object(M.urllib.request, "urlopen", boom):
            for url in ("file:///etc/passwd", "ftp://cdn.example/a.jpeg",
                        "http://cdn.example/a.jpeg"):
                data, why = M.fetch_still(url)
                self.assertIsNone(data)
                self.assertIn("not an https link", why)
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
        self.assertNotIn(".mp4", out)  # temp dir names never hold "."

    def test_dry_run_mp3_names_and_types_the_object(self):
        p = os.path.join(self.tmp.name, "song.mp3")
        with open(p, "wb") as fh:
            fh.write(bytes.fromhex("fffb9000") + b"\0" * 413)
        out = io.StringIO()
        boom = mock.Mock(side_effect=AssertionError("network used"))
        with mock.patch.object(M.urllib.request, "urlopen", boom), \
                contextlib.redirect_stdout(out):
            M.cmd_post("tok", "uid", p, "song", False, True)
        boom.assert_not_called()
        text = out.getvalue()
        self.assertIn("mime=audio/mpeg", text)
        self.assertIn(".mp3", text)
        self.assertIn("duration=0:00", text)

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


class Attach(unittest.TestCase):
    """attach: cover and lyrics onto an existing track, nothing else."""

    setUp = DryRun.setUp
    tearDown = DryRun.tearDown

    TRACK = {"id": "trk1", "release_id": "rel1", "title": "Night Drive",
             "visibility": "private", "cover_image_url": None, "lyrics": None}

    def fake(self, track=None, extra=()):
        sent = []
        rows = [dict(self.TRACK if track is None else track), *extra]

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
            if req.get_method() == "GET" and "/rest/v1/tracks?" in url:
                return Resp(json.dumps(rows).encode())
            if url.startswith("https://cdn.example/"):
                return Resp(b"\xff\xd8\xff\xe0" + b"j" * 100)
            if url.endswith("/api/create-r2-upload"):
                return Resp(json.dumps({
                    "uploadUrl": "https://r2.example/put-image",
                    "publicUrl": "https://pub.example/image"}).encode())
            if url.startswith("https://r2.example/"):
                return Resp(b"")
            if req.get_method() == "PATCH" and "/rest/v1/tracks?" in url:
                return Resp(json.dumps(
                    [{**rows[0], **json.loads(body)}]).encode())
            if req.get_method() == "PATCH" and "/rest/v1/releases?" in url:
                return Resp(b'[{"id": "rel1"}]')
            raise AssertionError(f"unexpected {req.get_method()} {url}")
        return sent, urlopen

    def run_attach(self, ident="Night Drive", track=None, extra=(),
                   dry=False, suno_id=None):
        sent, urlopen = self.fake(track, extra)
        out = io.StringIO()
        with mock.patch.object(M.urllib.request, "urlopen", urlopen), \
                contextlib.redirect_stdout(out):
            M.cmd_attach("tok", "uid", ident, self.harvest, suno_id, dry)
        return sent, out.getvalue()

    def run_attach_die(self, ident, track=None, extra=()):
        sent, urlopen = self.fake(track, extra)
        err = io.StringIO()
        with mock.patch.object(M.urllib.request, "urlopen", urlopen), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit):
                M.cmd_attach("tok", "uid", ident, self.harvest)
        return sent, err.getvalue()

    def track_patch(self, sent):
        patches = [(u, json.loads(b)) for m, u, b in sent
                   if m == "PATCH" and "/rest/v1/tracks?" in u]
        self.assertEqual(len(patches), 1)
        return patches[0]

    def test_dry_run_only_reads_rows(self):
        sent, out = self.run_attach(dry=True)
        self.assertTrue(sent)
        self.assertTrue(all(m == "GET" and "/rest/v1/tracks?" in u
                            for m, u, _ in sent))
        self.assertIn("https://cdn.example/image_large_a.jpeg", out)
        self.assertIn("dry run", out)
        self.assertIn("lines", out)
        self.assertNotIn(".mp4", out)  # temp dir names never hold "."

    def test_lookup_by_id_and_case_insensitive_title(self):
        for ident in ("trk1", "night drive", "NIGHT DRIVE"):
            sent, out = self.run_attach(ident=ident, dry=True)
            self.assertIn("(trk1)", out)
            self.assertTrue(all(m == "GET" for m, _, _ in sent))

    def test_empty_track_patches_track_and_release(self):
        sent, out = self.run_attach()
        url, patch = self.track_patch(sent)
        self.assertIn("id=eq.trk1", url)
        self.assertIn("artist_id=eq.uid", url)
        self.assertEqual(patch, {"cover_image_url":
                                 "https://pub.example/image",
                                 "lyrics": LYRICS})
        rel = [(u, json.loads(b)) for m, u, b in sent
               if m == "PATCH" and "/rest/v1/releases?" in u]
        self.assertEqual(len(rel), 1)
        self.assertIn("id=eq.rel1", rel[0][0])
        self.assertIn("artist_id=eq.uid", rel[0][0])
        self.assertEqual(rel[0][1],
                         {"cover_image_url": "https://pub.example/image"})
        posts = [(u, json.loads(b)) for m, u, b in sent if m == "POST"]
        self.assertEqual(len(posts), 1)
        self.assertTrue(posts[0][0].endswith("/api/create-r2-upload"))
        self.assertEqual(posts[0][1]["kind"], "image")
        self.assertFalse(any(m == "DELETE" for m, _, _ in sent))
        self.assertFalse(any("mp4" in u for _, u, _ in sent))
        self.assertIn("track updated: trk1", out)

    def test_track_patch_carries_prefer_and_bearer(self):
        sent, urlopen = self.fake()
        seen = {}

        def watch(req, timeout=None):
            if req.get_method() == "PATCH" and "/rest/v1/tracks?" in req.full_url:
                seen.update(req.headers)
            return urlopen(req, timeout)
        with mock.patch.object(M.urllib.request, "urlopen", watch), \
                contextlib.redirect_stdout(io.StringIO()):
            M.cmd_attach("tok", "uid", "trk1", self.harvest)
        self.assertEqual(seen.get("Prefer"), "return=representation")
        self.assertEqual(seen.get("Authorization"), "Bearer tok")

    def test_different_lyrics_are_updated_with_line_counts(self):
        sent, out = self.run_attach(
            track={**self.TRACK, "lyrics": "one\ntwo"})
        _, patch = self.track_patch(sent)
        self.assertEqual(patch["lyrics"], LYRICS)
        self.assertIn(f"2 lines -> {len(LYRICS.splitlines())} lines", out)

    def test_equal_lyrics_are_not_sent(self):
        sent, out = self.run_attach(track={**self.TRACK, "lyrics": LYRICS})
        _, patch = self.track_patch(sent)
        self.assertEqual(set(patch), {"cover_image_url"})
        self.assertIn("lyrics: already set", out)

    def test_different_cover_is_replaced(self):
        sent, out = self.run_attach(
            track={**self.TRACK, "lyrics": LYRICS,
                   "cover_image_url": "https://old.example/c.jpeg"})
        _, patch = self.track_patch(sent)
        self.assertEqual(patch, {"cover_image_url":
                                 "https://pub.example/image"})
        self.assertIn("https://old.example/c.jpeg", out)
        self.assertIn("https://pub.example/image", out)

    def test_nothing_to_change_sends_no_patch(self):
        sent, out = self.run_attach(
            track={**self.TRACK, "lyrics": LYRICS,
                   "cover_image_url":
                       "https://cdn.example/image_large_a.jpeg"})
        self.assertTrue(all(m == "GET" for m, _, _ in sent))
        self.assertIn("nothing to change", out)
        self.assertIn("cover: already set", out)
        self.assertIn("lyrics: already set", out)

    def test_no_release_patch_without_release_id(self):
        sent, _ = self.run_attach(track={**self.TRACK, "release_id": None})
        self.track_patch(sent)
        self.assertFalse(any("/rest/v1/releases?" in u for _, u, _ in sent))

    def test_ambiguous_title_dies_listing_ids(self):
        sent, err = self.run_attach_die(
            "Night Drive", extra=[{**self.TRACK, "id": "trk2"}])
        self.assertIn("trk1", err)
        self.assertIn("trk2", err)
        self.assertTrue(all(m == "GET" for m, _, _ in sent))

    def test_unknown_track_dies(self):
        sent, err = self.run_attach_die("No Such Song")
        self.assertIn("no track matches", err)
        self.assertTrue(all(m == "GET" for m, _, _ in sent))

    def test_video_cover_and_caption_are_never_used(self):
        s = song(lyrics="", art={"cover_image_large_url": None,
                                 "cover_image_url": None})
        with open(self.harvest, "w") as fh:
            json.dump(harvest(s), fh)
        sent, out = self.run_attach()
        self.assertTrue(all(m == "GET" for m, _, _ in sent))
        self.assertIn("lyrics: not sent", out)
        self.assertIn("nothing to change", out)
        self.assertNotIn(s["caption"], out)
        self.assertNotIn(".mp4", out)  # temp dir names never hold "."

    def test_empty_patch_reply_dies(self):
        sent, urlopen = self.fake()

        def empty(req, timeout=None):
            if req.get_method() == "PATCH" and "/rest/v1/tracks?" in req.full_url:
                sent.append(("PATCH", req.full_url, req.data))
                return io.BytesIO(b"[]")
            return urlopen(req, timeout)
        err = io.StringIO()
        with mock.patch.object(M.urllib.request, "urlopen", empty), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit):
                M.cmd_attach("tok", "uid", "trk1", self.harvest)
        self.assertIn("track update returned nothing", err.getvalue())
        self.assertFalse(any("/rest/v1/releases?" in u for _, u, _ in sent))


def serve(handler):
    """A local HTTP server on a free port, in a thread."""
    srv = http.server.HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class Quiet(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass


class Arguments(unittest.TestCase):
    """Every word is checked before the credentials are read or sent."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cwd = os.getcwd()
        os.chdir(self.tmp.name)
        self.addCleanup(os.chdir, self.cwd)
        for name in ("a.wav", "b.wav"):
            open(name, "wb").close()

    def run_main(self, *argv):
        calls = []
        err = io.StringIO()
        with mock.patch.object(M, "read_config",
                               lambda: calls.append("config") or
                               {"artist_name": "x"}), \
                mock.patch.object(M, "login",
                                  lambda cfg: calls.append("login") or
                                  ("tok", "uid")), \
                mock.patch.object(M, "cmd_post",
                                  lambda *a: calls.append(("post", a))), \
                mock.patch.object(M, "cmd_attach",
                                  lambda *a: calls.append(("attach", a))), \
                mock.patch.object(M, "cmd_publish",
                                  lambda *a: calls.append(("publish", a))), \
                mock.patch.object(M.sys, "argv", ["aethr_post.py", *argv]), \
                contextlib.redirect_stderr(err):
            try:
                M.main()
            except SystemExit:
                calls.append("exit")
        return calls, err.getvalue()

    def test_misspelt_dry_run_stops_before_login(self):
        for typo in ("--dryrun", "--dry_run", "-n", "--Dry-run"):
            calls, err = self.run_main("post", "a.wav", typo)
            self.assertEqual(calls, ["exit"], typo)
            self.assertIn("unknown option", err)
            self.assertIn("nothing was sent", err)

    def test_several_files_are_each_posted(self):
        calls, _ = self.run_main("post", "a.wav", "b.wav", "--dry-run")
        self.assertEqual(calls, ["config", "login",
            ("post", ("tok", "uid", "a.wav", "a", False, True, None, None)),
            ("post", ("tok", "uid", "b.wav", "b", False, True, None, None))])

    def test_missing_file_stops_before_any_upload(self):
        calls, err = self.run_main("post", "a.wav", "gone.wav")
        self.assertEqual(calls, ["exit"])
        self.assertIn("gone.wav", err)

    def test_title_or_suno_id_with_several_files_stops(self):
        for opt in (("--title", "T"), ("--harvest", "h.json",
                                       "--suno-id", ID_A)):
            calls, err = self.run_main("post", "a.wav", "b.wav", *opt)
            self.assertEqual(calls, ["exit"], opt)
            self.assertIn("names one song", err)

    def test_several_tracks_are_each_published(self):
        calls, _ = self.run_main("publish", "My Song", "trk2")
        self.assertEqual(calls[2:], [("publish", ("tok", "uid", "My Song")),
                                     ("publish", ("tok", "uid", "trk2"))])

    def test_version(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            calls, _ = self.run_main("--version")
        self.assertEqual(calls, ["exit"])
        self.assertEqual(out.getvalue().strip(),
                         f"aethr_post.py {M.__version__}")

    def test_help_prints_usage_without_login(self):
        for flag in ("-h", "--help"):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                calls, err = self.run_main(flag)
            self.assertEqual(calls, ["exit"], flag)
            self.assertIn("usage: aethr_post.py", out.getvalue())
            self.assertEqual(err, "")

    def test_title_without_value_stops(self):
        calls, err = self.run_main("post", "a.wav", "--title")
        self.assertEqual(calls, ["exit"])
        self.assertIn("--title needs a value", err)

    def test_bad_command_and_extra_words_do_not_log_in(self):
        for argv in (("bogus",), ("list", "x"), ("publish",),
                     ("publish", "--now", "x")):
            calls, _ = self.run_main(*argv)
            self.assertEqual(calls, ["exit"], argv)

    def test_good_post_line(self):
        calls, _ = self.run_main("post", "a.wav", "--dry-run", "--title",
                                 "T", "--harvest", "h.json", "--suno-id",
                                 ID_A, "--publish")
        self.assertEqual(calls[:2], ["config", "login"])
        self.assertEqual(calls[2], ("post", ("tok", "uid", "a.wav", "T",
                                             True, True, "h.json", ID_A)))

    def test_attach_without_harvest_stops(self):
        calls, err = self.run_main("attach", "trk1")
        self.assertEqual(calls, ["exit"])
        self.assertIn("attach needs --harvest", err)

    def test_attach_unknown_option_stops_before_login(self):
        for opt in ("--replace", "--publish", "--title", "--dryrun"):
            calls, err = self.run_main("attach", "trk1", "--harvest",
                                       "h.json", opt)
            self.assertEqual(calls, ["exit"], opt)
            self.assertIn("unknown option", err)
            self.assertIn("nothing was sent", err)

    def test_attach_missing_value_and_extra_words_stop(self):
        for argv in (("attach",),
                     ("attach", "--harvest", "h.json"),
                     ("attach", "trk1", "--harvest"),
                     ("attach", "trk1", "trk2", "--harvest", "h.json",
                      "--suno-id", ID_A),
                     ("attach", "trk1", "--harvest", "h.json", "--suno-id")):
            calls, _ = self.run_main(*argv)
            self.assertEqual(calls, ["exit"], argv)

    def test_good_attach_line(self):
        calls, _ = self.run_main("attach", "My Song", "--harvest", "h.json",
                                 "--suno-id", ID_A, "--dry-run")
        self.assertEqual(calls[:2], ["config", "login"])
        self.assertEqual(calls[2], ("attach", ("tok", "uid", "My Song",
                                               "h.json", ID_A, True)))

    def test_several_tracks_are_each_attached(self):
        calls, _ = self.run_main("attach", "One", "Two", "--harvest", "h.json")
        self.assertEqual(calls[2:], [
            ("attach", ("tok", "uid", "One", "h.json", None, False)),
            ("attach", ("tok", "uid", "Two", "h.json", None, False))])


class Redirects(unittest.TestCase):
    def setUp(self):
        self.got = got = {}

        class Other(Quiet):
            def do_GET(self):
                got["auth"] = self.headers.get("Authorization")
                got["apikey"] = self.headers.get("apikey")
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"[]")
        self.other = serve(Other)
        target = self.target = {}

        class Site(Other):
            def do_GET(self):
                if self.path == "/landing":
                    return Other.do_GET(self)
                self.send_response(302)
                self.send_header("Location", target["url"])
                self.end_headers()
        self.site = serve(Site)

    def tearDown(self):
        for srv in (self.site, self.other):
            srv.shutdown()
            srv.server_close()

    def test_token_is_not_sent_to_another_host(self):
        self.target["url"] = f"http://127.0.0.1:{self.other.server_port}/x"
        M.http("GET", f"http://localhost:{self.site.server_port}/rest",
               headers=M.bearer("SECRET-TOKEN"))
        self.assertEqual(self.got, {"auth": None, "apikey": None})

    def test_token_stays_on_the_same_origin(self):
        self.target["url"] = "/landing"
        M.http("GET", f"http://127.0.0.1:{self.site.server_port}/rest",
               headers=M.bearer("SECRET-TOKEN"))
        self.assertEqual(self.got["auth"], "Bearer SECRET-TOKEN")
        self.assertEqual(self.got["apikey"], M.PUBLISHABLE)

    def test_https_never_redirects_to_another_scheme(self):
        req = M.urllib.request.Request("https://aethrmusik.com/api/x")
        req.add_header("Authorization", "Bearer SECRET-TOKEN")
        for url in ("http://aethrmusik.com/api/x", "ftp://example/x"):
            with self.assertRaises(M.urllib.error.HTTPError):
                M.SafeRedirect().redirect_request(
                    req, io.BytesIO(), 302, "Found", {}, url)


class Secrets(unittest.TestCase):
    def test_failed_login_never_prints_the_password(self):
        def refuse(req, timeout=None):
            raise M.urllib.error.HTTPError(
                req.full_url, 400, "x", {},
                io.BytesIO(b'{"error":"invalid_grant"}'))
        err = io.StringIO()
        with mock.patch.object(M.urllib.request, "urlopen", refuse), \
                contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit):
                M.login({"email": "e@example", "password": "PW-SECRET"})
        self.assertIn("400", err.getvalue())
        self.assertNotIn("PW-SECRET", err.getvalue())

    def test_login_without_access_token_prints_field_names_only(self):
        err = io.StringIO()
        with mock.patch.object(M, "http", lambda *a, **k: {
                "refresh_token": "RT-SECRET", "user": {}}), \
                contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit):
                M.login({"email": "e", "password": "p"})
        self.assertIn("refresh_token", err.getvalue())
        self.assertNotIn("RT-SECRET", err.getvalue())

    def test_credentials_readable_by_others_warns(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "credentials")
            with open(path, "w") as fh:
                fh.write("email=a\npassword=PW-SECRET\nartist_name=c\n")
            for mode, warns in ((0o644, True), (0o600, False)):
                os.chmod(path, mode)
                err = io.StringIO()
                with mock.patch.object(M.os.path, "expanduser",
                                       lambda _: path), \
                        contextlib.redirect_stderr(err):
                    cfg = M.read_config()
                self.assertEqual(cfg["artist_name"], "c")
                self.assertEqual("chmod 600" in err.getvalue(), warns)
                self.assertNotIn("PW-SECRET", err.getvalue())


class UploadUrls(unittest.TestCase):
    """An upload address that is not https is never used."""

    setUp = DryRun.setUp
    tearDown = DryRun.tearDown

    def plain(self, req, timeout=None):
        self.sent.append(req.full_url)
        if req.full_url.endswith("create-r2-upload"):
            return io.BytesIO(json.dumps({
                "uploadUrl": "http://r2.example/put",
                "publicUrl": "https://pub.example/x"}).encode())
        raise AssertionError(f"unexpected {req.full_url}")

    def test_cover_is_not_put_over_http(self):
        self.sent = []
        with mock.patch.object(M.urllib.request, "urlopen", self.plain):
            url, why = M.upload_cover("tok", "uid", b"\xff\xd8\xffx",
                                      "image/jpeg")
        self.assertIsNone(url)
        self.assertIn("https", why)
        self.assertNotIn("http://r2.example/put", self.sent)
        # The signed upload address is never printed.
        self.assertNotIn("r2.example", why)
        self.assertIn("uploadUrl", why)

    def test_signed_upload_address_is_not_printed(self):
        def signed(req, timeout=None):
            return io.BytesIO(json.dumps({
                "uploadUrl": "https://r2.example/put?X-Amz-Signature=SIG",
                "publicUrl": "http://pub.example/x"}).encode())
        err = io.StringIO()
        with mock.patch.object(M.urllib.request, "urlopen", signed), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit):
                M.cmd_post("tok", "uid", self.wav, "T", False, False)
        self.assertNotIn("SIG", err.getvalue())
        self.assertIn("publicUrl", err.getvalue())


    def test_audio_is_not_put_over_http(self):
        self.sent = []
        with mock.patch.object(M.urllib.request, "urlopen", self.plain), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                M.cmd_post("tok", "uid", self.wav, "T", False, False)
        self.assertNotIn("http://r2.example/put", self.sent)



class Rows(unittest.TestCase):
    def test_repeated_pages_stop(self):
        page = [{"id": f"t{i}"} for i in range(1000)]
        calls = []

        def same(*a, **k):
            calls.append(1)
            if len(calls) > 5:
                raise AssertionError("still paging")
            return page
        with mock.patch.object(M, "http", same), \
                contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                M.fetch_all_rows("tok", "https://x/rest?a=1")
        self.assertEqual(len(calls), 2)

    def test_full_pages_are_all_read(self):
        pages = [[{"id": f"t{i}"} for i in range(n, n + 1000)]
                 for n in (0, 1000)] + [[{"id": "last"}]]
        with mock.patch.object(M, "http", lambda *a, **k: pages.pop(0)):
            rows = M.fetch_all_rows("tok", "https://x/rest?a=1")
        self.assertEqual(len(rows), 2001)


class AudioFormats(unittest.TestCase):
    """Synthetic files, one per format the site's upload map accepts."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, name, data):
        p = os.path.join(self.tmp.name, name)
        with open(p, "wb") as fh:
            fh.write(data)
        return p

    def mp3_frame(self):
        return bytes.fromhex("fffb9000") + b"\0" * 413

    def xing_frame(self, frames):
        body = bytearray(b"\0" * 413)
        body[32:36] = b"Xing"
        body[36:40] = (1).to_bytes(4, "big")
        body[40:44] = frames.to_bytes(4, "big")
        return bytes.fromhex("fffb9000") + bytes(body)

    def ogg_page(self, serial, seq, granule, packet, bos=False):
        hdr = (b"OggS" + bytes([0, 2 if bos else 0]) +
               granule.to_bytes(8, "little", signed=True) +
               serial.to_bytes(4, "little") + seq.to_bytes(4, "little") +
               b"\0\0\0\0" + bytes([1, len(packet)]))
        return hdr + packet

    def test_format_map(self):
        cases = {"a.mp3": ("audio/mpeg", "mp3"),
                 "a.wav": ("audio/wav", "wav"),
                 "a.WAVE": ("audio/wav", "wav"),
                 "a.m4a": ("audio/mp4", "m4a"),
                 "a.m4b": ("audio/mp4", "m4a"),
                 "a.mp4": ("audio/mp4", "m4a"),
                 "a.aac": ("audio/aac", "aac"),
                 "a.flac": ("audio/flac", "flac"),
                 "a.ogg": ("audio/ogg", "ogg"),
                 "a.oga": ("audio/ogg", "ogg"),
                 "a.opus": ("audio/ogg", "ogg")}
        for name, want in cases.items():
            self.assertEqual(M.audio_format(name), want, name)

    def test_unsupported_format_stops(self):
        for name in ("a.aiff", "a.webm", "a.txt", "a"):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                with self.assertRaises(SystemExit):
                    M.audio_format(name)
            self.assertIn("unsupported audio format", err.getvalue())
            self.assertIn("nothing was sent", err.getvalue())

    def test_unsupported_stops_before_login(self):
        p = self.put("a.xyz", b"data")
        calls = []
        err = io.StringIO()
        with mock.patch.object(M, "read_config",
                               lambda: calls.append("config")), \
                mock.patch.object(M, "login",
                                  lambda c: calls.append("login")), \
                mock.patch.object(M.sys, "argv",
                                  ["aethr_post.py", "post", p]), \
                contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit):
                M.main()
        self.assertEqual(calls, [])
        self.assertIn("unsupported audio format", err.getvalue())

    def test_wav_duration(self):
        p = os.path.join(self.tmp.name, "a.wav")
        with wave.open(p, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(8000)
            wf.writeframes(b"\0\0" * 8000)
        self.assertEqual(M.audio_duration(p, "audio/wav"), "0:01")

    def test_mp3_cbr_duration(self):
        p = self.put("a.mp3", self.mp3_frame() * 100)
        self.assertEqual(M.audio_duration(p, "audio/mpeg"), "0:02")

    def test_mp3_xing_frame_count_wins(self):
        p = self.put("a.mp3", self.xing_frame(200) + self.mp3_frame())
        self.assertEqual(M.audio_duration(p, "audio/mpeg"), "0:05")

    def test_mp3_id3v2_is_skipped(self):
        tag = b"ID3" + bytes([3, 0, 0, 0, 0, 0, 100]) + b"\0" * 100
        p = self.put("a.mp3", tag + self.mp3_frame() * 100)
        self.assertEqual(M.audio_duration(p, "audio/mpeg"), "0:02")

    def test_flac_duration(self):
        v = (44100 << 44) | (1 << 41) | (15 << 36) | 132300
        si = ((4096).to_bytes(2, "big") * 2 + b"\0" * 6 +
              v.to_bytes(8, "big") + b"\0" * 16)
        p = self.put("a.flac", b"fLaC" + bytes([0, 0, 0, 34]) + si)
        self.assertEqual(M.audio_duration(p, "audio/flac"), "0:03")

    def test_ogg_opus_duration(self):
        head = (b"OpusHead" + bytes([1, 2]) +
                (312).to_bytes(2, "little") +
                (48000).to_bytes(4, "little") + b"\0\0\0")
        data = (self.ogg_page(7, 0, 0, head, bos=True) +
                self.ogg_page(7, 1, 96312, b"\0" * 10))
        p = self.put("a.opus", data)
        self.assertEqual(M.audio_duration(p, "audio/ogg"), "0:02")

    def test_ogg_vorbis_duration(self):
        ident = b"\x01vorbis" + b"\0" * 4 + bytes([2]) + \
            (44100).to_bytes(4, "little") + b"\0" * 15
        data = (self.ogg_page(7, 0, 0, ident, bos=True) +
                self.ogg_page(7, 1, 88200, b"\0" * 10))
        p = self.put("a.ogg", data)
        self.assertEqual(M.audio_duration(p, "audio/ogg"), "0:02")

    def test_m4a_duration(self):
        mvhd = (b"\0" * 4 + (0).to_bytes(4, "big") * 2 +
                (1000).to_bytes(4, "big") + (2500).to_bytes(4, "big") +
                b"\0" * 80)
        mvhd_box = (8 + len(mvhd)).to_bytes(4, "big") + b"mvhd" + mvhd
        moov = (8 + len(mvhd_box)).to_bytes(4, "big") + b"moov" + mvhd_box
        ftyp = (24).to_bytes(4, "big") + b"ftyp" + b"M4A " + \
            (0).to_bytes(4, "big") + b"M4A mp42"
        p = self.put("a.m4a", ftyp + moov)
        self.assertEqual(M.audio_duration(p, "audio/mp4"), "0:02")

    def test_aac_duration(self):
        frame = bytes.fromhex("fff150800c9ffc") + b"\0" * 93
        p = self.put("a.aac", frame * 50)
        self.assertEqual(M.audio_duration(p, "audio/aac"), "0:01")

    def test_broken_file_stops_with_a_message(self):
        p = self.put("a.mp3", b"not audio at all")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit):
                M.audio_duration(p, "audio/mpeg")
        self.assertIn("cannot read duration", err.getvalue())
        self.assertIn("nothing was sent", err.getvalue())


if __name__ == "__main__":
    unittest.main()
