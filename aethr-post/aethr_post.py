#!/usr/bin/env python3
"""Post tracks to AethrMusik (https://aethrmusik.com).

Audio: mp3, wav/wave, m4a/m4b/mp4, aac, flac, ogg/oga/opus — the MIME types
the site's own upload map accepts. The uploaded object is named and typed
by the file's format, and the duration is read from the file itself.

Mirrors the site's own upload flow, extracted from the app bundle
(/assets/App-vULnTEaa.js) on 2026-12-10:

  1. Supabase password grant  -> access token + user id
  2. POST /api/create-r2-upload {fileName, contentType, size, kind:"audio"}
     -> {uploadUrl, publicUrl}; PUT the bytes to uploadUrl
  3. insert a private sentinel `releases` row (description
     "Uploaded for a radio show.")
  4. insert the `tracks` row pointing at the public audio URL
  5. with --publish, flip releases + tracks visibility to "public"

With --harvest (a suno_crawl.py JSON), the matching Suno song's still cover
is uploaded the way the site uploads a cover (checked against the bundle
/assets/App-D4O4OjNJ.js on 2026-12-13):
  POST /api/create-r2-upload {kind:"image", folder:"covers", fileName,
  contentType, size, moderationImage:<data URL>} -> {uploadUrl, publicUrl};
  PUT the bytes; store publicUrl as cover_image_url on the release and track.
The harvest's lyrics field goes in tracks.lyrics, the column the site's Edit Track form
writes (EditTrackModal-BFQoX-rj.js) and the track page shows.

`attach` adds that same cover and lyrics to a track already on the site
(uploaded without --harvest, or by the site itself): it PATCHes only the
changed cover_image_url / lyrics fields on the existing track, and the
release's cover_image_url when the cover changed. No audio is re-uploaded
and no rows are created.

Credentials live in ~/.config/aethrmusik/credentials (chmod 600, key=value):
    email=
    password=
    artist_name=

The password is never stored in this repository. Stdlib only. Usage:
    aethr_post.py list
    aethr_post.py post /path/to/track.wav... [--title T] [--publish]
                  [--dry-run] [--harvest suno.json [--suno-id ID]]
    aethr_post.py attach <id-or-title>... --harvest suno.json
                  [--suno-id ID] [--dry-run]
    aethr_post.py publish <id-or-title>...
    aethr_post.py --version
Several files or tracks are handled one after another. --title and
--suno-id name one song, so they go with a single file or track.
"""
import base64
import json
import os
import random
import re
import string
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import wave

SB = "https://vvklgktmdbyjkxhonniq.supabase.co"
SITE = "https://aethrmusik.com"
PUBLISHABLE = "sb_publishable_XbcuDczh4v7ZClT0fvz0xQ_JfrhC1rL"
SENTINEL = "Uploaded for a radio show."
__version__ = "0.8.1"
HARVEST_FORMAT = 3  # suno_crawl.py FORMAT
# The site refuses cover images over 10 MB (Fy in the app bundle).
SITE_IMAGE_MAX = 10 * 1024 * 1024
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
SUNO_ID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
VIDEO_EXTS = (".mp4", ".webm", ".mov", ".m4v", ".m3u8")
IMAGE_EXTS = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
GRADIENTS = [
    "linear-gradient(135deg, #1a0b2e 0%, #6b2d5c 50%, #c44569 100%)",
    "linear-gradient(135deg, #0f2027 0%, #203a43 50%, #2c5364 100%)",
    "linear-gradient(135deg, #232526 0%, #414345 50%, #6d7275 100%)",
    "linear-gradient(135deg, #1f1c2c 0%, #4a3f6b 50%, #928dab 100%)",
    "linear-gradient(135deg, #134e5e 0%, #2a7f8f 50%, #71b280 100%)",
]


def die(msg, code=1):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(code)


def origin(url):
    parts = urllib.parse.urlsplit(url)
    port = parts.port or {"http": 80, "https": 443}.get(parts.scheme)
    return parts.scheme, (parts.hostname or "").lower(), port


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    """urllib's redirects, with two changes. A redirect never leaves https
    (urllib alone follows https to http or ftp). A redirect to another
    origin drops the bearer token and the apikey header, which urllib
    alone copies to any host, as browsers do."""
    PRIVATE = ("authorization", "apikey")

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is None:
            return None
        if (urllib.parse.urlsplit(req.full_url).scheme == "https"
                and urllib.parse.urlsplit(newurl).scheme != "https"):
            raise urllib.error.HTTPError(
                req.full_url, code,
                f"{msg} - redirect from https to {newurl} refused",
                headers, fp)
        if origin(newurl) != origin(req.full_url):
            new.headers = {k: v for k, v in new.headers.items()
                           if k.lower() not in self.PRIVATE}
        return new


