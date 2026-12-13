# Suno catalog tools and an AethrMusik uploader

Two programs for reading one public [Suno](https://suno.com) creator catalog and for posting one WAV to [AethrMusik](https://aethrmusik.com).

The crawler and the matcher use only the Python standard library. The uploader does too. `wav_dedup.py` is the exception: it needs numpy and ffmpeg, and it only compares local WAV files with each other.

No API key is required to read a public Suno catalog. The AethrMusik password stays in a credentials file outside this repository.

## The WAV matcher still needs work

`wav_suno_match.py` is the WAV crawler. It walks a folder of files you already have and guesses which WAV belongs to which Suno song. Duration is the clue it trusts. A title match only raises confidence. Renames, shared lengths, and missing or distant file dates are ordinary, and the program will still hand you a proposal or a tie that someone has to hear. The short-file cutoff, the date window, the lineage rule, and the alternates list are the current attempt to thin that noise. They are unfinished.

This repository does not download Suno audio. `suno_crawl.py` writes catalog metadata. The stream URLs in that JSON play inside Suno's own player; an anonymous fetch of them is not a WAV. `wav_dedup.py` can compare local files by waveform. The matcher does not call it.

Treat the report and the review page as a queue to check by ear. A filled radio is a decision you made. The matcher learns it only after you export the JSON and run `review_locks.py`. The unit tests check the rules on synthetic songs. A real catalog still has to be read by a person. `--copy-dir` deletes copied WAVs that fall out of the keep set on a later run. Pass `--no-cull` to keep the files and still see that list.

## Harvest a public catalog

`suno-crawl/suno_crawl.py` reads a creator id from `https://suno.com/@<handle>` and pages `POST https://studio-api.prod.suno.com/api/unified/feed`. It is anonymous. It keeps public songs only. It sleeps 1 second between pages. `--max-pages` defaults to 40; pass another value to change that. `--page-size` defaults to 50, which is as large as that endpoint accepts.

`--handle` is required. There is no default creator.

```bash
python3 suno-crawl/suno_crawl.py --handle <handle>
python3 suno-crawl/suno_crawl.py --handle <handle> --out /tmp/catalog.json --page-size 50
```

The default output is `suno-<handle>-<YYYYMMDD>.json` in the current directory.

## Match local WAV files to that harvest

`suno-crawl/wav_suno_match.py` compares a folder of WAV files with a harvest. Duration is the primary key. A title match raises confidence and is not required. The WAV folder is read-only. `--short-tol` defaults to `--dur-exact` (0.5 seconds).

```bash
python3 suno-crawl/wav_suno_match.py --wav-dir /path/to/wavs \
    --harvest suno-<handle>-<date>.json \
    --report-out report.md --json-out results.json \
    --plan-out plan.md --html-out review.html
```

If `--harvest` is omitted, the matcher uses the newest `suno-*.json` in the current directory.

`review_locks.py` turns the review page's JSON export into append-only TSV locks. `wav_dedup.py` groups local WAV files that are the same recording.

Details, match buckets, and the review page are in [suno-crawl/README.md](suno-crawl/README.md).

```bash
cd suno-crawl && python3 -m unittest -v
```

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
