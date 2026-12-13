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

The JSON is `{handle, user_id, avatar_image_url, cover_photo_url, crawled_at, count, songs:[...]}`. `avatar_image_url` is the creator's profile picture. `cover_photo_url` is the profile banner; that is Suno's name for it. Either is null when the profile page has no such image. The default output file is `suno-<handle>-<YYYYMMDD>.json` in the current directory. Pass `--out` to choose another path. A later run that uses the same path replaces that file.

## How it works

- The profile page (`https://suno.com/@<handle>`) server-renders the first song cards only, so the script reads the creator's `user_id` (a UUID), `avatar_image_url`, and `cover_photo_url` from the profile's embedded payload. The banner lives on the profile record beside that handle. Song cards repeat the avatar and do not carry the banner.
- It then pages the catalog through Suno's own client endpoint, anonymously: `POST https://studio-api.prod.suno.com/api/unified/feed` with `{feed_id:"user_songs", target_user_id, page_size<=50, sort_by:"created_at", cursor}`. `next_cursor` drives pagination.
- Per song it keeps: id, Suno URL, title, created_at, duration (seconds), display and full style tags, negative tags, lyrics (Suno's `metadata.prompt`) as `lyrics`, the simple-mode description (`metadata.gpt_description_prompt`) as `description_prompt`, cover URLs (`image_large_url`, base `image_url`, video cover), video URL, m4a stream URLs from `media_urls`, model name, remix and vocal flags, and play, upvote, and comment counts.
- `audio_url` in the feed is the literal `/api/forbidden` string. Suno closed public MP3s. The stream URL lives in `media_urls`. Anonymous GETs of those URLs return bytes that are not a plain audio file, so they play inside Suno's own player. Do not expect a downloaded `media_urls` response to be a playable m4a.

## Per-song fields

`id, title, url, created_at, duration_seconds, style_tags, style_tags_full, negative_tags, lyrics, description_prompt, cover_url, cover_url_base, video_cover_url, video_url, audio_streams, model_name, is_remix, has_vocal, play_count, upvote_count, comment_count, is_public, handle`

## Caveats

- The endpoint is Suno's internal client API. It is undocumented. It can change without notice. If it breaks, re-check the profile page's network calls.
- Public catalog only. Private songs, unlisted songs, and library-only fields are out of scope.
- The script sleeps 1 second between pages. It keeps requesting pages until the catalog ends. Pass `--max-pages N` only when you want to stop early. `--page-size` defaults to 50 and cannot be higher, because the endpoint rejects a larger page.
- Titles in the feed are complete. Profile grids truncate long titles, so use the JSON as the name source.