# Every urlopen in this program goes through SafeRedirect.
urllib.request.install_opener(urllib.request.build_opener(SafeRedirect))


def https_url(url):
    return isinstance(url, str) and url.lower().startswith("https://")


def read_config():
    path = os.path.expanduser("~/.config/aethrmusik/credentials")
    if not os.path.exists(path):
        die(f"no credentials file at {path}; see README.md")
    cfg = {}
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            cfg[key.strip()] = value.strip()
    if os.name == "posix" and os.stat(path).st_mode & 0o077:
        print(f"warning: {path} can be read by other users; "
              f"chmod 600 {path}", file=sys.stderr)
    if not cfg.get("email") or not cfg.get("password") or not cfg.get("artist_name"):
        die(f"{path} needs email, password, and artist_name")
    return cfg


def http(method, url, body=None, headers=None, on_error=None):
    """JSON request. On an HTTP error, run on_error() first, then exit."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("apikey", PUBLISHABLE)
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            detail = json.loads(raw)
        except ValueError:
            detail = raw.decode(errors="replace")
        if on_error:
            on_error()
        die(f"{method} {url} -> {exc.code}: {detail}")
    return json.loads(raw) if raw else None


def login(cfg):
    sess = http("POST", f"{SB}/auth/v1/token?grant_type=password",
                {"email": cfg["email"], "password": cfg["password"]},
                {"Content-Type": "application/json"})
    tok = sess.get("access_token")
    if not tok:
        # Name the fields only: the reply can hold a refresh token.
        fields = ", ".join(sorted(sess)) if isinstance(sess, dict) else sess
        die(f"login returned no access_token (fields: {fields or 'none'})")
    return tok, sess["user"]["id"]


def bearer(tok):
    return {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}


def clean_title(filename):
    base = os.path.basename(filename)
    base = os.path.splitext(base)[0]
    base = base.rstrip()
    while base.endswith("+"):
        base = base[:-1].rstrip()
    return base or "track"


def slugify(title):
    out = "".join(c if c.isalnum() else "-" for c in title.lower().strip())
    out = "-".join(p for p in out.split("-") if p).rstrip("-")
    return out


def suffix():
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=8))


# The site's own audio upload map (App-DT_O5O0W.js, read 2026-12-13): it
# accepts these MIME types and names the uploaded object after them. The
# endings come from the site's format table in the same bundle. aiff and
# webm are known to the site but are not in its upload map.
AUDIO_MIME = {
    "mp3": "audio/mpeg",
    "wav": "audio/wav", "wave": "audio/wav",
    "m4a": "audio/mp4", "m4b": "audio/mp4", "mp4": "audio/mp4",
    "aac": "audio/aac",
    "flac": "audio/flac",
    "ogg": "audio/ogg", "oga": "audio/ogg", "opus": "audio/ogg",
}
AUDIO_EXT = {"audio/mpeg": "mp3", "audio/wav": "wav", "audio/mp4": "m4a",
             "audio/aac": "aac", "audio/flac": "flac", "audio/ogg": "ogg"}


def audio_format(path):
    """(mime, object extension) for an audio file, by its ending."""
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    mime = AUDIO_MIME.get(ext)
    if not mime:
        die(f"unsupported audio format {ext or '(none)'!r}: {path}\n"
            "supported: " + ", ".join(sorted(AUDIO_MIME)) +
            "; nothing was sent")
    return mime, AUDIO_EXT[mime]


def mmss(seconds):
    secs = int(seconds)
    return f"{secs // 60}:{secs % 60:02d}"


def _wav_seconds(path):
    with wave.open(path, "rb") as wf:
        return wf.getnframes() / float(wf.getframerate())


def _id3v2_size(data):
    if data[:3] == b"ID3" and len(data) >= 10:
        return 10 + (((data[6] & 0x7F) << 21) | ((data[7] & 0x7F) << 14) |
                     ((data[8] & 0x7F) << 7) | (data[9] & 0x7F))
    return 0


_MP3_BR_V1_L3 = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192,
                 224, 256, 320)
_MP3_BR_V2_L3 = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128,
                 144, 160)
_MP3_SR = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000),
           0: (11025, 12000, 8000)}


def _mp3_seconds(path):
    with open(path, "rb") as fh:
        data = fh.read()
    start = _id3v2_size(data)
    end = len(data) - 128 if data[-128:-125] == b"TAG" else len(data)
    i = start
    while True:
        i = data.find(b"\xff", i, end)
        if i < 0 or i + 4 > end:
            raise ValueError("no MP3 frame found")
        h = data[i:i + 4]
        if (h[1] & 0xE0) != 0xE0:
            i += 1
            continue
        ver = (h[1] >> 3) & 3
        layer = (h[1] >> 1) & 3
        br_idx = (h[2] >> 4) & 0xF
        sr_idx = (h[2] >> 2) & 3
        if ver == 1 or layer != 1 or br_idx in (0, 15) or sr_idx == 3:
            i += 1
            continue
        rate = _MP3_SR[ver][sr_idx]
        bitrate = (_MP3_BR_V1_L3 if ver == 3 else _MP3_BR_V2_L3)[br_idx] * 1000
        spf = 1152 if ver == 3 else 576
        mono = (h[3] >> 6) == 3
        side = (17 if mono else 32) if ver == 3 else (9 if mono else 17)
        x = i + 4 + side
        if data[x:x + 4] in (b"Xing", b"Info"):
            flags = int.from_bytes(data[x + 4:x + 8], "big")
            if flags & 1:
                frames = int.from_bytes(data[x + 8:x + 12], "big")
                return frames * spf / rate
        v = i + 36
        if data[v:v + 4] == b"VBRI":
            frames = int.from_bytes(data[v + 10:v + 14], "big")
            return frames * spf / rate
        return (end - i) * 8 / bitrate


def _flac_seconds(path):
    with open(path, "rb") as fh:
        if fh.read(4) != b"fLaC":
            raise ValueError("not a FLAC file")
        while True:
            hdr = fh.read(4)
            if len(hdr) < 4:
                raise ValueError("no STREAMINFO block")
            length = int.from_bytes(hdr[1:4], "big")
            if hdr[0] & 0x7F == 0:
                si = fh.read(length)
                if len(si) < 18:
                    raise ValueError("short STREAMINFO")
                v = int.from_bytes(si[10:18], "big")
                rate = v >> 44
                if not rate:
                    raise ValueError("STREAMINFO has no sample rate")
                return (v & ((1 << 36) - 1)) / rate
            fh.seek(length, 1)
            if hdr[0] & 0x80:
                raise ValueError("no STREAMINFO block")


def _ogg_seconds(path):
    with open(path, "rb") as fh:
        head = fh.read(65536)
        if head[:4] != b"OggS" or len(head) < 27:
            raise ValueError("not an Ogg file")
        serial = int.from_bytes(head[14:18], "little")
        nseg = head[26]
        body_at = 27 + nseg
        body = head[body_at:body_at + sum(head[27:body_at])]
        if body[:8] == b"OpusHead":
            preskip = int.from_bytes(body[10:12], "little")
            rate = 48000
        elif body[:7] == b"\x01vorbis":
            preskip = 0
            rate = int.from_bytes(body[12:16], "little")
        else:
            raise ValueError("Ogg stream is not Opus or Vorbis")
        if not rate:
            raise ValueError("Ogg stream has no sample rate")
        fh.seek(0, 2)
        size = fh.tell()
        fh.seek(max(0, size - 65536))
        tail = fh.read()
        granule = None
        pos = 0
        while True:
            j = tail.find(b"OggS", pos)
            if j < 0 or j + 27 > len(tail):
                break
            if (tail[j + 4] == 0 and
                    int.from_bytes(tail[j + 14:j + 18], "little") == serial):
                g = int.from_bytes(tail[j + 6:j + 14], "little", signed=True)
                if g >= 0:
                    granule = g
            pos = j + 1
        if granule is None:
            raise ValueError("no Ogg page with a granule position")
        return max(0, granule - preskip) / rate


def _mp4_seconds(path):
    with open(path, "rb") as fh:
        def boxes(start, end):
            fh.seek(start)
            while fh.tell() + 8 <= end:
                pos = fh.tell()
                hdr = fh.read(8)
                size = int.from_bytes(hdr[:4], "big")
                typ = hdr[4:8]
                hlen = 8
                if size == 1:
                    size = int.from_bytes(fh.read(8), "big")
                    hlen = 16
                elif size == 0:
                    size = end - pos
                if size < hlen:
                    raise ValueError("bad MP4 box size")
                yield typ, pos + hlen, pos + size
                fh.seek(pos + size)

        for typ, s, e in boxes(0, os.path.getsize(path)):
            if typ == b"moov":
                for t2, s2, _ in boxes(s, e):
                    if t2 == b"mvhd":
                        fh.seek(s2)
                        ver = fh.read(1)[0]
                        fh.seek(s2 + (20 if ver == 1 else 12))
                        ts = int.from_bytes(fh.read(4), "big")
                        dur = int.from_bytes(fh.read(8 if ver == 1 else 4),
                                             "big")
                        if not ts:
                            raise ValueError("mvhd has no timescale")
                        return dur / ts
        raise ValueError("no moov/mvhd box")


_ADTS_RATES = (96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050,
               16000, 12000, 11025, 8000, 7350)


def _aac_seconds(path):
    with open(path, "rb") as fh:
        data = fh.read()
    i = _id3v2_size(data)
    samples = 0
    rate = None
    while i + 7 <= len(data):
        if data[i] != 0xFF or (data[i + 1] & 0xF6) != 0xF0:
            break
        sr_idx = (data[i + 2] >> 2) & 0xF
        if sr_idx >= len(_ADTS_RATES):
            raise ValueError("bad ADTS sample rate index")
        flen = ((data[i + 3] & 3) << 11) | (data[i + 4] << 3) | (data[i + 5] >> 5)
        if flen < 7:
            raise ValueError("bad ADTS frame length")
        rate = _ADTS_RATES[sr_idx]
        samples += 1024 * ((data[i + 6] & 3) + 1)
        i += flen
    if not samples:
        raise ValueError("no ADTS frames found")
    return samples / rate


def audio_duration(path, mime):
    """The file's own length as M:SS, read from its headers or frames."""
    parsers = {"audio/wav": _wav_seconds, "audio/mpeg": _mp3_seconds,
               "audio/mp4": _mp4_seconds, "audio/aac": _aac_seconds,
               "audio/flac": _flac_seconds, "audio/ogg": _ogg_seconds}
    try:
        secs = parsers[mime](path)
    except (ValueError, OSError, EOFError, wave.Error, IndexError) as exc:
        die(f"cannot read duration of {path}: {exc}; nothing was sent")
    return mmss(secs)


