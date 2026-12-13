#!/usr/bin/env python3
"""Crawl a public Suno creator catalog and harvest everything anonymously.

Source: suno.com's own client endpoint, verified anonymously 2026-12-11:
POST https://studio-api.prod.suno.com/api/unified/feed with
{feed_id:"user_songs", target_user_id:<uuid>, page_size:<=50,
 sort_by:"created_at", cursor:<next_cursor>} paginates the public catalog.
The profile SSR page only renders the first 5 song cards, so the user_id,
avatar, and profile banner are scraped from its embedded RSC payload.
Suno calls the banner cover_photo_url.

Output (FORMAT 2), one JSON file:
  creator: handle, user_id, avatar_url, banner_url (Suno: cover_photo_url)
  crawl:   crawled_at, pages, song_count, complete, stopped_reason
  songs:   one record per song, sectioned; see song_record().
audio_url in the feed is the literal /api/forbidden string (Suno closed
public MP3s); media_urls carries Suno's player stream instead.
An existing output file is never replaced: the new file gets _2, _3, ...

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

FORMAT = 2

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
    """One harvested song from a feed content_item, in labelled sections.

    lyrics             metadata.prompt, the song's lyrics
    display_tags       Suno's short style tags shown on the song card
    generation         what the song was made from:
      description_prompt  metadata.gpt_description_prompt (simple mode)
      style               metadata.tags, the style text used to generate
      excluded_styles     metadata.negative_tags
      model_name          the Suno model
      is_remix            metadata.is_remix
      has_vocal           metadata.has_vocal
    art                still images and the cover video, never mixed:
      cover_image_url        image_url
      cover_image_large_url  image_large_url
      cover_video_url        video_cover_url (a video, not an image)
    media              video_url and the media_urls player streams
    stats              play, upvote and comment counts at crawl time
    """
    md = ci.get("metadata") or {}
    return {
        "id": ci.get("id"),
        "title": ci.get("title"),
        "url": f"https://suno.com/song/{ci.get('id')}",
        "handle": ci.get("handle"),
        "created_at": ci.get("created_at"),
        "duration_seconds": md.get("duration"),
        "is_public": ci.get("is_public"),
        "display_tags": ci.get("display_tags"),
        "lyrics": md.get("prompt"),
        "generation": {
            "description_prompt": md.get("gpt_description_prompt"),
            "style": md.get("tags"),
            "excluded_styles": md.get("negative_tags"),
            "model_name": ci.get("model_name"),
            "is_remix": md.get("is_remix"),
            "has_vocal": md.get("has_vocal"),
        },
        "art": {
            "cover_image_url": ci.get("image_url"),
            "cover_image_large_url": ci.get("image_large_url"),
            "cover_video_url": ci.get("video_cover_url"),
        },
        "media": {
            "video_url": ci.get("video_url"),
            "audio_streams": [m.get("url") for m in
                              (ci.get("media_urls") or [])],
        },
        "stats": {
            "play_count": ci.get("play_count"),
            "upvote_count": ci.get("upvote_count"),
            "comment_count": ci.get("comment_count"),
        },
    }


def wrong_creator(songs, handle):
    """The other handles, when none of these songs is by this handle."""
    handles = {s.get("handle") for s in songs if s.get("handle")}
    if not handles or handle.casefold() in {h.casefold() for h in handles}:
        return []
    return sorted(handles)


def harvest(handle, user_id, page_size, max_pages):
    """(songs, pages, complete, stopped_reason)."""
    songs = []
    cursor = None
    page = 0
    while True:
        if max_pages is not None and page >= max_pages:
            return songs, page, False, f"--max-pages {max_pages}"
        body = {"feed_id": "user_songs", "target_user_id": user_id,
                "page_size": page_size, "sort_by": "created_at"}
        if cursor:
            body["cursor"] = cursor
        try:
            data = http_json(body)
        except Exception as exc:
            print(f"page {page + 1}: {exc}; stopping", file=sys.stderr)
            return songs, page, False, f"page {page + 1} failed: {exc}"
        feed = data.get("feed") or {}
        items = feed.get("items") or []
        batch = [song_record(item.get("content_item") or {})
                 for item in items]
        if not songs:
            # The user_id is read from the profile page. If these songs are
            # someone else's, the id was wrong: stop before writing anything.
            others = wrong_creator(batch, handle)
            if others:
                sys.exit(f"error: user_id {user_id} returned songs by "
                         f"{', '.join('@' + h for h in others)}, not "
                         f"@{handle}; pass the right --user-id")
        songs.extend(batch)
        page += 1
        print(f"page {page}: {len(items)} items (total {len(songs)})")
        cursor = feed.get("next_cursor")
        if not items or not cursor:
            return songs, page, True, None
        time.sleep(1.0)


def free_path(path):
    """path, or path with _2, _3, ... before the extension if it exists."""
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(f"{stem}_{n}{ext}"):
        n += 1
    return f"{stem}_{n}{ext}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--handle", required=True,
                    help="public Suno creator handle (required; no default)")
    ap.add_argument("--out",
                    help="output JSON (default: suno-<handle>-<YYYYMMDD>.json "
                         "in the current directory)")
    ap.add_argument("--user-id",
                    help="the creator's Suno user id, if the profile page "
                         "gives the wrong one")
    ap.add_argument("--page-size", type=int, default=50)
    ap.add_argument("--max-pages", type=int, default=None,
                    help="stop after this many pages (default: the whole catalog)")
    args = ap.parse_args()
    if not 1 <= args.page_size <= 50:
        ap.error("--page-size must be 1 to 50 (Suno rejects larger)")
    profile_url = PROFILE.format(handle=args.handle)
    html = None
    try:
        html = fetch_profile(args.handle)
    except Exception as exc:
        if not args.user_id:
            sys.exit(f"error: {profile_url}: {exc}")
        print(f"profile page: {exc}; continuing without images",
              file=sys.stderr)
    avatar = banner = None
    page_user_id = None
    if html is not None:
        page_user_id = user_id_from_html(html)
        avatar, banner = profile_images(html, args.handle)
        if not page_user_id and not args.user_id:
            sys.exit(f"error: no user_id found on {profile_url}")
    user_id = args.user_id or page_user_id
    print(f"user_id: {user_id}")
    print(f"avatar: {'found' if avatar else 'none'}")
    print(f"banner: {'found' if banner else 'none'}")
    songs, pages, complete, stopped = harvest(
        args.handle, user_id, args.page_size, args.max_pages)
    out = args.out or f"suno-{args.handle}-{time.strftime('%Y%m%d')}.json"
    parent = os.path.dirname(out)
    if parent:
        os.makedirs(parent, exist_ok=True)
    out = free_path(out)
    with open(out, "x") as fh:
        json.dump({"format": FORMAT,
                   "creator": {"handle": args.handle, "user_id": user_id,
                               "avatar_url": avatar, "banner_url": banner},
                   "crawl": {"crawled_at":
                             time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                             "pages": pages, "song_count": len(songs),
                             "complete": complete,
                             "stopped_reason": stopped},
                   "songs": songs}, fh, indent=1)
    print(f"wrote {len(songs)} songs -> {out}")
    if not complete:
        print(f"incomplete catalog: {stopped}", file=sys.stderr)
        if args.max_pages is None:
            sys.exit(1)


if __name__ == "__main__":
    main()