#!/usr/bin/env python3
"""Verify a harvest written by suno_crawl.py.

Offline checks (always):
  - the file is the current format and the crawl reached the catalog's end
  - song_count matches the songs, ids are unique, every song is the creator's
  - every song's comments were fetched, their number equals the comment
    service's total, and every comment holds as many replies as Suno counts.
    A song card count that differs from the comment service is a NOTE.
  - no still-cover field points at a video

--live also compares every song's lyrics with the prompt in the song's own
record on its Suno page, exactly, including empty lyrics.
It pauses between pages the way the scraper does.

Usage:
    verify_harvest.py HARVEST.json [--live]
Exit status 0 when every check passes, 1 otherwise.
"""
import argparse
import importlib.util
import json
import os
import re
import sys
import urllib.request

__version__ = "0.7.0"
HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location(
    "suno_crawl", os.path.join(HERE, "suno_crawl.py"))
crawl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(crawl)

SONG_PAGE = "https://suno.com/song/{id}"
VIDEO_EXTS = (".mp4", ".webm", ".mov", ".m4v", ".m3u8")


def is_video(url):
    path = url.split("#", 1)[0].split("?", 1)[0]
    return path.lower().endswith(VIDEO_EXTS)


def check_file(data, notes=None):
    """A list of problems found without the network. Differences that are
    Suno's own (a stale card count) go to notes instead."""
    problems = []
    notes = [] if notes is None else notes
    if data.get("format") != crawl.FORMAT:
        return [f"format is {data.get('format')!r}, expected {crawl.FORMAT}; "
                "re-run suno_crawl.py"]
    creator = data.get("creator") or {}
    run = data.get("crawl") or {}
    songs = data.get("songs") or []
    if run.get("complete") is not True:
        problems.append(f"crawl incomplete: {run.get('stopped_reason')}")
    if run.get("song_count") != len(songs):
        problems.append(f"crawl.song_count {run.get('song_count')} but "
                        f"{len(songs)} songs")
    if run.get("comment_failures"):
        problems.append(f"comments failed on {run['comment_failures']} songs")
    seen = set()
    handle = (creator.get("handle") or "").casefold()
    for song in songs:
        sid = song.get("id")
        where = f"{sid} {song.get('title')!r}"
        if sid in seen:
            problems.append(f"{where}: duplicate id")
        seen.add(sid)
        if (song.get("handle") or "").casefold() != handle:
            problems.append(f"{where}: handle {song.get('handle')!r} is not "
                            f"the creator's")
        art = song.get("art") or {}
        for key in ("cover_image_url", "cover_image_large_url"):
            if art.get(key) and is_video(art[key]):
                problems.append(f"{where}: art.{key} is a video")
        comments = song.get("comments")
        if comments is None:
            problems.append(f"{where}: comments not fetched "
                            f"({song.get('comments_error')})")
            continue
        total = song.get("comments_total") or 0
        if len(comments) != total:
            problems.append(f"{where}: {len(comments)} comments, Suno "
                            f"counts {total}")
        card = (song.get("stats") or {}).get("comment_count") or 0
        if card != total:
            notes.append(f"{where}: the song card counts {card} comments, "
                         f"Suno's comment service {total}")
        for c in comments:
            if len(c.get("replies") or []) != (c.get("reply_count") or 0):
                problems.append(f"{where}: comment {c.get('id')} has "
                                f"{len(c.get('replies') or [])} replies, "
                                f"Suno counts {c.get('reply_count')}")
            for r in [c] + (c.get("replies") or []):
                if not r.get("created_at") or not r.get("author_handle"):
                    problems.append(f"{where}: comment {r.get('id')} lacks "
                                    "a timestamp or author")
    return problems


PUSH_RE = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')


TEXT_ROW_RE = re.compile(rb"(?:^|\n)([0-9a-f]+):T([0-9a-f]+),")
REF_RE = re.compile(r"^\$([0-9a-f]+)$")


