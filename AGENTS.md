# Working in this repository

Instructions for any coding agent (Claude Code, Codex, Qwen Code, Grok Build, ...) and for people. `CLAUDE.md` only includes this file, so every agent reads the same rules.

## What is here

Two small command-line tools, Python standard library only.

| Program | What it does |
|---|---|
| `suno-crawl/suno_crawl.py` | Scrapes one public Suno creator catalog, anonymously, into one JSON file (format 3): songs, lyrics, styles, covers, counts, comments and replies. Metadata only; it never downloads song audio. |
| `suno-crawl/verify_harvest.py` | Checks a harvest offline. `--live` also compares every song's lyrics with the song's own record on its Suno page. |
| `suno-crawl/make_viewer.py` | Writes one self-contained HTML page for browsing a harvest. `--matches` (TSV `<audio><TAB><suno id>`) and `--wav-dir` make songs playable from local audio files. |
| `aethr-post/aethr_post.py` | Posts tracks to aethrmusik.com by the site's own upload flow. `--harvest` / `--suno-id` add the matched Suno song's still cover and its lyrics; `attach` adds them to a track already on the site. |
| `scripts/check.sh` | Runs every check: compiles every `.py`, runs both test suites, and optionally verifies harvests. |

Details: `README.md`, `suno-crawl/README.md`, `aethr-post/README.md`.

## Running

```bash
python3 suno-crawl/suno_crawl.py --handle <handle> [--out PATH] [--page-size 1-50] [--max-pages N] [--user-id UUID]
python3 suno-crawl/verify_harvest.py HARVEST.json [--live]
python3 suno-crawl/make_viewer.py HARVEST.json [--out PAGE.html] [--matches matches.tsv --wav-dir /path/to/wavs]

python3 aethr-post/aethr_post.py list
python3 aethr-post/aethr_post.py private
python3 aethr-post/aethr_post.py post /path/to/track.wav --dry-run [--title T] [--harvest HARVEST.json [--suno-id ID]]
python3 aethr-post/aethr_post.py post /path/to/track.wav [--title T] [--publish] [--harvest ...]
python3 aethr-post/aethr_post.py post one.wav two.wav --harvest HARVEST.json --dry-run    # several files, each matched by title
python3 aethr-post/aethr_post.py attach <track-id-or-title>... --harvest HARVEST.json [--suno-id ID] --dry-run
python3 aethr-post/aethr_post.py publish <track-id-or-exact-title>...
```

Every program prints its version with `--version`.

`aethr_post.py` reads `~/.config/aethrmusik/credentials` (`email=`, `password=`, `artist_name=`, mode 600). That file is outside the repository.

## Checks

```bash
scripts/check.sh                               # compile + both test suites, no network
scripts/check.sh /path/to/suno-x-20261213.json  # ... + verify_harvest.py on that harvest, offline
scripts/check.sh /path/to/harvest.json --live   # ... + the live lyrics check (network, paced)
```

Or one suite at a time:

```bash
python3 -m unittest discover -s suno-crawl -p 'test_*.py'
python3 -m unittest discover -s aethr-post -p 'test_*.py'
```

The tests never use the network except a local `127.0.0.1` server for the redirect tests. Run `scripts/check.sh` before every commit, and add a test for every fix.

## Harvest format 3 (summary)

```
{"format": 3,
 "creator": {handle, user_id, avatar_url, banner_url},
 "crawl":   {crawled_at, pages, song_count, complete, stopped_reason, comment_failures},
 "songs":   [{id, title, url, handle, created_at, duration_seconds, is_public,
              display_tags, lyrics, caption,
              generation: {style, excluded_styles, model_name, type, task,
                           cover_clip_id, edited_clip_id, make_instrumental,
                           is_remix, has_vocal},
              art:   {cover_image_url, cover_image_large_url, cover_video_url},
              media: {video_url, audio_streams},
              stats: {play_count, upvote_count, comment_count},
              comments: [{id, author_name, author_handle, author_user_id,
                          created_at, text, likes, track_timestamp,
                          reply_count, replies: [...]}] | null,
              comments_error (only when comments is null),
              comments_total}]}
```

- `lyrics` is Suno's `metadata.prompt`, whole. `caption` is the creator's note; `generation.style` is the style prompt. Neither is lyrics.
- `art.cover_video_url` is a video. The two other `art` fields are still images.
- `crawl.complete` is true only when the feed reached the end of the catalog.
- The full field table, with each Suno source, is in `suno-crawl/README.md`. A change to the format bumps `FORMAT` in `suno_crawl.py` and `HARVEST_FORMAT` in `aethr_post.py` together.

