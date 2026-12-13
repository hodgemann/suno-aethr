# suno-crawl

Harvests one public Suno creator catalog (titles, covers, lyrics or prompt, style tags, durations, dates, stream URLs) with no login and no API key. Point it at any public handle.

Standard library only.

## Usage

```bash
python3 suno_crawl.py --handle <handle>
python3 suno_crawl.py --handle <handle> --out /tmp/catalog.json --page-size 50
python3 suno_crawl.py --handle <handle> --max-pages 40
```

`--handle` is required. There is no default creator.

The JSON is `{handle, user_id, crawled_at, count, songs:[...]}`. The default output file is `suno-<handle>-<YYYYMMDD>.json` in the current directory. Pass `--out` to choose another path. A later run that uses the same path replaces that file.

## How it works

- The profile page (`https://suno.com/@<handle>`) server-renders the first song cards only, so the script reads the creator's `user_id` (a UUID) from the profile's embedded payload.
- It then pages the catalog through Suno's own client endpoint, anonymously: `POST https://studio-api.prod.suno.com/api/unified/feed` with `{feed_id:"user_songs", target_user_id, page_size<=50, sort_by:"created_at", cursor}`. `next_cursor` drives pagination.
- Per song it keeps: id, Suno URL, title, created_at, duration (seconds), display and full style tags, negative tags, lyrics or prompt text, cover URLs (`image_large_url`, base `image_url`, video cover), video URL, m4a stream URLs from `media_urls`, model name, remix and vocal flags, and play, upvote, and comment counts.
- `audio_url` in the feed is the literal `/api/forbidden` string. Suno closed public MP3s. The stream URL lives in `media_urls`. Anonymous GETs of those URLs return bytes that are not a plain audio file, so they play inside Suno's own player. Do not expect a downloaded `media_urls` response to be a playable m4a.

## Per-song fields

`id, title, url, created_at, duration_seconds, style_tags, style_tags_full, negative_tags, lyrics_prompt, cover_url, cover_url_base, video_cover_url, video_url, audio_streams, model_name, is_remix, has_vocal, play_count, upvote_count, comment_count, is_public, handle`

## Caveats

- The endpoint is Suno's internal client API. It is undocumented. It can change without notice. If it breaks, re-check the profile page's network calls.
- Public catalog only. Private songs, unlisted songs, and library-only fields are out of scope.
- The script sleeps 1 second between pages. `--max-pages` defaults to 40. Pass another `--max-pages` to raise or lower that. `--page-size` defaults to 50 and cannot be higher, because the endpoint rejects a larger page.
- Titles in the feed are complete. Profile grids truncate long titles, so use the JSON as the name source.

## wav_suno_match.py

This is the WAV crawler, and it still needs work. It does not fetch audio from Suno. It walks a local folder and guesses which file is which catalog song, mostly from duration. A matching title only raises confidence. Renames, duration piles, and weak file dates are normal, and a proposal can still be the wrong file. The rules further down are the current noise filters, not a finished matcher. Check the report by ear. The unit tests use synthetic songs. They do not stand in for a catalog full of collisions.

It writes a report, a song-first upload plan, and an interactive review page. A filled radio on that page is your decision, and the matcher does not see it until `review_locks.py` turns the export into TSV locks. `--copy-dir` deletes copied WAVs that later fall out of the keep set. `--no-cull` leaves them in place and still writes the list.

```bash
python3 wav_suno_match.py --wav-dir /path/to/wavs \
    [--harvest suno-<handle>-<date>.json] \
    [--report-out report.md] [--json-out results.json] \
    [--plan-out plan.md] [--plan-json-out plan.json] \
    [--copy-dir /path/to/copies] [--copy-missing] [--no-cull] \
    [--manifest copy-manifest.tsv] \
    [--aethr-private titles.txt] [--html-out review.html] \
    [--mtimes mtimes.json] [--confirmed confirmed.tsv] \
    [--no-source no-source.tsv] \
    [--dur-exact 0.5 --dur-match 3 --dur-near 5 --tie-eps 0.15 --short-tol 0.5] \
    [--from-json results.json]
```

If `--harvest` is omitted, the newest `suno-*.json` in the current directory is used.

- Scans the top level of `--wav-dir` only. Subfolders are ignored. The folder is read-only: nothing in it is modified.
- Durations come from WAV headers (stdlib `wave`, with a manual RIFF fmt/data fallback for float and extensible encodings that `wave` rejects).

### Matching model

