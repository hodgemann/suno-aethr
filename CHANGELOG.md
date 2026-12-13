# Changelog

One version for the whole repository, `MAJOR.MINOR.PATCH`, shown by each program's `--version`. Below 1.0 the tools rely on Suno's and AethrMusik's undocumented internals. A new feature or a new harvest format raises MINOR, and a fix raises PATCH. Each version is a local git tag `vX.Y.Z`. Versions up to 0.6.1 were assigned afterwards to the commits named.

The harvest file carries its own `format` number. It changes only when the JSON layout changes.

## 0.8.1

- The viewer's player has a volume control: a slider with the level in percent, and a mute button. It starts at 40% each time the page is opened.

## 0.8.0

- `aethr_post.py post` accepts the audio formats the site's own upload map takes: mp3, wav/wave, m4a/m4b/mp4, aac, flac, ogg/oga/opus. The MIME type and the uploaded object's extension follow the file, as the site's flow does; aiff and webm are not in the site's upload map. Duration is read from the file itself (WAV header, MP3 frames with the Xing/Info/VBRI frame count when present, FLAC STREAMINFO, Ogg granule position, MP4 mvhd, ADTS frame count), standard library only. An unsupported ending stops before login. Map checked against `App-DT_O5O0W.js` on 2026-12-13.
- The viewer pairs any audio file, not only WAV: the docs, help and the player's error message say audio; `--wav-dir` keeps its name.

## 0.7.1

- `aethr_post.py` accepts `-h` and `--help`: it prints the usage and exits 0, like the other three programs, without reading credentials or logging in.

## 0.7.0

- `aethr_post.py attach`: add the Suno cover and lyrics from a harvest to a track that is already on AethrMusik, without uploading the audio again. It fills or updates only those fields, and `--dry-run` shows each change first. Written by Qwen Code, reviewed by Claude Code.
- `post`, `attach` and `publish` take several files or tracks. `--title` and `--suno-id` go with a single one. Every file is checked to exist before anything is sent.
- `make_viewer.py` rebuilds its page in place, so a new WAV pairing shows up in the page already in use. It replaces only a page it made itself.
- `--version` on every program; `scripts/check.sh` checks that the four agree and that this file has an entry for the version.
- `AGENTS.md`: a "Common requests" section (pair a WAV with a song, post a WAV for a song, add Suno info to a posted track), a per-file rule in place of a blanket "never write" rule, and a versioning rule. Rules about one particular machine were removed.
- Fix: a test could fail at random when a temporary folder name contained `mp4`.

## 0.6.1 (6360963)

- The scraper checks a handle against Suno's rule (3 to 40 letters, digits or `_`) before any request, and `@name` is accepted.

## 0.6.0 (b44b7b9)

- `AGENTS.md` and `CLAUDE.md` for coding agents, and `scripts/check.sh`, which runs every check.
- Security: every word on `aethr_post.py`'s command line is checked before login, so a misspelt `--dry-run` no longer uploads for real. The bearer token is not sent to another host on a redirect, and https never redirects to http. Covers and upload addresses must be https. No refresh token or signed upload URL appears in error output. There is a warning for a credentials file that others can read.
- The output name is claimed when the file is created, so two runs never lose each other's output. A repeated feed cursor ends the crawl as incomplete. Ids are quoted into URLs. The viewer fills its template in one pass.

## 0.5.0 (94964f7), harvest format 3

- Comments and replies on every song; `verify_harvest.py` (offline and `--live`); `make_viewer.py`, an HTML viewer with optional playable WAVs.

## 0.4.0 (7d3c7bd), harvest format 2

- The harvest is sectioned (`creator`, `crawl`, `songs`), and every field is named for what it holds.

## 0.3.1 (cd2364c)

- Lyrics are recorded at scrape time (`metadata.prompt`) and sent as they are, never guessed.

## 0.3.0 (9428fec)

- `aethr_post.py --harvest` attaches the matched Suno song's still cover and lyrics when posting.

## 0.2.2 (745f0be)

- No track-list cap and no slug-length chop. (Followed by a README wording fix, f4ace76.)

## 0.2.1 (6ace4db)

- The scraper reads the whole catalog unless `--max-pages` is given.

## 0.2.0 (62462c6)

- The harvest records the creator's avatar and profile banner.

## 0.1.1 (b466117)

- The unfinished WAV matcher is removed (after a README note, 9c7f8e5).

## 0.1.0 (1f312bc)

- First version: the Suno catalog scraper and the AethrMusik uploader.
