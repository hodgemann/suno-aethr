# aethr-post

Posts tracks to <https://aethrmusik.com> by the site's own upload flow. Standard library only. No browser automation.

Audio formats: mp3, wav/wave, m4a/m4b/mp4, aac, flac, ogg/oga/opus — the MIME types the site's own upload map accepts (`App-DT_O5O0W.js`, read 2026-12-13). The uploaded object is named and typed by the file's format, as the site's flow does. aiff and webm are known to the site but are not in its upload map. Duration is read from the file itself: WAV header, MP3 frames (the Xing/Info/VBRI frame count when present), FLAC STREAMINFO, Ogg granule position, MP4 mvhd, ADTS frame count. An unsupported ending stops before login.

The flow mirrors the site's app:

1. `POST {supabase}/auth/v1/token?grant_type=password` returns an access token and user id.
2. `POST https://aethrmusik.com/api/create-r2-upload` with `{fileName, contentType, size, kind: "audio"}` and the bearer token returns `{uploadUrl, publicUrl}`. The program PUTs the audio bytes to `uploadUrl`.
3. Insert a private `releases` row. `description` is the site's marker `"Uploaded for a radio show."`, `release_type` is `"single"`, and `visibility` is `"private"`.
4. Insert a `tracks` row: release id, title, slug, artist id, artist name, cover gradient, audio URL (also stored as the streaming and source URLs), source MIME, `transcoding_status: "ready"`, duration (`M:SS`), `track_number: 1`, empty tags, `visibility: "private"`.
5. `--publish` only: PATCH `visibility` to `"public"` on the release and the track.

With several files, one login is followed by steps 2–5 for each file.

With `--harvest`, a cover step runs before step 2, and both inserts can carry more fields:

- Cover: the matched song's still image is uploaded by the site's own cover flow. That is `POST /api/create-r2-upload` with `{kind: "image", folder: "covers", fileName, contentType, size, moderationImage}`, where `moderationImage` is the image as a data URL, followed by a PUT of the bytes. The returned `publicUrl` goes into `cover_image_url` on the release and on the track. `cover_gradient` is still set, as the site sets it too.
- Lyrics: the harvest song's `lyrics` field goes into the track's `lyrics` column, as it is. The site's Edit Track form writes that column, and the track page shows it.

These field names and calls were checked against the app bundle on 2026-12-13 (`App-DT_O5O0W.js` for the upload flow and the audio map; `EditTrackModal-BFQoX-rj.js` and `TrackDetailView-zKT50yEt.js` for the lyrics column).

The Supabase URL and the `sb_publishable_` client key in `aethr_post.py` are the site's public browser configuration, taken from the site's own app bundle. They stay in the program so a checkout can sign in. They are not a password.

## Setup

Create `~/.config/aethrmusik/credentials`, mode 600, with one `key=value` pair per line:

```
email=
password=
artist_name=
```

All three are required. The password never belongs in this repository or in a command line. Fill the file directly. If other users can read the file, the program prints a warning with the `chmod 600` to run; it still runs.

## Usage

```bash
python3 aethr_post.py list
python3 aethr_post.py private
python3 aethr_post.py post /path/to/track.wav --dry-run
python3 aethr_post.py post /path/to/track.mp3 --dry-run
python3 aethr_post.py post /path/to/track.wav [--title "Track title"] [--publish]
python3 aethr_post.py post /path/to/track.wav --harvest suno-<handle>-<date>.json --dry-run
python3 aethr_post.py post /path/to/track.wav --harvest suno.json [--suno-id <id-or-suno-url>]
python3 aethr_post.py post one.wav two.wav three.wav --harvest suno.json --dry-run
python3 aethr_post.py publish <id-or-title> [<id-or-title> ...]
python3 aethr_post.py attach <id-or-title> --harvest suno-<handle>-<date>.json --dry-run
python3 aethr_post.py attach <id-or-title> --harvest suno.json [--suno-id <id-or-suno-url>]
python3 aethr_post.py --version
python3 aethr_post.py --help
```

`post`, `attach` and `publish` take one or more files or tracks and handle each in turn. With several, each song is matched by its own title; `--title` and `--suno-id` name one song, so they go with a single file or track. Every file is checked to exist before anything is sent.

- `list` checks the login and prints the account's tracks with visibility. `list`, `private`, and `publish` keep requesting rows until the server returns a short page, so an account is not cut off at 50.
- `private` lists the account's private tracks with ids.
- `post` uploads the file and inserts the release and the track. Without `--publish` both stay private, so the rows can be checked in the site UI first. With `--publish`, both become public.
- `--title` replaces the title taken from the filename. Trailing `+` markers on the filename are stripped when the title is taken from the name.
- `--dry-run` prints what would be sent and does not upload or insert. With `--harvest` it also prints the matched song, the cover URL it would upload, and whether lyrics would be sent. It does not download the cover.
- `--harvest PATH` takes a JSON written by `suno-crawl/suno_crawl.py`. That JSON is catalog metadata only. Neither program downloads Suno audio, and the WAV you post is your own file. See *Cover art and lyrics from a Suno harvest* below.
- `--suno-id ID` picks the harvest song by its Suno id (or its `https://suno.com/song/<id>` URL) instead of by title. It needs `--harvest`.
- `publish <id-or-title>` sets an existing private track, and its release, to public. Ids come from `private`. Quote a title that has spaces.
- `attach <id-or-title> --harvest PATH` adds the matched Suno song's still cover and lyrics to a track already on the site, without re-uploading audio. `--harvest` is required; `--suno-id` and `--dry-run` work as with `post`. See *Attach Suno info to a track already on the site* below.

