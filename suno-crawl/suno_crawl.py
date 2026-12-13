#!/usr/bin/env python3
"""Crawl a public Suno creator catalog and harvest everything anonymously.

Source: suno.com's own client endpoint, verified anonymously 2026-12-11:
POST https://studio-api.prod.suno.com/api/unified/feed with
{feed_id:"user_songs", target_user_id:<uuid>, page_size:<=50,
 sort_by:"created_at", cursor:<next_cursor>} paginates the public catalog.
The profile SSR page only renders the first 5 song cards, so the user_id,
avatar, and profile banner are scraped from its embedded RSC payload.
Suno calls the banner cover_photo_url.

Output (FORMAT 3), one JSON file:
  creator: handle, user_id, avatar_url, banner_url (Suno: cover_photo_url)
  crawl:   crawled_at, pages, song_count, complete, stopped_reason,
           comment_failures
  songs:   one record per song, sectioned; see song_record(). Each song
           carries its comments and their replies; see comment_record().
audio_url in the feed is the literal /api/forbidden string (Suno closed
public MP3s); media_urls carries Suno's player stream instead.
An existing output file is never replaced: the new file gets _2, _3, ...

Usage:
    suno_crawl.py --handle <handle> [--out PATH] [--page-size 50]
                  [--max-pages N] [--user-id UUID]
--handle is required. There is no default creator.
Stdlib only. Between requests it pauses a random 0.9 to 1.3 s.
"""
import argparse
import json
import os
import random
import re
import sys
import time
import urllib.parse
import urllib.request

__version__ = "0.8.1"
FORMAT = 3

API = "https://studio-api.prod.suno.com"
FEED = f"{API}/api/unified/feed"
# The song page's own comment calls (checked in suno.com's JS 2026-12-13):
# GET /api/gen/{clip_id}/comments?cursor=   pages with nextCursor
# GET /api/comment/{comment_id}/replies?cursor=&page_size=10
#                                           pages with replyContinuationToken
COMMENTS = API + "/api/gen/{clip_id}/comments"
REPLIES = API + "/api/comment/{comment_id}/replies"
REPLY_PAGE = 10  # the song page asks for 10 replies at a time
# Between requests: a random pause, never shorter than PAUSE_MIN.
PAUSE_MIN, PAUSE_MAX = 0.9, 1.3


def pause():
    time.sleep(random.uniform(PAUSE_MIN, PAUSE_MAX))
PROFILE = "https://suno.com/@{handle}"
# Suno's handle rule: 3 to 40 letters, digits or "_". The pattern is
# /^[a-zA-Z0-9_]{3,40}$/, a constant in suno.com's shared app module
# (chunk 2rfefn97kncxs.js, read 2026-12-13). The form that uses it is not
# served to anonymous visitors, so the use was not seen. Every handle in a
# real 247-song harvest (creator, songs, commenters) fits it.
HANDLE_RE = re.compile(r"[A-Za-z0-9_]{3,40}")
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


def segment(value):
    """value as one URL path segment: "/", "?", "#" and ".." cannot steer
    the request to another path on the host."""
    return urllib.parse.quote(str(value), safe="")


def fetch_profile(handle):
    req = urllib.request.Request(PROFILE.format(handle=segment(handle)))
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


NIL_ID = "00000000-0000-0000-0000-000000000000"


def clip_ref(value):
    """A source song id, or None. Suno writes the all-zero id for none."""
    return None if not value or value == NIL_ID else value


def song_record(ci):
    """One harvested song from a feed content_item, in labelled sections.

    lyrics             metadata.prompt, the song's lyrics, complete
    caption            the creator's note shown on the song page; not lyrics
    display_tags       Suno's short style tags shown on the song card
    generation         what the song was made from, Suno's own fields:
      style               metadata.tags, the style text used to generate
      excluded_styles     metadata.negative_tags
      model_name          the Suno model
      type                metadata.type: gen, edit_crop, upsample, ...
      task                metadata.task: cover, artist_consistency, ...
      cover_clip_id       metadata.cover_clip_id; null for Suno's all-zero id
      edited_clip_id      metadata.edited_clip_id; null for the all-zero id
      make_instrumental   metadata.make_instrumental
      is_remix            metadata.is_remix
      has_vocal           metadata.has_vocal. It does not say whether the
                          song has lyrics: songs with full lyrics carry false.
    art                still images and the cover video, never mixed:
      cover_image_url        image_url
      cover_image_large_url  image_large_url
      cover_video_url        video_cover_url (a video, not an image)
    media              video_url and the media_urls player streams
    stats              play, upvote and comment counts at crawl time
    comments           filled in by add_comments(); see comment_record()
    comments_total     the comment service's total_count for the song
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
        "caption": ci.get("caption"),
        "generation": {
            "style": md.get("tags"),
            "excluded_styles": md.get("negative_tags"),
            "model_name": ci.get("model_name"),
            "type": md.get("type"),
            "task": md.get("task"),
            "cover_clip_id": clip_ref(md.get("cover_clip_id")),
            "edited_clip_id": clip_ref(md.get("edited_clip_id")),
            "make_instrumental": md.get("make_instrumental"),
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
        "comments": [],
        "comments_total": None,
    }


def http_get(url):
    req = urllib.request.Request(url)
    req.add_header("User-Agent", UA)
    with urllib.request.urlopen(req, timeout=90) as resp:
        return json.loads(resp.read())


def comment_record(c, replies=None):
    """One comment or reply, labelled. replies is None for a reply."""
    rec = {
        "id": c.get("id"),
        "author_name": c.get("user_display_name"),
        "author_handle": c.get("user_handle"),
        "author_user_id": c.get("user_id"),
        "created_at": c.get("created_at"),
        "text": c.get("content"),
        "likes": c.get("num_likes"),
        "track_timestamp": c.get("track_timestamp"),
    }
    if replies is not None:
        rec["reply_count"] = c.get("num_replies") or 0
        rec["replies"] = replies
    return rec


def fetch_replies(comment):
    """Every reply to a comment. Suno sends a preview inline; when it holds
    fewer than num_replies, page the rest the way the song page does."""
    inline = comment.get("replies") or []
    if len(inline) >= (comment.get("num_replies") or 0):
        return inline
    replies = []
    token = None
    seen = set()
    while True:
        query = {"page_size": REPLY_PAGE}
        if token:
            query["cursor"] = token
        pause()
        data = http_get(REPLIES.format(comment_id=segment(comment["id"]))
                        + "?"
                        + urllib.parse.urlencode(query))
        replies.extend(data.get("replies") or [])
        token = data.get("replyContinuationToken")
        if not token or not data.get("replies"):
            return replies
        if token in seen:
            raise RuntimeError(f"reply cursor {token!r} repeated")
        seen.add(token)


def fetch_comments(clip_id):
    """(comments, total). Every comment on a song, oldest page first as Suno
    sends it, each with all of its replies; total is the comment service's
    own total_count, which can differ from the song card's comment_count."""
    comments = []
    total = None
    cursor = None
    seen = set()
    while True:
        url = COMMENTS.format(clip_id=segment(clip_id))
        if cursor:
            url += "?" + urllib.parse.urlencode({"cursor": cursor})
        pause()
        data = http_get(url)
        if total is None:
            total = data.get("total_count")
        for c in data.get("results") or []:
            replies = [comment_record(r) for r in fetch_replies(c)]
            comments.append(comment_record(c, replies))
        cursor = data.get("nextCursor")
        if not cursor or not data.get("results"):
            return comments, total
        if cursor in seen:
            raise RuntimeError(f"comment cursor {cursor!r} repeated")
        seen.add(cursor)


