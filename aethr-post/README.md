# aethr-post

Posts one WAV to <https://aethrmusik.com> by the site's own single-track upload flow. Standard library only. No browser automation.

The flow mirrors the site's app:

1. `POST {supabase}/auth/v1/token?grant_type=password` returns an access token and user id.
2. `POST https://aethrmusik.com/api/create-r2-upload` with `{fileName, contentType, size, kind: "audio"}` and the bearer token returns `{uploadUrl, publicUrl}`. The program PUTs the WAV bytes to `uploadUrl`.
3. Insert a private `releases` row. `description` is the site's marker `"Uploaded for a radio show."`, `release_type` is `"single"`, and `visibility` is `"private"`.
4. Insert a `tracks` row: release id, title, slug, artist id, artist name, cover gradient, audio URL (also stored as the streaming and source URLs), source MIME, `transcoding_status: "ready"`, duration (`M:SS`), `track_number: 1`, empty tags, `visibility: "private"`.
5. `--publish` only: PATCH `visibility` to `"public"` on the release and the track.

The Supabase URL and the `sb_publishable_` client key in `aethr_post.py` are the site's public browser configuration, taken from the site's own app bundle. They stay in the program so a checkout can sign in. They are not a password.

## Setup

Create `~/.config/aethrmusik/credentials`, mode 600, with one `key=value` pair per line:

```
email=
password=
artist_name=
```

All three are required. The password never belongs in this repository or in a command line. Fill the file directly.

## Usage

```bash
python3 aethr_post.py list
python3 aethr_post.py private
python3 aethr_post.py post /path/to/track.wav --dry-run
python3 aethr_post.py post /path/to/track.wav [--title "Track title"] [--publish]
python3 aethr_post.py publish <id-or-title>
```

- `list` checks the login and prints the account's tracks with visibility. `list`, `private`, and `publish` keep requesting rows until the server returns a short page, so an account is not cut off at 50.
- `private` lists the account's private tracks with ids.
- `post` uploads the file and inserts the release and the track. Without `--publish` both stay private, so the rows can be checked in the site UI first. With `--publish`, both become public.
- `--title` replaces the title taken from the filename. Trailing `+` markers on the filename are stripped when the title is taken from the name.
- `--dry-run` prints what would be sent and does not upload or insert.
- `publish <id-or-title>` sets an existing private track, and its release, to public. Ids come from `private`.

The WAV folder is whatever path you pass. The program reads that file and does not modify it. Duration comes from the WAV header (`wave` in the standard library).

`cover_gradient` is a CSS gradient chosen from a small palette. The site draws gradient covers when no image is uploaded. `cover_image_url` is left unset.

If the track insert fails, the sentinel release is deleted.

Not implemented: multi-track releases, cover-image upload, un-publish, and delete. The site UI remains the place for those.

If the site changes its schema or endpoints, re-check the current app bundle linked from the page HTML.