## Common requests

**"Pair this WAV with this song"** (so the viewer can play it):
1. Find the song in the harvest by the title, Suno link or id the user gives. If several songs share the title, show their ids, `created_at` and `duration_seconds` and ask which one.
2. Add the line `<wav path><TAB><song id>` to the user's matches file, or create one. Leave the other lines as they are.
3. Rebuild the page: `python3 suno-crawl/make_viewer.py HARVEST.json --matches matches.tsv [--wav-dir DIR]`. It updates the same page in place.

**"Upload this WAV for song X"**: `aethr_post.py post track.wav --harvest HARVEST.json [--suno-id ID] --dry-run`, show the user the match, then run it again without `--dry-run`. Add `--publish` if the user wants it public.

**"Add the Suno info to my track X"** (the track is already on AethrMusik): `aethr_post.py attach "X" --harvest HARVEST.json [--suno-id ID] --dry-run`, then again without `--dry-run`.

## Rules

1. **Standard library only.** No third-party packages, in the programs or the tests.
2. **Each file by what it is.**

   | File | Rule |
   |---|---|
   | Harvest JSON | A dated record that takes a while to make: never overwritten. A new crawl takes the next free name (`_2`, `_3`, ...) via `suno_crawl.create_new()`. |
   | Matches TSV | The user's pairings: add or change lines when the user asks. |
   | Viewer HTML | Built from the harvest and matches: rebuilt in place. `make_viewer.py` replaces only a page it made; any other file at that path is kept. |
   | Audio files | The user's audio: read, never modified. |
3. **No caps or limits nobody asked for.** No song cap, page cap, slug chop, track-list cap, title truncation or `[:N]` on data. Paging runs until the server says it is done. The only limits are security and being a good client of Suno and AethrMusik, and each is named in the code and README where it applies: Suno's handle rule (3 to 40 letters, digits or `_`, checked before any request), Suno's page size of at most 50, the 10 replies the song page asks for at a time, the random pause, AethrMusik's 10 MB cover limit, and https-only covers and upload addresses. The network timeouts are 90 s (Suno), and 120 s and 600 s (AethrMusik requests and the WAV upload).
4. **Never upload a video as an image.** The cover comes only from `art.cover_image_large_url` / `art.cover_image_url`, never from `cover_video_url` or `media.*`, and its bytes must sniff as JPEG, PNG or WebP.
5. **Never store a caption or style prompt as lyrics.** `tracks.lyrics` gets the harvest's `lyrics` field unchanged, or nothing.
6. **Never invent data fields.** Before adding or renaming a field, check it against real Suno data (a live response or a real fixture in `suno-crawl/fixtures/`) and against the site's current app bundle for AethrMusik. Record where it was checked and when. A test (`test_no_invented_fields`) guards the song record.
7. **Keep the random pause** between Suno requests (`pause()`: 0.9 to 1.3 s, never shorter). The live check uses it too.
8. **Dry-run first.** Run `post` and `attach` with `--dry-run`, show the user what would be sent, then run it for real.
9. **Keep credentials out of output.** Never print the password or the bearer token, in code, logs, tests or error messages. Tests use temporary credential files. The Supabase URL and `sb_publishable_` key in `aethr_post.py` are the site's public browser config: keep them.
10. **Treat scraped data as untrusted.** In the viewer: JSON in `<script>` with `<` escaped, text only via `textContent`, URLs only when `http(s)://`. In requests: ids are quoted as one path segment (`suno_crawl.segment()`), and AethrMusik upload addresses must be `https`.
11. **Version every change.** One version for the repository, `MAJOR.MINOR.PATCH`, in `__version__` in each of the four programs (`scripts/check.sh` fails if they differ). A new feature raises MINOR and a fix raises PATCH. Add a `CHANGELOG.md` entry and tag the commit `vX.Y.Z`. A change to the harvest layout also raises `FORMAT` in `suno_crawl.py` and `HARVEST_FORMAT` in `aethr_post.py`.

## Fixtures

`suno-crawl/fixtures/` holds real Suno responses. Other commenters' names, handles and text are replaced with placeholders. Keep it that way when adding fixtures. Local harvests, credentials and audio are ignored by `.gitignore`. Keep them out of commits.