**Duration alone is the primary key.** People rename tracks when publishing, so a filename often matches nothing in the catalog. A title hit raises confidence and is never required. A title hit with no duration support is a different recording (a local mix), never a match. Title normalization strips trailing `+` emphasis markers, parenthesized numeric take numbers, bracketed local markers, case, and punctuation. A relaxed pass also drops mix and edit groups and compares base titles only. Trailing `+` runs are visual emphasis, not version numbers. They are stripped for comparison. A duration-only keep file carrying 4 or more of them gets a note that it looks emphasized. Among equal candidates the emphasized file is proposed first.

**Match strength.** A full-title hit (parenthesized mix names kept) outranks base-title-only hits (all parentheticals dropped). A full-title match excludes base-only candidates from its set instead of tying against them. That is what keeps `Song (Club Mix)` from tying against its sibling `Song (Radio Mix)`. The version-distinguishing parenthetical decides.

**Physical rule (`--short-tol`).** A WAV more than `--short-tol` seconds shorter than a published song cannot be that song's source. A download of the published render carries its length. Files longer than the song stay allowed (a later export, an added tail). The window is not zero: Suno's `duration_seconds` is a computed float measured on a different path than the WAV header, and a genuine download can read a few thousandths of a second short, so a strict `d >= 0` drops real matches. Genuine downloads sit at `|d| <= 0.5` seconds, while duration-coincidence noise spreads across the wider band. The default is `--dur-exact` (0.5). Pass `--short-tol 999` to switch the rule off. It runs before both the corroborated and the duration-only path, so `matched`, `probable`, `near-miss`, and `ambiguous` never propose a file that is too short for the song they name.

**Duration alternates.** The title-corroborated decision returns early, so a file whose filename matches song A is normally invisible as a duration candidate for song B, even when B sits inside the duration tier. Those pairs leave matching as a separate `alternates` field. They are never merged into `matches`, which would turn a resolved row into an ambiguous tie. The report, plan, and review card show them as "also duration-compatible (title points elsewhere) — not proposed". An alternate is listed only when it is listenable (a copy exists in `--copy-dir`) and its file date is not "distant". Dense duration clusters are capped per row (`MAX_ALTERNATE_ROWS`, 8); the rest stay in the results JSON. A `--confirmed` line naming an alternate pair is accepted and promotes that file to a real source for the song you picked.

**Relevance gate (report and plan).** A candidate row reaches the report, plan, or review page when you can act on it: a local copy exists to listen to, the file title resembles the song title, or the match is title-corroborated. A no-copy duration-only hit on an unrelated title is chance noise and is never listed. Songs whose only candidates were noise land in "no reviewable candidates".

**File dates are soft evidence, never a filter.** Compared with each candidate's `created_at`: 14 days or less is "consistent", 60 days or less is "plausible", beyond that is "distant". Supply recovered dates with `--mtimes` (JSON `{"mtimes": {filename: "YYYY-MM-DD"}}`). Without them, dates come from the folder scan or a previous results JSON.

**Evidence gate.** A duration-only proposal requires at least one candidate whose file date is inside the evidence window. A candidate set whose every member is "distant" is never proposed. The file falls through to title-only or unmatched.

**Lineage rule.** A file that predates a song's publish date by more than 60 days cannot be a download of it. Those candidates never win. A file whose every corroborated candidate predates it is an earlier local recording (listed as title-only). Files newer than their song are fine.

| bucket | meaning | keep set |
|---|---|---|
| matched | title and duration corroborated (exact at most `--dur-exact`, close at most `--dur-match`) | yes |
| probable | duration-only, dated: a unique hit, or a multi-hit set resolved to its best-dated candidate when that candidate's evidence tier strictly beats the next | yes |
| near-miss | corroborated, 3–5 s off (`--dur-near`): verify | yes |
| ambiguous | corroborated duration ties (`--tie-eps`), or duration-only multi-hits whose top candidates tie on evidence | yes |
| near-duration | dated song 3–5 s off, nothing closer | no (report only) |
| title-only | title matches but no duration candidate, or lineage-disqualified | no |
| unmatched | nothing | no |

Multi-hit resolution ranks candidates by file-date proximity, then absolute duration difference. Only same-tier ties go to the reviewer. A file more than `--short-tol` shorter than the song it would be proposed for is not proposed. It lands in `title-only` when the title matches, and `unmatched` otherwise.

### Inputs and outputs