def wrong_creator(songs, handle):
    """The other handles, when none of these songs is by this handle."""
    handles = {s.get("handle") for s in songs if s.get("handle")}
    if not handles or handle.casefold() in {h.casefold() for h in handles}:
        return []
    return sorted(handles)


def add_comments(songs):
    """Fill each song's comments. Returns how many songs failed."""
    failures = 0
    for n, song in enumerate(songs, 1):
        try:
            song["comments"], song["comments_total"] = fetch_comments(
                song["id"])
        except Exception as exc:
            song["comments"] = None
            song["comments_error"] = str(exc)
            failures += 1
            print(f"comments {n}/{len(songs)} {song['id']}: {exc}",
                  file=sys.stderr)
            continue
        if song["comments"]:
            total = sum(1 + len(c["replies"]) for c in song["comments"])
            print(f"comments {n}/{len(songs)}: {total} on {song['title']!r}")
    return failures


def harvest(handle, user_id, page_size, max_pages):
    """(songs, pages, complete, stopped_reason)."""
    songs = []
    cursor = None
    seen = set()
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
        if cursor in seen:
            # The feed is going round in a circle: stop instead of asking
            # forever, and keep what was read as an incomplete catalog.
            print(f"page {page}: cursor repeated; stopping", file=sys.stderr)
            return songs, page, False, f"feed cursor repeated after page {page}"
        seen.add(cursor)
        pause()


def free_path(path):
    """path, or path with _2, _3, ... before the extension if it exists."""
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(f"{stem}_{n}{ext}"):
        n += 1
    return f"{stem}_{n}{ext}"


def create_new(path, **open_args):
    """(file opened for writing, its path). Like free_path, but the name is
    claimed by the open itself (mode "x"), so a file another run creates
    in the meantime is never replaced, and this run moves on to the next
    free name instead of failing after its work is done."""
    while True:
        path = free_path(path)
        try:
            return open(path, "x", **open_args), path
        except FileExistsError:
            continue


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", action="version",
                    version=f"%(prog)s {__version__}")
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
    # "@name" as Suno prints it is the handle "name".
    if args.handle.startswith("@"):
        args.handle = args.handle[1:]
    if not HANDLE_RE.fullmatch(args.handle):
        ap.error(f"{args.handle!r} is not a Suno handle: Suno handles are "
                 "3 to 40 letters, digits or _; nothing was sent")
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
    if html is not None:
        pause()
    songs, pages, complete, stopped = harvest(
        args.handle, user_id, args.page_size, args.max_pages)
    comment_failures = add_comments(songs)
    out = args.out or f"suno-{args.handle}-{time.strftime('%Y%m%d')}.json"
    parent = os.path.dirname(out)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fh, out = create_new(out)
    with fh:
        json.dump({"format": FORMAT,
                   "creator": {"handle": args.handle, "user_id": user_id,
                               "avatar_url": avatar, "banner_url": banner},
                   "crawl": {"crawled_at":
                             time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                             "pages": pages, "song_count": len(songs),
                             "complete": complete,
                             "stopped_reason": stopped,
                             "comment_failures": comment_failures},
                   "songs": songs}, fh, indent=1)
    print(f"wrote {len(songs)} songs -> {out}")
    if comment_failures:
        print(f"comments missing on {comment_failures} songs; each has "
              "comments: null and comments_error", file=sys.stderr)
    if not complete:
        print(f"incomplete catalog: {stopped}", file=sys.stderr)
    if (not complete and args.max_pages is None) or comment_failures:
        sys.exit(1)


if __name__ == "__main__":
    main()