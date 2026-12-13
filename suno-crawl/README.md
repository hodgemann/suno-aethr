# suno-crawl

Harvests one public Suno creator catalog (titles, covers, lyrics, description prompts, style tags, durations, dates, stream URLs) with no login and no API key. Point it at any public handle.

Standard library only.

## Usage

```bash
python3 suno_crawl.py --handle <handle>
python3 suno_crawl.py --handle <handle> --out /tmp/catalog.json --page-size 50
python3 suno_crawl.py --handle <handle> --max-pages 2
```

`--handle` is required. There is no default creator.

The default output file is `suno-<handle>-<YYYYMMDD>.json` in the current directory. Pass `--out` to choose another path. An existing file is never replaced: a second run on the same path writes `..._2.json`, then `..._3.json`, and the program prints the name it used.

## Output

```
{
 "format": 2,
 "creator": {"handle", "user_id", "avatar_url", "banner_url"},
 "crawl":   {"crawled_at", "pages", "song_count", "complete", "stopped_reason"},
 "songs":   [ ...one record per song... ]
}
```

- `creator.avatar_url` is the profile picture. `creator.banner_url` is the profile banner, which Suno calls `cover_photo_url`. Either is null when the profile page has none.
- `crawl.complete` is true only when the feed reported the end of the catalog. A page that fails, or a `--max-pages` stop, writes the songs read so far with `complete: false` and the reason in `stopped_reason`. A failed crawl also exits with status 1.

## How it works

- The profile page (`https://suno.com/@<handle>`) server-renders the first song cards only, so the script reads the creator's `user_id` (a UUID), `avatar_image_url`, and `cover_photo_url` from the profile's embedded payload. The banner lives on the profile record beside that handle. Song cards repeat the avatar and do not carry the banner.
- It then pages the catalog through Suno's own client endpoint, anonymously: `POST https://studio-api.prod.suno.com/api/unified/feed` with `{feed_id:"user_songs", target_user_id, page_size<=50, sort_by:"created_at", cursor}`. `next_cursor` drives pagination.
- The first page is checked against the handle. If none of its songs is by that handle, the `user_id` read from the page was someone else's. The program then stops without writing a file and asks for `--user-id`.
- `audio_url` in the feed is the literal `/api/forbidden` string. Suno closed public MP3s. The stream URL lives in `media_urls`. Anonymous GETs of those URLs return bytes that are not a plain audio file, so they play inside Suno's own player. Do not expect a downloaded `media_urls` response to be a playable m4a.

## Song record

Each field is named for what it holds. The Suno source field is on the right.

| Field | Suno source | What it is |
|---|---|---|
| `id`, `title`, `handle`, `created_at`, `is_public` | same names | The song and its creator. `title` is complete. |
| `url` | built from `id` | `https://suno.com/song/<id>` |
| `duration_seconds` | `metadata.duration` | Length in seconds. |
| `display_tags` | `display_tags` | The short style tags shown on the song card. |
| `lyrics` | `metadata.prompt` | The lyrics, as Suno stores them. |
| `generation.description_prompt` | `metadata.gpt_description_prompt` | The simple-mode description. It is not lyrics. |
| `generation.style` | `metadata.tags` | The style text the song was generated from. |
| `generation.excluded_styles` | `metadata.negative_tags` | The styles excluded from generation. |
| `generation.model_name` | `model_name` | The Suno model. |
| `generation.is_remix`, `generation.has_vocal` | `metadata.is_remix`, `metadata.has_vocal` | Suno's flags. |
| `art.cover_image_url` | `image_url` | The still cover. |
| `art.cover_image_large_url` | `image_large_url` | The large still cover. It is null when Suno has none and is never filled from the small one. |
| `art.cover_video_url` | `video_cover_url` | The animated cover. It is a video, not an image. |
| `media.video_url` | `video_url` | The song's video. |
| `media.audio_streams` | `media_urls[].url` | Suno's player streams. See above: these are not plain audio files. |
| `stats.play_count`, `stats.upvote_count`, `stats.comment_count` | same names | Counts at crawl time. |

## Caveats

- The endpoint is Suno's internal client API. It is undocumented. It can change without notice. If it breaks, re-check the profile page's network calls.
- Public catalog only. Private songs, unlisted songs, and library-only fields are out of scope.
- The script sleeps 1 second between pages. It keeps requesting pages until the catalog ends. Pass `--max-pages N` only when you want to stop early. `--page-size` defaults to 50 and cannot be higher, because the endpoint rejects a larger page.
- Tests (no network): `python3 -m unittest -v test_suno_crawl` from this directory.
- Titles in the feed are complete. Profile grids truncate long titles, so use the JSON as the name source.

