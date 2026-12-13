#!/usr/bin/env python3
"""Crawl a public Suno creator catalog and harvest everything anonymously.

Source: suno.com's own client endpoint, verified anonymously 2026-12-11:
POST https://studio-api.prod.suno.com/api/unified/feed with
{feed_id:"user_songs", target_user_id:<uuid>, page_size:<=50,
 sort_by:"created_at", cursor:<next_cursor>} paginates the public catalog.
The profile SSR page only renders the first 5 song cards, so the user_id,
avatar, and profile banner are scraped from its embedded RSC payload.
Suno calls the banner cover_photo_url.

Per song harvested: id, title, created_at, duration (seconds), style tags,
negative tags, lyrics (metadata.prompt), the simple-mode description
(metadata.gpt_description_prompt), cover URLs (full + video cover), video URL,
m4a stream URLs, model, remix/vocal flags, play/upvote/comment counts.
audio_url in the feed is the literal /api/forbidden string (Suno closed
public MP3s); media_urls carries the playable stream instead.

Usage:
    suno_crawl.py --handle <handle> [--out PATH] [--page-size 50]
                  [--max-pages N] [--user-id UUID]
--handle is required. There is no default creator.
Stdlib only; 1 s pause between pages to stay polite.
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.request

FEED = "https://studio-api.prod.suno.com/api/unified/feed"
PROFILE = "https://suno.com/@{handle}"
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
UUID_RE = re.compile(
    r"user_id.{0,6}?([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-"
    r"[0-9a-f]{12})")
AVATAR_RE = re.compile(r'"avatar_image_url"\s*:\s*"(https?://[^"\\]+)"')
COVER_RE = re.compile(r'"cover_photo_url"\s*:\s*"(https?://[^"\\]+)"')


def unescape_rsc(html):
    return (html.replace("\\u0022", '"')
                .replace('\\"', '"')
                .replace("\\u0026", "&")
                .replace("\\/", "/"))


def clean_url(url):
    return url.replace("\\/", "/").replace("\\u0026", "&")


def fetch_profile(handle):
    req = urllib.request.Request(PROFILE.format(handle=handle))
    req.add_header("User-Agent", UA)
    return urllib.request.urlopen(req, timeout=90).read().decode(
        "utf-8", "replace")


def user_id_from_html(html):
    match = UUID_RE.search(html)
    return match.group(1) if match else None


def profile_images(html, handle):
    """Avatar and profile banner for this handle.

    Song cards repeat avatar_image_url. The banner is cover_photo_url, and
    it appears on the profile record next to that same handle.
    """
    text = unescape_rsc(html)
    needle = f'"handle":"{handle}"'.lower()
    low = text.lower()
    avatar = cover = None
    start = 0
    while True:
        i = low.find(needle, start)
        if i < 0:
            break
        # Stay inside this object. Song cards sit nearby and repeat the
        # avatar; the banner belongs only to the profile record.
        window = text[i:]
        brace = window.find("}")
        if brace != -1:
            window = window[:brace]
        found_avatar = AVATAR_RE.search(window)
        found_cover = COVER_RE.search(window)
        if found_cover:
            cover = clean_url(found_cover.group(1))
            if found_avatar:
                avatar = clean_url(found_avatar.group(1))
            return avatar, cover
        if avatar is None and found_avatar:
            avatar = clean_url(found_avatar.group(1))
        start = i + len(needle)
    return avatar, cover


def http_json(req_body):
    req = urllib.request.Request(FEED, data=json.dumps(req_body).encode(),
                                 method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("User-Agent", UA)
    with urllib.request.urlopen(req, timeout=90) as resp:
        return json.loads(resp.read())


def song_record(ci):
    """One harvested song from a feed content_item.

    Suno keeps a song's lyrics in metadata.prompt and the description typed
    in simple mode in metadata.gpt_description_prompt. They are recorded
    under those meanings: lyrics and description_prompt.
    """
    md = ci.get("metadata") or {}
    return {
        "id": ci.get("id"),
        "title": ci.get("title"),
        "url": f"https://suno.com/song/{ci.get('id')}",
        "created_at": ci.get("created_at"),
        "duration_seconds": md.get("duration"),
        "style_tags": ci.get("display_tags"),
        "style_tags_full": md.get("tags"),
        "negative_tags": md.get("negative_tags"),
        "lyrics": md.get("prompt"),
        "description_prompt": md.get("gpt_description_prompt"),
        "cover_url": ci.get("image_large_url") or ci.get("image_url"),
        "cover_url_base": ci.get("image_url"),
        "video_cover_url": ci.get("video_cover_url"),
        "video_url": ci.get("video_url"),
        "audio_streams": [m.get("url") for m in
                          (ci.get("media_urls") or [])],
        "model_name": ci.get("model_name"),
        "is_remix": md.get("is_remix"),
        "has_vocal": md.get("has_vocal"),
        "play_count": ci.get("play_count"),
        "upvote_count": ci.get("upvote_count"),
        "comment_count": ci.get("comment_count"),
        "is_public": ci.get("is_public"),
        "handle": ci.get("handle"),
    }


def harvest(handle, user_id, page_size, max_pages):
    songs = []
    cursor = None
    page = 0
    while max_pages is None or page < max_pages:
        body = {"feed_id": "user_songs", "target_user_id": user_id,
                "page_size": page_size, "sort_by": "created_at"}
        if cursor:
            body["cursor"] = cursor
        try:
            data = http_json(body)
        except Exception as exc:
            print(f"page {page}: {exc}; stopping", file=sys.stderr)
            break
        feed = data.get("feed") or {}
        items = feed.get("items") or []
        for item in items:
            songs.append(song_record(item.get("content_item") or {}))
        print(f"page {page}: {len(items)} items (total {len(songs)})")
        cursor = feed.get("next_cursor")
        if not items or not cursor:
            break
        page += 1
        time.sleep(1.0)
    return songs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--handle", required=True,
                    help="public Suno creator handle (required; no default)")
    ap.add_argument("--out",
                    help="output JSON (default: suno-<handle>-<YYYYMMDD>.json "
                         "in the current directory)")
    ap.add_argument("--user-id")
    ap.add_argument("--page-size", type=int, default=50)
    ap.add_argument("--max-pages", type=int, default=None,
                    help="stop after this many pages (default: the whole catalog)")
    args = ap.parse_args()
    if args.page_size > 50:
        ap.error("page_size max is 50 (Suno rejects larger)")
    profile_url = PROFILE.format(handle=args.handle)
    html = None
    try:
        html = fetch_profile(args.handle)
    except Exception as exc:
        if not args.user_id:
            sys.exit(f"error: {profile_url}: {exc}")
        print(f"profile page: {exc}; continuing without images",
              file=sys.stderr)
    avatar = cover = None
    page_user_id = None
    if html is not None:
        page_user_id = user_id_from_html(html)
        avatar, cover = profile_images(html, args.handle)
        if not page_user_id and not args.user_id:
            sys.exit(f"error: no user_id found on {profile_url}")
    user_id = args.user_id or page_user_id
    print(f"user_id: {user_id}")
    print(f"avatar: {'found' if avatar else 'none'}")
    print(f"banner: {'found' if cover else 'none'}")
    songs = harvest(args.handle, user_id, args.page_size, args.max_pages)
    out = args.out or (
        f"suno-{args.handle}-{time.strftime('%Y%m%d')}.json")
    parent = os.path.dirname(out)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(out, "w") as fh:
        json.dump({"handle": args.handle, "user_id": user_id,
                   "avatar_image_url": avatar,
                   "cover_photo_url": cover,
                   "crawled_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                   "count": len(songs), "songs": songs}, fh, indent=1)
    print(f"wrote {len(songs)} songs -> {out}")


if __name__ == "__main__":
    main()