- `--confirmed confirmed.tsv` — verified source matches, TSV `<wav filename><TAB><suno song id or url>`. `#` comments are allowed. Confirmed pairs are marked in every output, badged `confirmed ✓` on the review page, and promoted into the keep set even when the automatic tiers could not propose them.
- `--aethr-private` — one title per line, for example the titles from `aethr_post.py private`. Candidates that may already be uploaded are annotated, to catch duplicate uploads.
- `--no-source no-source.tsv` — songs you decided have no local source, TSV `<suno song id or url><TAB><date><TAB>reason`. A locked song gets plan status `no-source-decided`, a read-only section on the review page, its own headings in the plan and report, and a `no_source_decisions` block in the results JSON. The lock does not delete files. A locked song's candidates may still be another song's best proposal.
- Outputs: a markdown report; results JSON (every record carries its candidates with diffs, evidence tiers, and day deltas, plus file-level `evidence` and `confirmed`); a song-first upload plan (`--plan-out` / `--plan-json-out`); and optionally the review page.
- `--html-out review.html` writes the review page in decision order. Songs that need a pick come first. Players read the copies folder by relative path at 40% volume. No radio is preselected. The matcher's suggestion carries a dashed "matcher's proposal" badge. Picking a source shows the filename on the card and moves the card to "Decided". "skip" moves it back. Resolved songs follow as compact rows, then songs with no reviewable local candidates. Picks live in that browser's localStorage, keyed by song id and filename, under the output file's stem. Copy or Download writes JSON. Convert it with `review_locks.py`. Do not feed the JSON to `--confirmed` directly. Styling follows the Mondocraft dark-teal tokens.
- `--copy-dir /path/to/copies` copies the review and upload set (matched, probable, near-miss, ambiguous). Each run culls copies that fell out of the set. `--copy-missing` also copies keep-set files that have no local copy yet. That reads the repository and is opt-in.
- `--manifest copy-manifest.tsv` writes one row per WAV in `--copy-dir` (size, duration, dates, bucket, confidence, proposal, candidates, keep-set membership, physical-rule result, keep/cull/review).
- `--no-cull` reports the cull and deletes nothing. Every cull, real or dry, appends rows to `<copy-dir>/cull-log.tsv`. Only `.wav` files are cull candidates.
- `--from-json results.json` re-matches a previous run offline from stored WAV durations and the harvest. The repository is not touched unless `--copy-missing` is set. It inherits `copy_dir` from the previous JSON and culls that folder, so a scratch run must pass its own `--copy-dir` or `--no-cull`.
- A plain run only reads headers and writes the report. Nothing is copied.

### review_locks.py

The review page exports JSON (`[{suno_id, choice, source_wav, ...}]`). The matcher consumes TSV locks.

```bash
python3 review_locks.py --export review.json \
    --confirmed confirmed.tsv \
    --no-source no-source.tsv [--dry-run]
```

`choice "none"` becomes a `--no-source` line. A numeric choice becomes a `--confirmed` line (using the export's `source_wav`). `skip` records nothing. Lines are appended only when the song or file is not already locked. Existing TSVs are never rewritten.

### Tests

From this directory:

```bash
python3 -m unittest -v
```

Standard library only. The tests build their own fixtures in temporary directories. They do not read a harvest, a WAV folder, or a previous results file. A green run means the rules held on those fixtures. It does not mean the matcher is finished.

## wav_dedup.py

Groups WAV files that are the same recording by content, with no Suno reference audio. The catalog stream URLs are not plain audio for anonymous clients, so this compares local files with local files. It catches duplicate downloads and trimmed variants that duration and title matching cannot separate.

```bash
python3 wav_dedup.py --dir /path/to/copy-folder --out wav-dedup-groups.json
```

- Needs numpy and ffmpeg. The folder is only read.
- ffmpeg decodes to mono float PCM at 11025 Hz. Pairs within a duration band are compared by normalized cross-correlation: offset 0 for identical durations, and a capped start-offset search for trim variants. `--no-trims` skips that pass. Union-find builds the groups. The JSON records groups, per-pair scores, and a file-to-group map.
- `--ident-ncc` defaults to 0.98. `--trim-ncc` defaults to 0.92.

## With aethr-post

The harvested `cover_url` can feed an AethrMusik cover later (`POST /api/create-r2-upload` with `kind:"image"`). This package does not upload covers. Titles and durations are what `wav_suno_match.py` uses to line local WAV files up with Suno songs. Post a chosen WAV with `aethr-post/aethr_post.py` in this repository.