SONG_ID_RE = re.compile(r'"id":"([0-9a-f-]{36})","entity_type":"song_schema"')
METADATA_RE = re.compile(r'"metadata":\{')
NIL_ID = "00000000-0000-0000-0000-000000000000"


def page_song_prompt(page, song_id):
    """The prompt in this song's own record on its page, or None.

    Song records on the page carry "id":<id>,"entity_type":"song_schema",
    and their "metadata" object follows. Other songs on the page (such as
    "More by ...") have their own records and are ignored. The page's data
    stream moves long text into its own row, written
    <id>:T<byte length in hex>,<text>, and leaves "$<id>" in its place;
    that reference is followed.
    """
    data = []
    for chunk in PUSH_RE.findall(page):
        try:
            data.append(json.loads(chunk))
        except ValueError:
            continue
    stream = "".join(data)
    raw = stream.encode("utf-8")
    rows = {}
    for m in TEXT_ROW_RE.finditer(raw):
        size = int(m.group(2), 16)
        rows[m.group(1).decode()] = raw[m.end():m.end() + size].decode(
            "utf-8", "replace")
    owners = [(m.start(), m.group(1)) for m in SONG_ID_RE.finditer(stream)]
    decoder = json.JSONDecoder()
    for m in METADATA_RE.finditer(stream):
        before = [sid for pos, sid in owners if pos < m.start()]
        if not before or before[-1] != song_id:
            continue
        try:
            metadata, _ = decoder.raw_decode(stream, m.end() - 1)
        except ValueError:
            continue
        prompt = metadata.get("prompt")
        if not isinstance(prompt, str):
            continue
        ref = REF_RE.match(prompt)
        return rows.get(ref.group(1), prompt) if ref else prompt
    return None


def page_lyrics_problem(lyrics, page, song_id):
    """None when the song's own record on its page carries exactly these
    lyrics, else the problem."""
    lyrics = lyrics or ""
    on_page = page_song_prompt(page, song_id)
    if on_page is None:
        return "the song's record was not found on its page"
    if on_page == lyrics:
        return None
    return (f"the page has {len(on_page)} characters of lyrics, the harvest "
            f"has {len(lyrics)}")


def check_live(data):
    problems = []
    songs = data.get("songs") or []
    for n, song in enumerate(songs, 1):
        if n > 1:
            crawl.pause()
        req = urllib.request.Request(
            SONG_PAGE.format(id=crawl.segment(song["id"])))
        req.add_header("User-Agent", crawl.UA)
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                page = resp.read().decode("utf-8", "replace")
        except Exception as exc:
            problems.append(f"{song['id']}: song page failed: {exc}")
            continue
        problem = page_lyrics_problem(song.get("lyrics"), page, song["id"])
        if problem:
            problems.append(f"{song['id']} {song.get('title')!r}: {problem}")
        print(f"lyrics {n}/{len(songs)}: "
              f"{'ok' if not problem else 'MISMATCH'}")
    return problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", action="version",
                    version=f"%(prog)s {__version__}")
    ap.add_argument("harvest")
    ap.add_argument("--live", action="store_true",
                    help="also compare every song's lyrics with its Suno page")
    args = ap.parse_args()
    with open(args.harvest) as fh:
        data = json.load(fh)
    notes = []
    problems = check_file(data, notes)
    songs = data.get("songs") or []
    comments = sum(len(s.get("comments") or []) for s in songs)
    replies = sum(len(c.get("replies") or []) for s in songs
                  for c in (s.get("comments") or []))
    print(f"{len(songs)} songs, {comments} comments, {replies} replies")
    if args.live and data.get("format") == crawl.FORMAT:
        problems += check_live(data)
    for n in notes:
        print(f"NOTE {n}")
    for p in problems:
        print(f"FAIL {p}")
    print("all checks passed" if not problems
          else f"{len(problems)} problems")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