def fetch_all_rows(tok, url):
    """Read every row. Each request is one page; a full page means keep going."""
    rows = []
    seen = set()
    offset = 0
    page = 1000
    while True:
        chunk = http("GET", f"{url}&limit={page}&offset={offset}",
                     headers=bearer(tok)) or []
        ids = {row.get("id") for row in chunk}
        if chunk and ids <= seen:
            # The server sent the same rows again: stop rather than loop.
            die(f"the server repeated rows at offset {offset}; stopping")
        seen |= ids
        rows.extend(chunk)
        if len(chunk) < page:
            return rows
        offset += len(chunk)


def upload_reply(up):
    """What create-r2-upload answered, for an error message. The uploadUrl
    is a signed address anyone could write to, so only the keys are shown."""
    if not isinstance(up, dict):
        return repr(up)
    return "fields: " + (", ".join(sorted(up)) or "none")


def norm_title(title):
    return " ".join((title or "").split()).casefold()


def load_harvest(path):
    try:
        with open(path) as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        die(f"cannot read harvest {path}: {exc}")
    if not isinstance(data, dict) or not isinstance(data.get("songs"), list):
        die(f"{path} has no songs list; expected suno_crawl.py output")
    return data


def song_line(song):
    return (f"{song.get('id')}  {song.get('created_at') or '?'}  "
            f"{song.get('title')!r}")


