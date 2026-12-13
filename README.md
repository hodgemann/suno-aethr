# A public Suno catalog scraper and an AethrMusik uploader

Two programs. One reads a public [Suno](https://suno.com) creator catalog. The other posts one WAV to [AethrMusik](https://aethrmusik.com). Both use only the Python standard library.

The scraper needs no API key. The uploader's password stays in a credentials file outside this repository.

## Harvest a public catalog

`suno-crawl/suno_crawl.py` reads a creator id from `https://suno.com/@<handle>` and pages `POST https://studio-api.prod.suno.com/api/unified/feed`. It is anonymous. It records metadata for the public catalog. It does not download song files. It sleeps 1 second between pages and keeps going until the catalog ends. Pass `--max-pages N` only to stop early. `--page-size` defaults to 50, which is as large as that endpoint accepts.

`--handle` is required. There is no default creator.

```bash
python3 suno-crawl/suno_crawl.py --handle <handle>
python3 suno-crawl/suno_crawl.py --handle <handle> --out /tmp/catalog.json --page-size 50
```

The default output is `suno-<handle>-<YYYYMMDD>.json` in the current directory. An existing file is never replaced; a repeat run writes `_2`, `_3`, and so on. The JSON has three sections. `creator` holds the handle, user id, avatar URL and banner URL. `crawl` holds when the crawl ran and whether it reached the end of the catalog. `songs` holds one record per song, with `lyrics` kept apart from the simple-mode `generation.description_prompt` and still covers kept apart from the cover video. It is catalog metadata only. Suno does not serve those songs as plain audio files to an anonymous client.

Details are in [suno-crawl/README.md](suno-crawl/README.md).

## Post one WAV to AethrMusik

`aethr-post/aethr_post.py` follows the site's own single-track flow: a Supabase password grant, `POST /api/create-r2-upload`, a private release, and a private track. Pass `--publish` only when the track should become public. Without it, both rows stay private.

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
```

`--harvest` links the two tools. The uploader finds the harvest song whose title matches the post, or the one named by `--suno-id`. It uploads that song's still cover image through the site's own image upload and sends the song's `lyrics` to the track's `lyrics` field. The scraper keeps lyrics apart from the simple-mode description prompt, and the description is never sent as lyrics. The cover video is never used. The harvest holds metadata and image URLs only. The WAV you post is your own file, and neither tool downloads Suno audio. If nothing matches, or there is no still image or no lyrics, the post goes on with a gradient cover and no lyrics, and the program says which of these happened.

The site's public Supabase URL and publishable client key are in `aethr_post.py`, from the site's own app bundle, so the tool can sign in. The password is not in this repository.

Details are in [aethr-post/README.md](aethr-post/README.md).

## License

Apache License, Version 2.0. See [LICENSE](LICENSE).
