# suno-crawl

Records one public Suno creator catalog with no login and no API key: every song's title, lyrics, styles, covers, dates, counts, the creator's caption, and every comment and reply. It records metadata only. It does not download song files.

Standard library only. Three programs:

- `suno_crawl.py` scrapes a catalog into one JSON file.
- `verify_harvest.py` checks a finished scrape, and with `--live` compares every song's lyrics with its Suno page.
- `make_viewer.py` turns a scrape into one HTML page to browse it, with playable audio when you have them.

## Usage

```bash
python3 suno_crawl.py --handle <handle>
python3 verify_harvest.py suno-<handle>-<YYYYMMDD>.json --live
python3 make_viewer.py suno-<handle>-<YYYYMMDD>.json
python3 make_viewer.py suno-<handle>-<YYYYMMDD>.json --matches matches.tsv --wav-dir /path/to/wavs
```

`--handle` is required. There is no default creator. `@name` and `name` both work. A handle is checked before anything is sent: it must be 3 to 40 letters, digits or `_`, Suno's own handle rule (the pattern `^[a-zA-Z0-9_]{3,40}$` in suno.com's app code, read 2026-12-13). Anything else stops the program with a message, and no request is made. Other options: `--out PATH`, `--page-size N` (1 to 50, default 50, Suno's maximum), `--max-pages N` to stop early, and `--user-id UUID` if the profile page gives the wrong id.

The default output is `suno-<handle>-<YYYYMMDD>.json` in the current directory. An existing file is never replaced: a second run writes `..._2.json`, then `..._3.json`, and the program prints the name it used. The name is claimed when the file is created, so two runs finishing at the same moment get different names and neither loses its work. A harvest is a dated record that takes a while to make, so it is never overwritten.

Between requests the scraper pauses a random 0.9 to 1.3 seconds, so the gaps are not all the same.

## Output (format 3)

```
{
 "format": 3,
 "creator": {"handle", "user_id", "avatar_url", "banner_url"},
 "crawl":   {"crawled_at", "pages", "song_count", "complete", "stopped_reason", "comment_failures"},
 "songs":   [ ...one record per song... ]
}
```

- `creator.banner_url` is the profile banner, which Suno calls `cover_photo_url`.
- `crawl.complete` is true only when the feed reported the end of the catalog. A failed page, a feed cursor that repeats, or a `--max-pages` stop records `complete: false` with the reason. A song whose comments could not be fetched has `comments: null` and `comments_error`, and is counted in `comment_failures`. Either failure makes the scraper exit with status 1 after writing the file.

## Song record

Each field is named for what it holds. The Suno source is on the right. These were checked against the @hodgemann catalog and its song pages on 2026-12-13.

| Field | Suno source | What it is |
|---|---|---|
| `id`, `title`, `handle`, `created_at`, `is_public` | same names | The song and its creator. `title` is complete. |
| `url` | built from `id` | `https://suno.com/song/<id>` |
| `duration_seconds` | `metadata.duration` | Length in seconds. |
| `lyrics` | `metadata.prompt` | The complete lyrics, exactly as Suno stores them. Empty for a song with none. |
| `caption` | `caption` | The creator's note under the title on the song page, such as a dedication. Not lyrics. |
| `display_tags` | `display_tags` | The short style text the song page shows first under Styles. |
| `generation.style` | `metadata.tags` | The full style prompt. The page shows it after "More". |
| `generation.excluded_styles` | `metadata.negative_tags` | Excluded styles. The page lists them after the style prompt, each marked with "‑". |
| `generation.model_name` | `model_name` | The Suno model. |
| `generation.type` | `metadata.type` | How the song was made: `gen`, `edit_crop`, `edit_v3_export`, `concat_infilling`, `upsample`, … |
| `generation.task` | `metadata.task` | `cover`, `artist_consistency`, `artist_cover`, … or null. |
| `generation.cover_clip_id`, `generation.edited_clip_id` | same in `metadata` | The source song of a cover or an edit. The page shows it under "Made from", or "Private song" when it is not public. Null when there is none; Suno writes an all-zero id for that. |
| `generation.make_instrumental` | `metadata.make_instrumental` | When true and `lyrics` is empty, the page shows "[Instrumental]" as the lyrics. |
| `generation.is_remix`, `generation.has_vocal` | same in `metadata` | Suno's flags. `has_vocal` does not tell whether a song has lyrics: songs with full lyrics carry `false`. |
| `art.cover_image_url` | `image_url` | The still cover. |
| `art.cover_image_large_url` | `image_large_url` | The large still cover. Never filled from the small one. |
| `art.cover_video_url` | `video_cover_url` | The animated cover. A video, not an image. |
| `media.video_url` | `video_url` | The song's video. |
| `media.audio_streams` | `media_urls[].url` | Suno's player streams. They are not plain audio files. |
| `stats.play_count`, `stats.upvote_count`, `stats.comment_count` | same names | Counts at crawl time. `comment_count` counts top-level comments. |
| `comments` | the song page's comment calls | Every comment, oldest page first as Suno sends it, each with all its replies. |
| `comments_total` | the comments call's `total_count` | Suno's own number of comments. The song card's `stats.comment_count` can be stale, for example after a comment was deleted. |

Each comment: `id`, `author_name`, `author_handle`, `author_user_id`, `created_at` (UTC), `text`, `likes`, `track_timestamp` (the second of the song it is pinned to, or null), `reply_count`, and `replies`. A reply has the same fields without `reply_count` and `replies`. Suno's replies are one level deep.

## How it works

- The profile page (`https://suno.com/@<handle>`) gives the creator's `user_id`, avatar and banner from its embedded data.
- The catalog comes from Suno's own client endpoint, anonymously: `POST https://studio-api.prod.suno.com/api/unified/feed` with `{feed_id:"user_songs", target_user_id, page_size, sort_by:"created_at", cursor}`, until `next_cursor` runs out.
- The first page is checked against the handle. If none of its songs is by that handle, the id was someone else's: the program stops without writing and asks for `--user-id`.
- Comments come from the calls the song page itself makes: `GET /api/gen/{song id}/comments` (paged by `nextCursor`), and for a comment with more replies than Suno sends inline, `GET /api/comment/{comment id}/replies` (paged by `replyContinuationToken`, 10 at a time as the page asks).
- `audio_url` in the feed is the literal `/api/forbidden`. Suno closed public MP3s.

## Verifying a scrape

`verify_harvest.py HARVEST.json` checks, without the network: the format, that the crawl reached the end, `song_count`, unique ids, that every song is the creator's, that every comment list matches `comments_total` and every reply list its `reply_count`, that every comment has an author and a time, and that no still-cover field is a video.

`--live` also opens every song's Suno page, with the same random pause, and checks that the page carries exactly the harvested lyrics: in its lyrics box when the page renders one, otherwise in its embedded data. A long song page may only show part of the lyrics until you scroll; the harvest holds them whole.

It prints each problem and exits with status 1 when there is any. A song card count that differs from `comments_total` is printed as a NOTE, not a failure: it is Suno's own stale count.

The page stores long lyrics (about 1,000 characters and up) in a separate text block and puts only a reference in their place. The live check follows those references, so long lyrics are compared in full.

## Viewer

`make_viewer.py HARVEST.json` writes `HARVEST.html` next to it: one file, no server. Run it again after changing the matches file and it rebuilds that same page, so the page you have open picks up the change on reload. It replaces only a page it made itself. Any other file at that path is kept, and the page goes to `HARVEST_2.html`. It shows the creator header, a searchable and sortable grid of songs, and a page per song with the cover (the animated cover plays when there is one), Styles as Suno shows them (short text, "More" for the full prompt and excluded styles), the caption, the full lyrics, the details, and every comment with its replies, names, handles and times. Covers load from Suno's image servers when the page is opened.

![The viewer grid: creator header, search, filters, and a card per song](../docs/viewer-example.jpg)

*The page make_viewer.py creates from a harvest — one self-contained HTML file.*

`--matches FILE.tsv` adds playable music. Each line is `<audio path or filename><TAB><Suno song id or URL>`. A bare filename is joined to `--wav-dir`. The audio files are never opened, listed or checked when the page is made, and every player loads nothing until you press play, so opening the page does not touch the drive they are on. The player bar has previous, play/pause and next, a seek bar, and a volume slider with a mute button; the volume starts at 40% each time the page is opened. Links are relative to the page, so they keep working when the page is opened through another path, for example from Windows through `\\wsl.localhost`.

The page treats the harvest as untrusted text. The data is embedded as JSON with every `<` escaped, so it cannot close its `<script>` tag. All text goes in with `textContent`, never as HTML. Image, video and "Open on Suno" links are used only when they start with `http://` or `https://`, so `javascript:` and `data:` links are dropped. Audio links are percent-encoded relative paths.

## Tests

No network, from this directory:

```bash
python3 -m unittest -v test_suno_crawl test_verify_harvest test_make_viewer
```

`fixtures/` holds real Suno data from the @hodgemann catalog: seven feed records chosen to cover the cases above, and one real comment thread. Other commenters' names, handles and text are replaced with placeholders.

## Caveats

- Each request times out after 90 seconds. A failed comment request is recorded on that song, and a failed feed page ends the crawl as incomplete. If Suno ever repeats a paging cursor, that song's comments are recorded as failed instead of looping. A repeated feed cursor ends the crawl as incomplete, and the songs read so far are written.
- Song and comment ids are URL-quoted as one path segment, so an id from the API or from a harvest file cannot steer a request to another path on Suno's host.

- The endpoints are Suno's internal client API. They are undocumented and can change without notice. If one breaks, re-check the song page's network calls.
- Public catalog only. Private songs, unlisted songs, and library-only fields are out of scope.