def match_song(songs, title, suno_id=None):
    """The harvest song for this post, or None. Dies on an ambiguous title."""
    if suno_id:
        found = SUNO_ID_RE.search(suno_id)
        want = (found.group(0) if found else suno_id).lower()
        hits = [s for s in songs if str(s.get("id") or "").lower() == want]
        if not hits:
            die(f"Suno id {want} is not in the harvest")
        if len(hits) > 1:
            die(f"Suno id {want} appears {len(hits)} times in the harvest")
        return hits[0], f"Suno id {want}"
    hits = [s for s in songs if norm_title(s.get("title")) == norm_title(title)]
    if len(hits) > 1:
        die(f"{len(hits)} harvest songs are titled {title!r}; pick one with "
            "--suno-id:\n  " + "\n  ".join(song_line(s) for s in hits))
    if hits:
        return hits[0], f"title {title!r}"
    return None, None


def is_video_url(url):
    path = url.split("?", 1)[0].split("#", 1)[0].lower()
    return path.endswith(VIDEO_EXTS)


def still_cover_url(song):
    """The song's still image URL, large first. Never the cover video."""
    art = song.get("art") or {}
    video = art.get("cover_video_url")
    for key in ("cover_image_large_url", "cover_image_url"):
        url = art.get(key)
        if url and url != video and not is_video_url(url):
            return url
    return None


