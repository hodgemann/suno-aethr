#!/usr/bin/env python3
"""Crawl a public Suno creator catalog and harvest everything anonymously.

Source: suno.com's own client endpoint, verified anonymously 2026-12-11:
POST https://studio-api.prod.suno.com/api/unified/feed with
{feed_id:"user_songs", target_user_id:<uuid>, page_size:<=50,
 sort_by:"created_at", cursor:<next_cursor>} paginates the public catalog.
The profile SSR page only renders the first 5 song cards, so the user_id is
scraped from its embedded RSC payload.

Per song harvested: id, title, created_at, duration (seconds), style tags,
negative tags, lyrics/prompt, cover URLs (full + video cover), video URL,
m4a stream URLs, model, remix/vocal flags, play/upvote/comment counts.
audio_url in the feed is the literal /api/forbidden string (Suno closed
public MP3s); media_urls carries the playable stream instead.

Usage:
    suno_crawl.py --handle <handle> [--out PATH] [--page-size 50]
                  [--max-pages 40] [--user-id UUID]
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


def http_json(req_body):
    req = urllib.request.Request(FEED, data=json.dumps(req_body).encode(),
                                 method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("User-Agent", UA)
    with urllib.request.urlopen(req, timeout=90) as resp:
        return json.loads(resp.read())


def scrape_user_id(handle):
    req = urllib.request.Request(PROFILE.format(handle=handle))
    req.add_header("User-Agent", UA)
    html = urllib.request.urlopen(req, timeout=90).read().decode(
        "utf-8", "replace")
    match = UUID_RE.search(html)
    if not match:
        sys.exit(f"error: no user_id found on {PROFILE.format(handle=handle)}")
    return match.group(1)


def harvest(handle, user_id, page_size, max_pages):
    songs = []
    cursor = None
    for page in range(max_pages):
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
            ci = item.get("content_item") or {}
            md = ci.get("metadata") or {}
            songs.append({
                "id": ci.get("id"),
                "title": ci.get("title"),
                "url": f"https://suno.com/song/{ci.get('id')}",
                "created_at": ci.get("created_at"),
                "duration_seconds": md.get("duration"),
                "style_tags": ci.get("display_tags"),
                "style_tags_full": md.get("tags"),
                "negative_tags": md.get("negative_tags"),
                "lyrics_prompt": md.get("prompt"),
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
            })
        print(f"page {page}: {len(items)} items (total {len(songs)})")
        cursor = feed.get("next_cursor")
        if not items or not cursor:
            break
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
    ap.add_argument("--max-pages", type=int, default=40)
    args = ap.parse_args()
    if args.page_size > 50:
        ap.error("page_size max is 50 (Suno rejects larger)")
    user_id = args.user_id or scrape_user_id(args.handle)
    print(f"user_id: {user_id}")
    songs = harvest(args.handle, user_id, args.page_size, args.max_pages)
    out = args.out or (
        f"suno-{args.handle}-{time.strftime('%Y%m%d')}.json")
    parent = os.path.dirname(out)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(out, "w") as fh:
        json.dump({"handle": args.handle, "user_id": user_id,
                   "crawled_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                   "count": len(songs), "songs": songs}, fh, indent=1)
    print(f"wrote {len(songs)} songs -> {out}")


if __name__ == "__main__":
    main()