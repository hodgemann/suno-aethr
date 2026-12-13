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

Credentials live in ~/.config/aethrmusik/credentials (chmod 600, key=value):
    email=
    password=
    artist_name=

The password is never stored in this repository. Stdlib only. Usage:
    aethr_post.py list
    aethr_post.py post /path/to/track.wav [--title T] [--publish] [--dry-run]
"""
import json
import os
import random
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


def http(method, url, body=None, headers=None):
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


def cmd_post(tok, uid, path, title, publish, dry):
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

    if dry:
        print("dry run: would upload, insert release+track"
              f"{', publish' if publish else ''}; nothing sent")
        return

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
                "visibility": "private", "slug": slug,
                "description": SENTINEL},
               headers={**bearer(tok), "Prefer": "return=representation"})
    if not rel:
        die("release insert returned nothing")
    rel_id = rel[0]["id"]

    trk = http("POST", f"{SB}/rest/v1/tracks",
               {"release_id": rel_id, "title": title, "slug": slug,
                "artist_id": uid, "artist_name": ARTIST,
                "cover_gradient": grad, "audio_url": audio_url,
                "streaming_audio_url": audio_url, "source_audio_url": audio_url,
                "source_audio_mime": mime, "transcoding_status": "ready",
                "duration": duration, "track_number": 1, "tags": [],
                "visibility": "private"},
               headers={**bearer(tok), "Prefer": "return=representation"})
    if not trk:
        http("DELETE", f"{SB}/rest/v1/releases?id=eq.{rel_id}&artist_id=eq.{uid}",
             headers=bearer(tok))
        die("track insert returned nothing; sentinel release removed")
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
        die("usage: aethr_post.py list | post <file> [--title T] [--publish] "
            "[--dry-run]")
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
    title = None
    publish = dry = False
    path = None
    i = 0
    while i < len(rest):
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
    cmd_post(tok, uid, path, title or clean_title(path), publish, dry)


if __name__ == "__main__":
    main()