Every word on the command line is checked before the credentials file is read or anything is sent. An unknown option (such as a misspelt `--dry-run`), an option without its value, a file that does not exist, `--title` or `--suno-id` with several files or tracks, `attach` without `--harvest`, or extra words after `list` or `private`, stops the program with a message. Nothing is uploaded.

The audio file is whatever path you pass. The program reads that file and does not modify it. Duration comes from the file itself, per format (see the format list above).

`cover_gradient` is a CSS gradient chosen from a small palette. The site draws gradient covers when no image is uploaded. Without a harvest cover, `cover_image_url` is left unset.

## Cover art and lyrics from a Suno harvest

A post without `--harvest` gets a gradient cover, no lyrics, empty tags.

With `--harvest`, the post looks for its song in the harvest:

- **Match.** A song matches when its title equals the title the post will use. That is `--title`, or the filename with trailing `+` markers stripped. Case and repeated spaces are ignored. `--suno-id` matches by id instead. Suno often makes two songs with the same title. When more than one matches, the program stops before sending anything, lists their ids, and asks for `--suno-id`. An id that is not in the harvest, or that appears more than once, also stops it.
- **Cover.** The program uses the still image, `art.cover_image_large_url`, or else `art.cover_image_url`. It never uses `art.cover_video_url` or `media.video_url`, and it skips any URL that ends in a video extension. Only an `https` link is downloaded: the image is posted publicly under your name, so it must not travel over plain `http`, where anyone on the way could swap it. Every cover in a Suno harvest is `https`. The image must be a JPEG, PNG, or WebP of at most 10 MB, which is the site's own cover limit; reading stops just past that limit, so a larger file is refused without downloading it all. It is uploaded as it is, without resizing.
- **Lyrics.** The scraper records Suno's lyrics as `lyrics`, apart from the creator's `caption` and the style prompt. The uploader sends `lyrics` unchanged whenever it is not empty, and never sends the caption or the style.
- **Harvest format.** The uploader reads harvests in `format` 3, the layout that `suno_crawl.py` writes now. For an older harvest it says so, does not match, and posts with a gradient cover and no lyrics. Re-run the scraper to use it. A harvest marked `complete: false` is still used, and the program prints the reason the crawl stopped.

The program prints which of these happened:

- `suno match: none ...`: gradient cover, no lyrics.
- `cover: the matched song has no still image`: gradient cover.
- `lyrics: not sent; ...`: the song has no lyrics.
- `harvest: ... older suno_crawl.py`: the harvest is in the old format.
- `cover: not used, ...`: the download failed, the file was not a still image, or the site refused it (HTTP 422 from its image check). The post goes on with the gradient.

If the track insert fails, by an error status or an empty answer, the sentinel release is deleted.

## Attach Suno info to a track already on the site

A WAV posted without `--harvest` (or uploaded through the site) has a gradient cover and no lyrics. `attach` adds the matched Suno song's still cover and lyrics to that existing track. It never re-uploads audio and never creates rows.

```bash
python3 aethr_post.py attach "Night Drive" --harvest suno-<handle>-<date>.json --dry-run
python3 aethr_post.py attach <track-id> --harvest suno.json [--suno-id <id-or-suno-url>]
```

- The track is found the same way `publish` finds it: an exact id, or an exact title ignoring case. No match stops; more than one match stops and lists the ids. Ids come from `private` or `list`.
- The harvest song is matched by the track's title, or by `--suno-id`, with the same rules as `post` (see above). The cover is the still image only, never the cover video; the lyrics are the harvest's `lyrics` field only, never the caption or the style prompt.
- Per field: if the track already carries exactly what the harvest gives, that field is reported as already set and not sent. Otherwise it is set — an empty field is filled, a different one is updated — and the old and new values are printed (for lyrics, line counts, not the text). There is no keep-existing option: `--dry-run` shows every change before anything is sent.
- `--dry-run` prints the planned changes and sends nothing besides the login and the read of the track rows. No cover download, no upload, no PATCH.
- A real run uploads the cover by the site's own image flow (https only, JPEG/PNG/WebP, the site's 10 MB limit). If the cover fails, the reason is printed and the lyrics still go on. Then one PATCH updates the track with only the changed fields (`cover_image_url` and/or `lyrics`), filtered by the track id and your artist id; an empty answer stops the program. When the cover changed and the track has a release, the release's `cover_image_url` is updated too. Visibility, audio, title, slug and every other field are left alone; nothing is deleted. If nothing changed, no PATCH is sent and the program says so.
- The cover check compares the track's cover with the Suno image address. After an `attach`, the track's cover is the site's own copy at another address, so running `attach` again uploads the cover again and points the track at the new copy. The lyrics check is exact.

## Network safety

- Redirects: a redirect from an `https` address is followed only to another `https` address. A redirect to another host drops the bearer token and the `apikey` header, as a browser does; Python's `urllib` alone would send them to any host it is redirected to.
- Upload addresses: the `uploadUrl` and `publicUrl` that `create-r2-upload` returns must be `https`. Otherwise the cover is skipped (gradient cover), or the post stops before the WAV is sent.
- The signed `uploadUrl` is never printed: when `create-r2-upload` answers something unusable, the error names only the fields it held.
- `list`, `private` and `publish` stop with an error if the server sends the same rows again, instead of paging forever.
- Errors: a failed login prints the HTTP status and the server's message, never the password. A login answer without an access token prints only its field names, since it can carry a refresh token.
- TLS certificates are checked by Python's default context.

Network timeouts: 120 s for each request to the site and for the cover download, 600 s for the audio upload.

Not implemented: multi-track releases, cover upload from a local image file, un-publish, and delete. The site UI remains the place for those.

Tests (no network): `python3 -m unittest -v test_aethr_post` from this directory.

If the site changes its schema or endpoints, re-check the current app bundle linked from the page HTML.