def song_lyrics(song):
    """(lyrics, reason). The harvest's lyrics field, sent as it is."""
    if not (song.get("lyrics") or "").strip():
        return None, "the matched song has no lyrics"
    return song["lyrics"], None


def sniff_image(data):
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def fetch_still(url):
    """(bytes, mime) for a still image, or (None, reason).

    Only https links are fetched: the image is posted publicly under the
    artist's name, so it must not come over plain http, where anyone on the
    way can swap it. Reading stops one byte past the site's cover limit, so
    an oversized file is refused without being downloaded.
    """
    if not https_url(url):
        return None, f"not an https link: {url}"
    req = urllib.request.Request(url)
    req.add_header("User-Agent", UA)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = resp.read(SITE_IMAGE_MAX + 1)
    except (urllib.error.URLError, OSError) as exc:
        return None, f"download failed: {exc}"
    if len(data) > SITE_IMAGE_MAX:
        return None, (f"the image is over {SITE_IMAGE_MAX} bytes, the "
                      "site's cover limit")
    mime = sniff_image(data)
    if not mime:
        return None, "the file is not a JPEG, PNG, or WebP still image"
    return data, mime


def upload_cover(tok, uid, data, mime):
    """Upload a cover by the site's image flow. (publicUrl, None) or
    (None, reason)."""
    obj = (f"{uid}/covers/{int(time.time() * 1000)}-{suffix()}."
           f"{IMAGE_EXTS[mime]}")
    moderation = f"data:{mime};base64,{base64.b64encode(data).decode()}"
    req = urllib.request.Request(
        f"{SITE}/api/create-r2-upload", method="POST",
        data=json.dumps({"kind": "image", "folder": "covers",
                         "fileName": obj, "contentType": mime,
                         "size": len(data),
                         "moderationImage": moderation}).encode())
    req.add_header("apikey", PUBLISHABLE)
    for key, value in bearer(tok).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            up = json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")
        if exc.code == 422:
            return None, f"the site refused the image: {body}"
        return None, f"create-r2-upload (image) -> {exc.code}: {body}"
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return None, f"create-r2-upload (image) failed: {exc}"
    if not https_url(up.get("uploadUrl")) or not https_url(up.get("publicUrl")):
        return None, ("create-r2-upload gave no https uploadUrl/publicUrl "
                      f"({upload_reply(up)})")
    put = urllib.request.Request(up["uploadUrl"], data=data, method="PUT")
    put.add_header("Content-Type", mime)
    try:
        with urllib.request.urlopen(put, timeout=120) as resp:
            if resp.status >= 300:
                return None, f"cover PUT -> {resp.status}"
    except urllib.error.HTTPError as exc:
        return None, (f"cover PUT -> {exc.code}: "
                      f"{exc.read().decode(errors='replace')}")
    except (urllib.error.URLError, OSError) as exc:
        return None, f"cover PUT failed: {exc}"
    return up["publicUrl"], None


def plan_extras(harvest, title, suno_id):
    """What the harvest adds to this post: (cover_url, lyrics). Prints why."""
    if harvest is None:
        return None, None
    data = load_harvest(harvest)
    if data.get("format") != HARVEST_FORMAT:
        print(f"harvest: {harvest} was written by an older suno_crawl.py; "
              "re-run it. gradient cover, no lyrics")
        return None, None
    songs = [s for s in data["songs"] if isinstance(s, dict)]
    print(f"harvest: {len(songs)} songs in {harvest}")
    crawl = data.get("crawl") or {}
    if crawl.get("complete") is False:
        print(f"harvest: incomplete catalog ({crawl.get('stopped_reason')})")
    song, how = match_song(songs, title, suno_id)
    if not song:
        print(f"suno match: none for title {title!r}; "
              "gradient cover, no lyrics")
        return None, None
    print(f"suno match: {song_line(song)} (by {how})")
    cover_url = still_cover_url(song)
    if cover_url:
        print(f"cover: {cover_url}")
    else:
        print("cover: the matched song has no still image; gradient cover")
    lyrics, why = song_lyrics(song)
    if lyrics:
        print(f"lyrics: sending {len(lyrics.splitlines())} lines")
    else:
        print(f"lyrics: not sent; {why}")
    return cover_url, lyrics


