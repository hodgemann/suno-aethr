#!/usr/bin/env python3
"""Post one WAV to AethrMusik (https://aethrmusik.com).

Mirrors the site's own single-track upload flow, extracted from the app bundle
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

Credentials live in ~/.config/aethrmusik/credentials (chmod 600, key=value):
    email=
    password=
    artist_name=

The password is never stored in this repository. Stdlib only. Usage:
    aethr_post.py list
    aethr_post.py post /path/to/track.wav [--title T] [--publish] [--dry-run]
                  [--harvest suno.json [--suno-id ID]]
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
import urllib.request
import wave

SB = "https://vvklgktmdbyjkxhonniq.supabase.co"
SITE = "https://aethrmusik.com"
PUBLISHABLE = "sb_publishable_XbcuDczh4v7ZClT0fvz0xQ_JfrhC1rL"
SENTINEL = "Uploaded for a radio show."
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
        die(f"login returned no access_token: {sess}")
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


def wav_duration(path):
    with wave.open(path, "rb") as wf:
        secs = wf.getnframes() / float(wf.getframerate())
    secs = int(secs)
    return f"{secs // 60}:{secs % 60:02d}"


def fetch_all_rows(tok, url):
    """Read every row. Each request is one page; a full page means keep going."""
    rows = []
    offset = 0
    page = 1000
    while True:
        chunk = http("GET", f"{url}&limit={page}&offset={offset}",
                     headers=bearer(tok)) or []
        rows.extend(chunk)
        if len(chunk) < page:
            return rows
        offset += len(chunk)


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

    Only http(s) links are fetched. Reading stops one byte past the site's
    cover limit, so an oversized file is refused without being downloaded.
    """
    if not re.match(r"https?://", url, re.I):
        return None, f"not a web link: {url}"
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
    if not up.get("uploadUrl") or not up.get("publicUrl"):
        return None, f"create-r2-upload gave no uploadUrl/publicUrl: {up}"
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
    mime = "audio/wav"
    size = os.path.getsize(path)
    duration = wav_duration(path)
    grad = random.choice(GRADIENTS)
    slug = f"{slugify(title) or 'track'}-{suffix()}"
    obj = f"{uid}/audio/{int(time.time() * 1000)}-{suffix()}.wav"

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
    if not up.get("uploadUrl") or not up.get("publicUrl"):
        die(f"create-r2-upload gave no uploadUrl/publicUrl: {up}")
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


def cmd_publish(tok, uid, ident):
    rows = fetch_all_rows(
        tok, f"{SB}/rest/v1/tracks?artist_id=eq.{uid}"
             "&select=id,release_id,title,visibility"
             "&order=created_at.desc")
    hits = [r for r in rows if r["id"] == ident
            or r["title"].lower() == ident.lower()]
    if not hits:
        die(f"no track matches {ident!r}; use `private` to list ids")
    if len(hits) > 1:
        die(f"ambiguous {ident!r}: " + ", ".join(h["id"] for h in hits))
    row = hits[0]
    http("PATCH", f"{SB}/rest/v1/tracks?id=eq.{row['id']}",
         {"visibility": "public"}, headers=bearer(tok))
    if row["release_id"]:
        http("PATCH", f"{SB}/rest/v1/releases?id=eq.{row['release_id']}",
             {"visibility": "public"}, headers=bearer(tok))
    print(f"published: {row['title']} ({row['id']})")


ARTIST = ""

def main():
    global ARTIST
    args = sys.argv[1:]
    if not args:
        die("usage: aethr_post.py list | private | publish <id-or-title> | "
            "post <file> [--title T] [--publish] [--dry-run] "
            "[--harvest suno.json [--suno-id ID]]")
    cfg = read_config()
    ARTIST = cfg["artist_name"]
    cmd = args[0]
    tok, uid = login(cfg)
    if cmd == "list":
        cmd_list(tok, uid)
        return
    if cmd == "private":
        cmd_private(tok, uid)
        return
    if cmd == "publish":
        if len(args) < 2:
            die("publish needs a track id or exact title")
        cmd_publish(tok, uid, args[1])
        return
    if cmd != "post":
        die(f"unknown command {cmd!r}")
    rest = args[1:]
    title = harvest = suno_id = None
    publish = dry = False
    path = None
    i = 0
    while i < len(rest):
        if rest[i] in ("--harvest", "--suno-id"):
            if i + 1 >= len(rest):
                die(f"{rest[i]} needs a value")
            if rest[i] == "--harvest":
                harvest = rest[i + 1]
            else:
                suno_id = rest[i + 1]
            i += 2
            continue
        if rest[i] == "--title" and i + 1 < len(rest):
            title = rest[i + 1]
            i += 2
            continue
        if rest[i] == "--publish":
            publish = True
        elif rest[i] == "--dry-run":
            dry = True
        elif path is None:
            path = rest[i]
        i += 1
    if not path:
        die("post needs a file path")
    if suno_id and not harvest:
        die("--suno-id needs --harvest")
    cmd_post(tok, uid, path, title or clean_title(path), publish, dry,
             harvest, suno_id)


if __name__ == "__main__":
    main()