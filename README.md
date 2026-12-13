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

The default output is `suno-<handle>-<YYYYMMDD>.json` in the current directory. The JSON is catalog metadata, plus the creator's avatar URL and profile banner URL (`cover_photo_url`). Suno does not serve those songs as plain audio files to an anonymous client.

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
```

The site's public Supabase URL and publishable client key are in `aethr_post.py`, from the site's own app bundle, so the tool can sign in. The password is not in this repository.

Details are in [aethr-post/README.md](aethr-post/README.md).

## License

Apache License, Version 2.0. See [LICENSE](LICENSE).