def cmd_list(tok, uid):
    rows = fetch_all_rows(
        tok, f"{SB}/rest/v1/tracks?artist_id=eq.{uid}"
             "&select=id,title,visibility,created_at,audio_url"
             "&order=created_at.desc")
    if not rows:
        print("no tracks for this account yet")
        return
    for row in rows:
        print(f"{row['created_at'][:10]}  {row['visibility']:<7}  "
              f"{row['title']}  {row['audio_url'] or ''}")


def cmd_post(tok, uid, path, title, publish, dry, harvest=None,
             suno_id=None):
    if not os.path.exists(path):
        die(f"no such file: {path}")
    mime, ext = audio_format(path)
    size = os.path.getsize(path)
    duration = audio_duration(path, mime)
    grad = random.choice(GRADIENTS)
    slug = f"{slugify(title) or 'track'}-{suffix()}"
    obj = f"{uid}/audio/{int(time.time() * 1000)}-{suffix()}.{ext}"

    print(f"title={title!r} duration={duration} slug={slug}")
    print(f"r2 object={obj} size={size} mime={mime}")
    cover_url, lyrics = plan_extras(harvest, title, suno_id)

    if dry:
        if cover_url:
            print(f"dry run: would upload cover {cover_url}")
        print(f"dry run: lyrics {'would' if lyrics else 'would not'} "
              "be sent")
        print("dry run: would upload, insert release+track"
              f"{', publish' if publish else ''}; nothing sent")
        return

    cover = None
    if cover_url:
        data, mime_or_why = fetch_still(cover_url)
        if data is None:
            print(f"cover: not used, {mime_or_why}; gradient cover")
        else:
            cover, why = upload_cover(tok, uid, data, mime_or_why)
            if cover:
                print(f"cover uploaded -> {cover}")
            else:
                print(f"cover: not used, {why}; gradient cover")

    up = http("POST", f"{SITE}/api/create-r2-upload",
              {"fileName": obj, "contentType": mime, "size": size,
               "kind": "audio"},
              headers=bearer(tok))
    if not https_url(up.get("uploadUrl")) or not https_url(up.get("publicUrl")):
        die("create-r2-upload gave no https uploadUrl/publicUrl "
            f"({upload_reply(up)})")
    with open(path, "rb") as fh:
        audio = fh.read()
    req = urllib.request.Request(up["uploadUrl"], data=audio, method="PUT")
    req.add_header("Content-Type", mime)
    try:
        with urllib.request.urlopen(req, timeout=600) as resp:
            if resp.status >= 300:
                die(f"upload PUT -> {resp.status}")
    except urllib.error.HTTPError as exc:
        die(f"upload PUT -> {exc.code}: {exc.read().decode(errors='replace')}")
    audio_url = up["publicUrl"]
    print(f"uploaded -> {audio_url}")

    rel = http("POST", f"{SB}/rest/v1/releases",
               {"artist_id": uid, "artist_name": ARTIST, "title": title,
                "release_type": "single", "cover_gradient": grad,
                **({"cover_image_url": cover} if cover else {}),
                "visibility": "private", "slug": slug,
                "description": SENTINEL},
               headers={**bearer(tok), "Prefer": "return=representation"})
    if not rel:
        die("release insert returned nothing")
    rel_id = rel[0]["id"]

    def remove_release():
        http("DELETE",
             f"{SB}/rest/v1/releases?id=eq.{rel_id}&artist_id=eq.{uid}",
             headers=bearer(tok))
        print("sentinel release removed", file=sys.stderr)

    trk = http("POST", f"{SB}/rest/v1/tracks",
               {"release_id": rel_id, "title": title, "slug": slug,
                "artist_id": uid, "artist_name": ARTIST,
                "cover_gradient": grad,
                **({"cover_image_url": cover} if cover else {}),
                **({"lyrics": lyrics} if lyrics else {}),
                "audio_url": audio_url,
                "streaming_audio_url": audio_url, "source_audio_url": audio_url,
                "source_audio_mime": mime, "transcoding_status": "ready",
                "duration": duration, "track_number": 1, "tags": [],
                "visibility": "private"},
               headers={**bearer(tok), "Prefer": "return=representation"},
               on_error=remove_release)
    if not trk:
        remove_release()
        die("track insert returned nothing")
    trk_id = trk[0]["id"]
    print(f"track inserted: {trk_id} (private)")

    if publish:
        for table, rid in (("releases", rel_id), ("tracks", trk_id)):
            http("PATCH", f"{SB}/rest/v1/{table}?id=eq.{rid}",
                 {"visibility": "public"}, headers=bearer(tok))
        print(f"published: {audio_url}")
    else:
        print("left private; re-run with --publish to make it public")


