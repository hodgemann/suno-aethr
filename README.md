# A public Suno catalog scraper and an AethrMusik uploader

Two tools. One reads a public [Suno](https://suno.com) creator catalog. The other posts tracks to [AethrMusik](https://aethrmusik.com). Both use only the Python standard library.

![The viewer page: creator header, search, filters, and a card per song](docs/viewer-example.jpg)

*The page make_viewer.py creates from a harvest — one self-contained HTML file, opened in a browser.*

The scraper needs no API key. The uploader's password stays in a credentials file outside this repository.

## Harvest a public catalog

`suno-crawl/suno_crawl.py` reads a creator id from `https://suno.com/@<handle>` and pages `POST https://studio-api.prod.suno.com/api/unified/feed`. It is anonymous. It records metadata for the public catalog. It does not download song files. It also records every comment and reply on each song. Between requests it pauses a random 0.9 to 1.3 seconds, and it keeps going until the catalog ends. Pass `--max-pages N` only to stop early. `--page-size` defaults to 50, which is as large as that endpoint accepts.

`--handle` is required. There is no default creator. A handle that breaks Suno's own rule (3 to 40 letters, digits or `_`) is refused before any request is sent.

```bash
python3 suno-crawl/suno_crawl.py --handle <handle>
python3 suno-crawl/verify_harvest.py suno-<handle>-<YYYYMMDD>.json --live
python3 suno-crawl/make_viewer.py suno-<handle>-<YYYYMMDD>.json [--matches matches.tsv --wav-dir /path/to/wavs]
```

The default output is `suno-<handle>-<YYYYMMDD>.json` in the current directory. An existing file is never replaced; a repeat run writes `_2`, `_3`, and so on. The JSON has three sections. `creator` holds the handle, user id, avatar URL and banner URL. `crawl` holds when the crawl ran and whether it reached the end of the catalog and fetched every comment. `songs` holds one record per song: the complete lyrics, the creator's caption, the short style text and the full style prompt, still covers apart from the cover video, counts, and comments with their replies. It is catalog metadata only. `verify_harvest.py` checks a scrape, and `make_viewer.py` turns it into one HTML page to browse, with playable audio when you pass a matches file; running it again rebuilds the same page. Suno does not serve those songs as plain audio files to an anonymous client.

Details are in [suno-crawl/README.md](suno-crawl/README.md).

## Post tracks to AethrMusik

`aethr-post/aethr_post.py` follows the site's own upload flow: one Supabase password grant, then for each file `POST /api/create-r2-upload`, a private release, and a private track. The audio formats are the site's own upload map: mp3, wav/wave, m4a/m4b/mp4, aac, flac, ogg/oga/opus. Pass `--publish` only when the track should become public. Without it, both rows stay private.

Create `~/.config/aethrmusik/credentials` and set its mode to 600:

```
email=
password=
artist_name=
```

```bash
python3 aethr-post/aethr_post.py list
python3 aethr-post/aethr_post.py post /path/to/track.wav --dry-run
python3 aethr-post/aethr_post.py post /path/to/track.wav --title "Track title"
python3 aethr-post/aethr_post.py post /path/to/track.wav --harvest suno-<handle>-<date>.json --dry-run
python3 aethr-post/aethr_post.py attach "Track title" --harvest suno-<handle>-<date>.json --dry-run
```

`post`, `attach` and `publish` take several files or tracks at once. `attach` adds a harvest song's cover and lyrics to a track that is already on the site, without uploading the audio again. Every program prints its version with `--version`; see [CHANGELOG.md](CHANGELOG.md).

`--harvest` links the two tools. For each file, the uploader finds the harvest song with the same title, or the one named by `--suno-id`. It uploads that song's still cover image through the site's own image upload and sends the song's `lyrics` to the track's `lyrics` field. The scraper keeps lyrics apart from the creator's caption and the style prompt, and neither is sent as lyrics. The cover video is never used. The harvest holds metadata and image URLs only. The audio you post is your own file, and neither tool downloads Suno audio. If no song has the post's title, or the song has no still image or no lyrics, the post goes on with a gradient cover and no lyrics, and the program says which of these happened. A `--suno-id` that is not in the harvest, or a title shared by several songs, stops the post before anything is sent.

The site's public Supabase URL and publishable client key are in `aethr_post.py`, from the site's own app bundle, so the tool can sign in. The password is not in this repository.

Details are in [aethr-post/README.md](aethr-post/README.md).

## Checks, and working on the code

```bash
scripts/check.sh                          # compile every .py and run both test suites, offline
scripts/check.sh suno-<handle>-<date>.json # ... and verify that harvest, offline
scripts/check.sh suno-<handle>-<date>.json --live   # ... and compare its lyrics with Suno
```

[AGENTS.md](AGENTS.md) holds the repository's rules and how to run every tool and test. Coding agents (Claude Code, Codex, Qwen Code, Grok Build) read it, and [CLAUDE.md](CLAUDE.md) includes it so Claude Code reads the same file.

## License

Apache License, Version 2.0. See [LICENSE](LICENSE).