def cmd_private(tok, uid):
    rows = fetch_all_rows(
        tok, f"{SB}/rest/v1/tracks?artist_id=eq.{uid}"
             "&visibility=eq.private"
             "&select=id,title,created_at,release_id"
             "&order=created_at.desc")
    if not rows:
        print("no private tracks")
        return
    for row in rows:
        print(f"{row['created_at'][:10]}  {row['id']}  "
              f"release={row['release_id']}  {row['title']}")


def find_track(tok, uid, ident, select="id,release_id,title,visibility"):
    """The one track matching an id or an exact title (case-insensitive).
    Dies when none or more than one matches."""
    rows = fetch_all_rows(
        tok, f"{SB}/rest/v1/tracks?artist_id=eq.{uid}"
             f"&select={select}&order=created_at.desc")
    hits = [r for r in rows if r["id"] == ident
            or r["title"].lower() == ident.lower()]
    if not hits:
        die(f"no track matches {ident!r}; use `private` to list ids")
    if len(hits) > 1:
        die(f"ambiguous {ident!r}: " + ", ".join(h["id"] for h in hits))
    return hits[0]


def cmd_publish(tok, uid, ident):
    row = find_track(tok, uid, ident)
    http("PATCH", f"{SB}/rest/v1/tracks?id=eq.{row['id']}",
         {"visibility": "public"}, headers=bearer(tok))
    if row["release_id"]:
        http("PATCH", f"{SB}/rest/v1/releases?id=eq.{row['release_id']}",
             {"visibility": "public"}, headers=bearer(tok))
    print(f"published: {row['title']} ({row['id']})")


def cmd_attach(tok, uid, ident, harvest, suno_id=None, dry=False):
    """Add the matched Suno song's still cover and lyrics to an existing
    track. Only changed fields are PATCHed; no audio, no new rows."""
    row = find_track(tok, uid, ident,
                     select="id,release_id,title,visibility,"
                            "cover_image_url,lyrics")
    track_id = row["id"]
    print(f"track: {row['title']!r} ({track_id})")
    cover_url, lyrics = plan_extras(harvest, row["title"], suno_id)

    old_cover = row.get("cover_image_url")
    old_lyrics = row.get("lyrics") or ""
    cover_change = bool(cover_url) and cover_url != old_cover
    lyrics_change = bool(lyrics) and lyrics != old_lyrics
    if cover_url and not cover_change:
        print(f"cover: already set to {cover_url}")
    if lyrics and not lyrics_change:
        print(f"lyrics: already set ({len(lyrics.splitlines())} lines)")
    if lyrics_change:
        print(f"lyrics: {len(old_lyrics.splitlines())} lines -> "
              f"{len(lyrics.splitlines())} lines")

    if dry:
        if cover_change:
            print(f"dry run: cover {old_cover or '(none)'} -> "
                  f"uploaded copy of {cover_url}")
        if cover_change or lyrics_change:
            print("dry run: would PATCH the track"
                  + (", release cover"
                     if cover_change and row["release_id"] else "")
                  + "; nothing sent")
        else:
            print("dry run: nothing to change; nothing sent")
        return

    if not cover_change and not lyrics_change:
        print("nothing to change; no PATCH sent")
        return

    patch = {}
    if cover_change:
        data, mime_or_why = fetch_still(cover_url)
        if data is None:
            print(f"cover: not used, {mime_or_why}")
        else:
            cover, why = upload_cover(tok, uid, data, mime_or_why)
            if cover:
                print(f"cover: {old_cover or '(none)'} -> {cover}")
                patch["cover_image_url"] = cover
            else:
                print(f"cover: not used, {why}")
    if lyrics_change:
        patch["lyrics"] = lyrics
    if not patch:
        print("nothing to change; no PATCH sent")
        return
    updated = http(
        "PATCH", f"{SB}/rest/v1/tracks?id=eq.{track_id}&artist_id=eq.{uid}",
        patch, headers={**bearer(tok), "Prefer": "return=representation"})
    if not updated:
        die("track update returned nothing")
    print(f"track updated: {track_id} ({', '.join(sorted(patch))})")
    if "cover_image_url" in patch and row["release_id"]:
        http("PATCH",
             f"{SB}/rest/v1/releases?id=eq.{row['release_id']}"
             f"&artist_id=eq.{uid}",
             {"cover_image_url": patch["cover_image_url"]},
             headers=bearer(tok))
        print(f"release cover updated: {row['release_id']}")


ARTIST = ""
USAGE = ("usage: aethr_post.py --version | --help | list | private | "
         "publish <id-or-title>... | "
         "post <file>... [--title T] [--publish] [--dry-run] "
         "[--harvest suno.json [--suno-id ID]] | "
         "attach <id-or-title>... --harvest suno.json [--suno-id ID] "
         "[--dry-run]")


def parse_args(args):
    """(command, options). Every word is checked before anything is sent:
    an unknown option, such as a misspelt --dry-run, stops the program
    instead of being skipped. post, attach and publish take one or more
    files or tracks and handle each in turn."""
    if not args:
        die(USAGE)
    if args[0] == "--version":
        print(f"aethr_post.py {__version__}")
        sys.exit(0)
    if args[0] in ("-h", "--help"):
        print(USAGE)
        sys.exit(0)
    cmd, rest = args[0], args[1:]
    if cmd in ("list", "private"):
        if rest:
            die(f"{cmd} takes no arguments, got {' '.join(rest)!r}")
        return cmd, {}
    if cmd not in ("post", "attach", "publish"):
        die(f"unknown command {cmd!r}\n{USAGE}")
    opts = {"title": None, "harvest": None, "suno_id": None,
            "publish": False, "dry": False, "targets": []}
    values, flags = {}, {}
    if cmd in ("post", "attach"):
        values = {"--harvest": "harvest", "--suno-id": "suno_id"}
        flags = {"--dry-run": "dry"}
    if cmd == "post":
        values["--title"] = "title"
        flags["--publish"] = "publish"
    what = "a file path" if cmd == "post" else "a track id or exact title"
    i = 0
    while i < len(rest):
        word = rest[i]
        if word in values:
            if i + 1 >= len(rest):
                die(f"{word} needs a value")
            opts[values[word]] = rest[i + 1]
            i += 2
            continue
        if word in flags:
            opts[flags[word]] = True
        elif word.startswith("-"):
            die(f"unknown option {word!r}; nothing was sent\n{USAGE}")
        else:
            opts["targets"].append(word)
        i += 1
    if not opts["targets"]:
        die(f"{cmd} needs {what} (quote a title with spaces)")
    # --title and --suno-id name one song, so they go with one target.
    for flag, key in (("--title", "title"), ("--suno-id", "suno_id")):
        if opts[key] and len(opts["targets"]) > 1:
            die(f"{flag} names one song; give it with one "
                f"{'file' if cmd == 'post' else 'track'}, not "
                f"{len(opts['targets'])}; nothing was sent")
    if cmd == "attach" and not opts["harvest"]:
        die("attach needs --harvest")
    if opts["suno_id"] and not opts["harvest"]:
        die("--suno-id needs --harvest")
    if cmd == "post":
        missing = [p for p in opts["targets"] if not os.path.exists(p)]
        if missing:
            die("no such file: " + ", ".join(missing) + "; nothing was sent")
        for p in opts["targets"]:
            audio_format(p)
    return cmd, opts


def main():
    global ARTIST
    cmd, opts = parse_args(sys.argv[1:])
    cfg = read_config()
    ARTIST = cfg["artist_name"]
    tok, uid = login(cfg)
    if cmd == "list":
        cmd_list(tok, uid)
    elif cmd == "private":
        cmd_private(tok, uid)
    elif cmd == "publish":
        for ident in opts["targets"]:
            cmd_publish(tok, uid, ident)
    elif cmd == "attach":
        for ident in opts["targets"]:
            cmd_attach(tok, uid, ident, opts["harvest"],
                       opts["suno_id"], opts["dry"])
    else:
        for path in opts["targets"]:
            cmd_post(tok, uid, path, opts["title"] or clean_title(path),
                     opts["publish"], opts["dry"], opts["harvest"],
                     opts["suno_id"])


if __name__ == "__main__":
    main()