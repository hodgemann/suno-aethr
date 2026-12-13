#!/usr/bin/env python3
"""Match a local WAV folder to a Suno harvest. The matcher still needs work.

It guesses which file is which song, mostly from duration, and a person
has to check the proposals by ear. It reads a local folder. It does not
download audio from Suno. suno_crawl.py only supplies the catalog JSON.

The workflow this mirrors: the user publishes a song on Suno, then
downloads the track — so a downloaded WAV is content-identical to one
Suno entry. DURATION ALONE is the primary match key: the user renames
tracks when publishing, so title corroboration is a confidence booster,
never a requirement. Titles alone never establish a match either: a
title hit with no duration support is a different recording (a local
mix), not a match.

File mtimes add SOFT evidence only (the user downloads around publish
time but sometimes sits on a file a while): compared against each
candidate's created_at, <=14d is "consistent", <=60d "plausible",
beyond that "distant". Never a hard filter; used to rank multi-candidate
lists and annotated on records. Supply recovered mtimes with --mtimes
(a JSON {"mtimes": {filename: "YYYY-MM-DD"}}); without them, mtimes come
from the repository scan or the previous results JSON where present.

Matching tiers (all configurable):

Title-corroborated (normalized-title hit AND duration hit). Match
strength matters: a full-title hit (parenthesized mix names kept)
outranks base-title-only hits (all parentheticals dropped), so a
full-title match excludes base-only candidates from its set instead of
tying against them — that is what keeps "Song (Club Mix)" from tying
against its own sibling "Song (Radio Mix)":

* matched-exact: |diff| <= --dur-exact (default 0.5 s) -> 1:1 match
* matched-close: <= --dur-match (default 3 s) -> 1:1 match (Suno rounds/
  quantizes some reported durations)
* near-miss:     <= --dur-near (default 5 s)  -> verify, possibly the
  same recording
* ambiguous-tie: several corroborated songs within --tie-eps (default
  0.15 s) of each other on |diff| -> the user picks

Duration-only (no title corroboration — renamed downloads live here).
EVIDENCE GATE: a duration-only proposal requires at least one candidate
whose file date is within the evidence window; an all-"distant" set is
chance duration-cluster noise and is NEVER proposed (no record, no
report row) — the file falls through to title-only/unmatched. The
matcher decides; it does not hand over candidate reports: a multi-hit
set is resolved to its best-dated candidate when that candidate's
evidence tier strictly beats the next one; only true ties (top
candidates equal on evidence) go to the user.

* probable-renamed: unique dated song within --dur-exact -> proposed
  match ("probable — renamed?"); also the resolved winner of a dated
  multi-hit exact set (runner-up count noted); annotated when the
  filename title resembles a different song
* probable-close:   unique dated song within --dur-match -> proposed
  match (rounding tier), no title corroboration
* ambiguous-duration: several songs within --dur-exact (or --dur-match)
  whose top candidates TIE on file-date evidence -> user picks
* near-duration-only: dated song within --dur-near and nothing closer
  -> listed in the report for verification, NOT in the keep set

Lineage rule (both paths): a file that predates a song's publish date
by >60d cannot be a download of it — those candidates never win, and a
file whose every corroborated candidate predates it is an earlier local
recording. Files NEWER than their song are fine (late download,
re-export, archived later).

Physical rule (both paths): a WAV SHORTER than a published song by more
than --short-tol (default = --dur-exact) is not that song's source — a
download of the published render carries its length. Files LONGER than
the song stay allowed (re-export, added tail). The window is not zero:
Suno's duration_seconds is a computed float measured on a different path
than the WAV header (a genuine download can read a few thousandths of
a second short of the published float), so genuine downloads sit at
|d| <= 0.5 while duration coincidences spread across the whole +/-5s
band. Files the
rule rejects fall through to title-only/unmatched when the title matches.

* title-only: a normalized-title match (exact or base-title, after
  stripping '+' emphasis markers, parenthesized numeric take numbers,
  bracketed local markers, case and punctuation) with no song inside the
  near tier — or one disqualified by lineage -> different recording;
  listed, never matched
* unmatched: nothing

Durations come from WAV headers (stdlib `wave`, with a manual RIFF
fmt/data fallback for float/extensible encodings). The WAV repository is
read-only: top level only, subfolders ignored, nothing on it modified.

Outputs:
* a markdown matching report (--report-out)
* a machine-readable results JSON (--json-out); every record carries its
  best date-evidence tier ("evidence": consistent/plausible/distant/None)
  so downstream steps can triage without recomputing
* a song-first upload plan: per Suno song, its relevant candidate source
  WAVs (--plan-out markdown, --plan-json-out JSON) — the proposed Aethr
  upload unit is the Suno song; sources sit underneath it, best-evidence
  first, with confirmed/resolved/decision status per song. A candidate
  row is only listed when the user can act on it: a local copy exists,
  the file title resembles the song title, or the match is
  title-corroborated — duration-only hits on unrelated titles without
  copies are chance noise and never listed
* optionally an interactive song-first review page (--html-out): songs
  needing a decision first (cards with local WAV players at 40% volume,
  source radios, evidence badges); no radio is preselected — a filled
  radio must mean a decision, so the matcher's own suggestion is only
  badged. The chosen filename is shown on the card, and a header strip
  says what a pick is worth: picks live in that browser's localStorage
  only, keyed by filename, until the JSON export is converted with
  review_locks.py.
  Picking a source auto-moves the card to the bottom "Decided" section;
  "skip" moves it back up. Resolved songs follow as compact proposal rows
  (no radios), then songs with no reviewable candidates.
  A JSON export records the reviewer's picks
* optionally local copies (--copy-dir) of the review/upload set (matched,
  probable, near-miss, ambiguous buckets) so verification and uploads
  don't require waking the source drive; each run culls copies that fell
  out of the set. --copy-missing additionally copies keep-set files that
  have no local copy yet (reads the repository — opt-in, never baked in)

`--from-json results.json` re-matches a previous run offline: stored WAV
durations + the harvest JSON are enough — the repository is never touched
(no archive-drive wake) unless --copy-missing is given, the copy folder
is culled, and all outputs are regenerated.

Usage:
  python3 wav_suno_match.py --wav-dir /path/to/wavs \
      [--harvest suno-<handle>-<date>.json] \
      [--report-out report.md] [--json-out results.json] \
      [--plan-out plan.md] [--plan-json-out plan.json] \
      [--copy-dir /local/folder] [--copy-missing] [--aethr-private titles.txt] \
      [--html-out review.html] [--mtimes mtimes.json] \
      [--dur-exact 0.5 --dur-match 3 --dur-near 5 --tie-eps 0.15] \
      [--from-json results.json]
"""

import argparse
import bisect
import glob
import html as html_mod
import json
import os
import re
import shutil
import struct
import sys
import wave
from collections import defaultdict
from datetime import date, datetime

DEFAULT_DUR_EXACT = 0.5   # |diff| <= this: 1:1 match (content-identical)
DEFAULT_DUR_MATCH = 3.0   # |diff| <= this: 1:1 match (Suno duration rounding)
DEFAULT_DUR_NEAR = 5.0    # |diff| <= this: near-miss, verify
DEFAULT_TIE_EPS = 0.15    # corroborated songs this close on |diff| = ambiguous

# Soft date evidence (file mtime vs Suno created_at) — never a hard filter.
EVIDENCE_CONSISTENT_DAYS = 14
EVIDENCE_PLAUSIBLE_DAYS = 60
EVIDENCE_RANK = {"consistent": 0, "plausible": 1, "distant": 2, None: 3}
# Best-first ordering of candidate WAVs under one song.
CONF_RANK = {"matched-exact": 0, "matched-close": 1, "near-miss": 2,
             "ambiguous-tie": 3, "probable-renamed": 4, "probable-close": 5,
             "ambiguous-duration": 6}
CORROBORATED_CONFS = frozenset(("matched-exact", "matched-close", "near-miss",
                                "ambiguous-tie"))

# Duration alternates are listed, never proposed, and dense duration clusters
# can produce dozens per song — show this many per row/card, the rest live in
# the results JSON.
MAX_ALTERNATE_ROWS = 8

# Trailing "+" runs are the user's own visual emphasis ("stands out"
# markers), NOT version/revision numbers; 4+ of them mark tracks the user
# considers standouts — likely published tracks. Stripped for title
# comparison; counted for the soft "likely published" note.
PLUS_MARKERS = re.compile(r"(?:\s*\++)+\s*$")
NUMERIC_TAKES = re.compile(r"\(\s*\d{1,4}\s*\)")
PAREN_GROUP = re.compile(r"\([^()]*\)")
BRACKET_GROUP = re.compile(r"\[[^\[\]]*\]")
PUNCT = re.compile(r"[^\w\s]", re.UNICODE)
WS = re.compile(r"\s+")
RELAX_STRIP = re.compile(r"\b(remaster(?:ed)?|fixed|stems?|mixdown)\b", re.I)
REVERSE_SUFFIX = re.compile(r"_reverse\b", re.I)


def norm_basic(t):
    """Strip + emphasis markers, numeric take groups, bracketed local
    markers, case and punctuation. Parenthesized mix names are kept: they
    distinguish songs on both sides."""
    t = PLUS_MARKERS.sub("", t.strip())
    t = NUMERIC_TAKES.sub(" ", t)
    t = BRACKET_GROUP.sub(" ", t)
    t = PUNCT.sub("", t.casefold())
    return WS.sub(" ", t).strip()


def norm_base(t):
    """Also drop all parenthesized/bracketed groups and local-edit words:
    base title only."""
    t = PAREN_GROUP.sub(" ", t)
    t = BRACKET_GROUP.sub(" ", t)
    t = RELAX_STRIP.sub(" ", t)
    t = REVERSE_SUFFIX.sub(" ", t)
    return norm_basic(t)


def clean_suggestion(stem):
    """Proposed Aethr title for unmatched files: stem with + markers and
    numeric take numbers removed (aethr-post strips markers itself)."""
    t = PLUS_MARKERS.sub("", stem.strip())
    t = NUMERIC_TAKES.sub("", t)
    return WS.sub(" ", t).strip()


def emphasis_count(stem):
    """Count of trailing '+' emphasis markers on a filename stem — the
    user's 'stands out' convention, not version numbers. More than three
    marks a track the user considers a standout: likely published."""
    m = PLUS_MARKERS.search(stem)
    return m.group(0).count("+") if m else 0


def date_evidence(mtime_iso, created_at):
    """(tier, abs_day_delta) soft evidence for one (file, song) pair.

    tier: "consistent" (<=14d), "plausible" (<=60d), "distant" (beyond),
    or None when the file mtime is unknown. Never a hard filter."""
    if not mtime_iso:
        return None, None
    try:
        d1 = date.fromisoformat(mtime_iso)
        d2 = datetime.fromisoformat(created_at.replace("Z", "+00:00")).date()
    except (ValueError, TypeError):
        return None, None
    days = abs((d1 - d2).days)
    if days <= EVIDENCE_CONSISTENT_DAYS:
        tier = "consistent"
    elif days <= EVIDENCE_PLAUSIBLE_DAYS:
        tier = "plausible"
    else:
        tier = "distant"
    return tier, days


def evidence_note(mtime_iso, song, tier, days):
    """One-line annotation for the report/notes; empty string when the
    evidence needs no comment (unknown mtime)."""
    if tier is None:
        return ""
    return (f"file date {mtime_iso} vs created {song['created_at'][:10]}: "
            f"{tier} ({days}d apart)")


def rank_duration_only(mtime, hits):
    """Sort (song, diff) hits: file-date proximity first (soft evidence —
    the user downloads around publish time), then |diff|, then title."""
    def key(p):
        tier, days = date_evidence(mtime, p[0]["created_at"])
        return (EVIDENCE_RANK[tier],
                days if days is not None else 9999,
                abs(p[1]), p[0]["title"])
    return sorted(hits, key=key)


def file_predates(mtime_iso, created_at):
    """True when the file date is clearly BEFORE the publish date: a file
    cannot be a download of a song that did not exist yet. (A file NEWER
    than its song is fine — late download, re-export, or archived later;
    the content still matches.)"""
    if not mtime_iso:
        return False
    try:
        d1 = date.fromisoformat(mtime_iso)
        d2 = datetime.fromisoformat(created_at.replace("Z", "+00:00")).date()
    except (ValueError, TypeError):
        return False
    return (d2 - d1).days > EVIDENCE_PLAUSIBLE_DAYS


def riff_duration(path):
    """Manual RIFF parse: byte rate from fmt, payload size from data.
    Handles float/extensible WAVs the stdlib wave module rejects. Reads
    header bytes only."""
    try:
        with open(path, "rb") as f:
            head = f.read(12)
            if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
                return None
            f.seek(12)
            byte_rate = None
            data_size = None
            while True:
                hdr = f.read(8)
                if len(hdr) < 8:
                    return None
                cid, csz = hdr[:4], struct.unpack("<I", hdr[4:8])[0]
                if cid == b"fmt ":
                    fmt = f.read(csz)
                    if len(fmt) >= 12:
                        byte_rate = struct.unpack_from("<I", fmt, 8)[0]
                    f.seek(csz & 1, 1)
                elif cid == b"data":
                    data_size = csz
                    break
                else:
                    f.seek(csz + (csz & 1), 1)
            if byte_rate and data_size is not None:
                return data_size / float(byte_rate)
    except OSError:
        return None
    return None


def wav_duration(path):
    """(duration_seconds, source) or (None, None)."""
    try:
        with wave.open(path, "rb") as w:
            fr, n = w.getframerate(), w.getnframes()
            if fr and n:
                return n / float(fr), "wave"
    except Exception:
        pass
    d = riff_duration(path)
    if d is not None:
        return d, "riff"
    return None, None


def build_catalog_index(songs):
    """(sorted durations, (dur, song) pairs, basic-title index, base index)."""
    pairs = sorted(((s["duration_seconds"], s) for s in songs), key=lambda p: p[0])
    durs = [p[0] for p in pairs]
    by_basic = defaultdict(list)
    by_base = defaultdict(list)
    for s in songs:
        nb = norm_basic(s["title"])
        if nb:
            by_basic[nb].append(s)
            by_base[norm_base(s["title"])].append(s)
    return durs, pairs, by_basic, by_base


def match_file(stem, dur, durs, pairs, by_basic, by_base, tiers, mtime=None,
               short_tol=None):
    """Duration-first 1:1 matching for one WAV file.

    Duration ALONE is the primary key; a title hit raises confidence and
    never gates the match (the user renames tracks when publishing).
    File-date evidence ranks multi-candidate lists; it never filters.

    short_tol is the physical rule's slack (see the rule below); it defaults
    to the exact tier. Pass a value >= near_tol to disable the rule.

    Returns (bucket, conf, matches, notes, alternates) with matches =
    [(song, diff), ...] (diff = WAV duration - Suno duration; None for
    title-only entries) and alternates = [(song, diff), ...] — songs whose
    duration fits this file but that the title-corroborated decision did not
    propose. Alternates are NEVER merged into matches: that would turn a
    resolved row into an ambiguous tie.
    """
    exact_tol, match_tol, near_tol, tie_eps = tiers
    if short_tol is None:
        short_tol = exact_tol
    nb = norm_basic(stem)
    nbase = norm_base(stem)

    if dur is not None:
        lo = bisect.bisect_left(durs, dur - near_tol)
        hi = bisect.bisect_right(durs, dur + near_tol)
        near_hits = [(s, dur - s["duration_seconds"]) for _, s in pairs[lo:hi]]

        # Physical rule: a WAV SHORTER than a published track by more than
        # the measurement window cannot be that track — a download of the
        # published render carries its length. Files LONGER than the song
        # stay allowed (late re-export, added tail). The window is not zero
        # because Suno's duration_seconds is a computed float measured on a
        # different path than the WAV header (a genuine download can read a
        # few thousandths of a second short of the published float), so
        # a strict d >= 0 drops real matches; genuine downloads sit at
        # |d| <= 0.5 while duration-coincidence noise spreads across the
        # whole +/-5s band.
        near_hits = [(s, d) for s, d in near_hits if d >= -short_tol]

        # --- title-corroborated path (confidence booster, v2 behaviour) ---
        # Match strength matters: a full-title hit (parenthesized mix names
        # kept) outranks base-title-only hits (all parentheticals dropped).
        # Version-distinguishing parentheticals are exactly what separates
        # sibling versions ("Song (Club Mix)" vs "Song (Radio Mix)"), so a
        # full-title match excludes base-only candidates from its set
        # instead of tying against them.
        corrob = []
        basic_ids = set()
        for s, diff in near_hits:
            if nb and norm_basic(s["title"]) == nb:
                corrob.append((s, diff))
                basic_ids.add(s["id"])
        if not basic_ids:
            for s, diff in near_hits:
                if nbase and norm_base(s["title"]) == nbase:
                    corrob.append((s, diff))
        if corrob:
            # Lineage gate: a song published AFTER the file already existed
            # cannot be the file's song (a file is never a download of the
            # future). Files NEWER than their song are fine - late download,
            # re-export, archived later; the content still matches. If every
            # corroborated candidate predates the file, the file is an
            # earlier local recording, not this song's source.
            live = [(s, d) for s, d in corrob
                    if not file_predates(mtime, s["created_at"])]
            if not live:
                return ("title-only", "title-only", [(corrob[0][0], None)],
                        ["title matches, but the file predates every candidate's "
                         f"publish date by >{EVIDENCE_PLAUSIBLE_DAYS}d - earlier "
                         "local recording/mix, not a download of this song"], [])
            corrob = live
            # Duration alternates (P2-6): the title-corroborated decision
            # returns early, so without this a file that is title-resolved to
            # song A is never listed as a duration candidate for song B even
            # when B sits inside the duration tier. Carried out separately so
            # the resolved/ambiguous decision logic is untouched.
            corrob_ids = {s["id"] for s, _ in corrob}
            alternates = sorted(
                ((s, d) for s, d in near_hits if s["id"] not in corrob_ids),
                key=lambda p: (abs(p[1]), p[0]["created_at"]))
            corrob.sort(key=lambda p: (abs(p[1]), p[0]["created_at"]))
            best, best_diff = corrob[0]
            tied = [p for p in corrob
                    if abs(abs(p[1]) - abs(best_diff)) <= tie_eps]
            if len(tied) > 1:
                notes = ["multiple title-corroborated songs at near-equal "
                         "durations - user must pick (file-date evidence "
                         "per candidate below)"]
                return ("ambiguous", "ambiguous-tie", tied, notes, alternates)
            bestd = abs(best_diff)
            tier, days = date_evidence(mtime, best["created_at"])
            notes = []
            note = evidence_note(mtime, best, tier, days)
            if tier == "distant" and note:
                notes.append(note)
            if bestd <= exact_tol:
                return ("matched", "matched-exact", [(best, best_diff)], notes,
                        alternates)
            if bestd <= match_tol:
                notes.insert(0, f"Suno duration {best_diff:+.1f}s off "
                                f"(within {match_tol:g}s match tier)")
                return ("matched", "matched-close", [(best, best_diff)], notes,
                        alternates)
            return ("near-miss", "near-miss", [(best, best_diff)],
                    [f"duration {best_diff:+.1f}s off - beyond "
                     f"{match_tol:g}s match tier; verify (possibly same recording)"]
                    + notes, alternates)

        # --- duration-only path (renamed downloads live here) ---
        exact_hits = [(s, d) for s, d in near_hits if abs(d) <= exact_tol]
        match_hits = [(s, d) for s, d in near_hits
                      if exact_tol < abs(d) <= match_tol]
        near_only = [(s, d) for s, d in near_hits
                     if match_tol < abs(d) <= near_tol]

        # songs whose title resembles the filename but sit outside the tier
        title_elsewhere = []
        seen_ids = {s["id"] for s, _ in near_hits}
        for s in ((by_basic.get(nb, []) if nb else [])
                  + (by_base.get(nbase, []) if nbase else [])):
            if s["id"] not in seen_ids:
                seen_ids.add(s["id"])
                title_elsewhere.append(s)

        def duration_only_notes(song, diff):
            tier, days = date_evidence(mtime, song["created_at"])
            notes = []
            note = evidence_note(mtime, song, tier, days)
            if note:
                notes.append(note)
            if title_elsewhere:
                notes.append(f"filename title resembles a different song "
                             f"('{title_elsewhere[0]['title']}') - duration "
                             f"points here; verify")
            return notes

        # EVIDENCE GATE (generation-time, not post-hoc): a duration-only
        # proposal requires at least one candidate whose file date is within
        # the evidence window (<= EVIDENCE_PLAUSIBLE_DAYS of created_at). A
        # set whose every candidate is "distant" is chance duration-cluster
        # noise - the highest-failure-rate mass in the data - and is never
        # proposed at all: no record, no candidates, no report row. The file
        # falls through to title-only/unmatched exactly as before the
        # duration-only path existed. Renamed downloads live in the dated
        # set (files saved around publish time).
        def dated(hits):
            return any(date_evidence(mtime, s["created_at"])[0] != "distant"
                       for s, _ in hits)

        def resolve_multi(hits, resolved_conf, band_tol):
            """Decide a multi-hit set when the file-date evidence clearly
            favours one candidate (its tier strictly beats the next best);
            otherwise it is a true tie and goes to the user. The matcher
            decides; it does not hand over candidate reports."""
            ranked = rank_duration_only(mtime, hits)
            top_tier = date_evidence(mtime, ranked[0][0]["created_at"])[0]
            clear = (len(ranked) == 1 or
                     EVIDENCE_RANK[
                         date_evidence(mtime, ranked[1][0]["created_at"])[0]
                     ] > EVIDENCE_RANK[top_tier])
            if clear:
                s, d = ranked[0]
                others = len(ranked) - 1
                notes = []
                if others:
                    notes.append(f"{others} further candidate(s) within "
                                 f"+/-{band_tol:g}s have weaker or older "
                                 f"file-date evidence - resolved to the "
                                 f"best-dated candidate")
                notes += duration_only_notes(s, d)
                return ("probable", resolved_conf, [(s, d)], notes, [])
            return ("ambiguous", "ambiguous-duration", ranked,
                    [f"{len(hits)} songs within +/-{band_tol:g}s - top "
                     f"candidates tie on file-date evidence ({top_tier}) - "
                     f"user must pick"], [])

        if len(exact_hits) == 1:
            if dated(exact_hits):
                s, d = exact_hits[0]
                return ("probable", "probable-renamed", [(s, d)],
                        [f"unique song within +/-{exact_tol:g}s on duration alone "
                         "- probable - renamed?"] + duration_only_notes(s, d), [])
        elif exact_hits and dated(exact_hits):
            return resolve_multi(exact_hits, "probable-renamed", exact_tol)
        if len(match_hits) == 1:
            if dated(match_hits):
                s, d = match_hits[0]
                return ("probable", "probable-close", [(s, d)],
                        [f"unique song within the +/-{match_tol:g}s rounding "
                         f"tier on duration alone, no title corroboration"]
                        + duration_only_notes(s, d), [])
        elif match_hits and dated(match_hits):
            return resolve_multi(match_hits, "probable-close", match_tol)
        if near_only and dated(near_only):
            return ("near-duration", "near-duration-only", near_only,
                    [f"only {('a' if len(near_only) == 1 else str(len(near_only)) + ' ')}"
                     f"song(s) within +/-{near_tol:g}s and nothing closer, "
                     f"no title corroboration - verify; not in keep set"], [])

    # Title-only fallback: title matches, but no song inside the near tier.
    seen = set()
    union = []
    for s in (by_basic.get(nb, []) if nb else []) + (by_base.get(nbase, []) if nbase else []):
        if s["id"] not in seen:
            seen.add(s["id"])
            union.append(s)
    if union:
        return ("title-only", "title-only", [(s, None) for s in union[:4]],
                ["title matches but no song within the duration tier - "
                 "different recording (local mix?)"], [])
    return "unmatched", "unmatched", [], ["no Suno candidate"], []


KEEP_BUCKETS = ("matched", "probable", "near-miss", "ambiguous")
CULL_LOG_NAME = "cull-log.tsv"


def cull_copy_dir(results, copy_dir, no_cull=False):
    """Delete copies that are no longer in the review/upload set (matched,
    near-miss, ambiguous). The source repository is never touched. Every
    deletion is appended to <copy-dir>/cull-log.tsv; --no-cull produces the
    same list without removing anything. Only .wav files are cull candidates,
    so notes/logs dropped in the folder survive.
    Returns (removed_count, removed_bytes)."""
    if not copy_dir or not os.path.isdir(copy_dir):
        return 0, 0
    keep = {r["name"] for b in KEEP_BUCKETS for r in results[b]}
    removed = removed_bytes = 0
    doomed = []
    for e in os.scandir(copy_dir):
        if (e.is_file() and e.name not in keep and e.name != CULL_LOG_NAME
                and e.name.lower().endswith(".wav")):
            st = e.stat()
            if not no_cull:
                os.remove(e.path)
            doomed.append((e.name, st.st_size,
                           date.fromtimestamp(st.st_mtime).isoformat(),
                           date.fromtimestamp(st.st_ctime).isoformat()))
            removed += 1
            removed_bytes += st.st_size
    if doomed:
        log = os.path.join(copy_dir, CULL_LOG_NAME)
        new = not os.path.exists(log)
        with open(log, "a") as f:
            if new:
                f.write("# name\tsize_bytes\tfile_mtime\tcopy_ctime\trun_date\taction\n")
            for name, sz, mtime, ctime in doomed:
                f.write(f"{name}\t{sz}\t{mtime}\t{ctime}\t"
                        f"{date.today().isoformat()}\t"
                        f"{'dry-run' if no_cull else 'deleted'}\n")
    return removed, removed_bytes


def write_manifest(results, copy_dir, path, index, tiers):
    """One row per WAV present in the copy folder: what it is, what it is
    proposed for, and whether it survives this run (keep/cull/review). The
    folder is GiB-scale with no other audit trail, so this is what makes a
    cull reviewable after the fact."""
    durs, pairs, by_basic, by_base = index
    by_name = {}
    for bucket, rows in results.items():
        if not isinstance(rows, list):
            continue
        for r in rows:
            if isinstance(r, dict):
                by_name[r["name"]] = r
    header = ("name\tsize\twav_duration\tfile_mtime\tcopy_ctime\tcopy_batch\t"
              "bucket\tconfidence\tproposed_for\tcandidate_songs\tin_keep_set\t"
              "survives_physical_rule\tdecision")
    rows = []
    for e in sorted(os.scandir(copy_dir), key=lambda x: x.name):
        if not e.is_file() or not e.name.lower().endswith(".wav"):
            continue
        rec = by_name.get(e.name)
        st = e.stat()
        ctime = datetime.fromtimestamp(st.st_ctime)
        bucket = rec["mode"] if rec else "absent"
        in_keep = bucket in KEEP_BUCKETS
        cands = rec["candidates"] if rec else []
        proposed = ""
        if cands and rec["confidence"] in RESOLVED_PROPOSAL_CONFS:
            proposed = cands[0]["title"]
        cand_txt = "; ".join(
            f"{c['title']}:{c['diff_s']:+.2f}:{c.get('evidence') or '-'}"
            for c in cands if c["diff_s"] is not None) or "-"
        # survives = still in the keep set with the physical rule disabled,
        # so a cull row can be traced to the rule rather than a rename
        survives = in_keep
        if rec is not None and rec.get("duration") is not None:
            out = match_file(os.path.splitext(e.name)[0], rec["duration"],
                             durs, pairs, by_basic, by_base, tiers,
                             rec.get("mtime"), 1e9)
            survives = out[0] in KEEP_BUCKETS
        if not in_keep:
            decision = "cull"
        elif rec["confidence"] in RESOLVED_PROPOSAL_CONFS:
            decision = "keep"
        else:
            decision = "review"
        rows.append("\t".join(str(x) for x in (
            e.name, st.st_size, rec.get("duration") if rec else None,
            rec.get("mtime") if rec else None,
            ctime.strftime("%Y-%m-%d %H:%M:%S"), ctime.strftime("%Y-%m-%d %H:%M"),
            bucket, rec["confidence"] if rec else "-", proposed or "-",
            cand_txt, in_keep, survives, decision)))
    with open(path, "w") as f:
        f.write(header + "\n" + "\n".join(rows) + "\n")
    return len(rows)


def cand_view(s, diff, mtime=None):
    tier, days = date_evidence(mtime, s["created_at"])
    return {
        "id": s["id"], "title": s["title"], "url": s["url"],
        "created_at": s["created_at"], "duration_seconds": s["duration_seconds"],
        "is_remix": s["is_remix"],
        "diff_s": round(diff, 2) if diff is not None else None,
        "evidence": tier, "date_days": days,
        "audio_url": (s.get("audio_streams") or [None])[0],
    }


# Confidence tiers that mean the program has a decisive proposal for the
# song (the matcher resolved the match); anything else that survives the
# relevance gate is a tie the user has to settle by ear.
RESOLVED_PROPOSAL_CONFS = ("matched-exact", "matched-close", "near-miss",
                           "probable-renamed", "probable-close")


def title_similar(wav_name, song_title):
    """True when the WAV stem's normalized title matches the song's — the
    file is a renamed/local-mix candidate for that song rather than a chance
    duration hit on an unrelated title."""
    stem = os.path.splitext(wav_name)[0]
    nb, nbase = norm_basic(stem), norm_base(stem)
    snb, snbase = norm_basic(song_title), norm_base(song_title)
    return bool((nb and nb == snb) or (nbase and nbase == snbase))


def relevant_source(rec, cand):
    """A candidate row earns report/plan space only when the user can act
    on it: a local copy exists to listen to, the file title resembles the
    song title (renamed/local-mix candidate), or the match is
    title-corroborated. A no-copy duration-only hit on an unrelated title is
    chance-mass noise — dense duration clusters make it common — and never
    reaches the report: it would render as a 'no local copy yet' row nobody
    can decide on."""
    if rec.get("dest"):
        return True
    if rec["confidence"] in CORROBORATED_CONFS:
        return True
    return title_similar(rec["name"], cand["title"])


def build_plan(results, songs, private_titles, no_source_decisions=None):
    """Song-first upload plan: per Suno song, its relevant candidate source
    WAVs best-evidence first, plus the songs with no reviewable candidates
    and the songs with no local candidate at all. Statuses: confirmed
    (user-verified), resolved (the program has a decisive proposal),
    decision (only ties remain — the user must pick by ear), no-source-decided
    (the user already decided none of the candidates is the source — closed,
    never re-surfaced). Each entry also carries "alternates": files whose
    duration fits this song but that the matcher proposes for a different
    song (their title corroborates there) — listed, never proposed."""
    by_song = {}
    candidate_ids = set()

    def entry_for(c):
        entry = by_song.get(c["id"])
        if entry is None:
            entry = by_song[c["id"]] = {
                "song": {k: c[k] for k in ("id", "title", "url", "created_at",
                                           "duration_seconds", "is_remix")},
                "sources": [],
                "alternates": [],
            }
        return entry

    def source_view(rec, c, bucket, conf, confirmed, alternate):
        return {
            "wav": rec["name"],
            "dest": rec.get("dest"),
            "src": rec.get("src"),
            "size": rec.get("size"),
            "diff_s": c["diff_s"],
            "bucket": bucket,
            "conf": conf,
            "evidence": c.get("evidence"),
            "date_days": c.get("date_days"),
            "wav_mtime": rec.get("mtime"),
            "wav_dur": rec.get("duration"),
            "notes": rec.get("notes") or [],
            "confirmed": confirmed,
            "alternate": alternate,
        }

    for bucket in KEEP_BUCKETS:
        for rec in results[bucket]:
            for c in rec["candidates"]:
                candidate_ids.add(c["id"])
                if not relevant_source(rec, c):
                    continue
                entry_for(c)["sources"].append(
                    source_view(rec, c, bucket, rec["confidence"],
                                rec.get("confirmed") == c["id"], False))
            # Duration alternates: the file is proposed for another song (its
            # title corroborates there), but its duration also fits this song.
            # Kept out of "sources" so a resolved row never becomes a tie.
            # Gated harder than the relevance gate: an alternate is a hint, not
            # a proposal, so it must be listenable (a copy exists) and dated
            # near the song — distant-evidence duration fits are cluster noise.
            for a in rec.get("alternates") or []:
                # A user confirmation outranks the gate (same rule as a
                # confirmed candidate).
                confirmed_alt = rec.get("confirmed") == a["id"]
                if not confirmed_alt and (not rec.get("dest")
                                          or a.get("evidence") == "distant"):
                    continue
                candidate_ids.add(a["id"])
                entry = entry_for(a)
                if confirmed_alt:
                    entry["sources"].append(
                        source_view(rec, a, bucket, rec["confidence"], True, True))
                else:
                    entry["alternates"].append(
                        source_view(rec, a, bucket, "duration-alternate",
                                    False, True))
    for entry in by_song.values():
        def rank(s):
            return (0 if s["confirmed"] else 1,
                    CONF_RANK.get(s["conf"], 9),
                    EVIDENCE_RANK.get(s["evidence"], 3),
                    abs(s["diff_s"]) if s["diff_s"] is not None else 9e9,
                    # among equal candidates, the user's "+" emphasis convention
                    # marks the published standout: propose it first
                    -emphasis_count(os.path.splitext(s["wav"])[0]),
                    s["wav"])
        entry["sources"].sort(key=rank)
        entry["alternates"].sort(key=rank)
        if any(s["confirmed"] for s in entry["sources"]):
            entry["status"] = "confirmed"
        elif any(s["conf"] in RESOLVED_PROPOSAL_CONFS
                 for s in entry["sources"]):
            entry["status"] = "resolved"
        else:
            entry["status"] = "decision"
        entry["private"] = bool(private_titles) and \
            norm_basic(entry["song"]["title"]) in private_titles
    # A user "no local source" decision outranks everything the matcher can
    # propose: the song stays listed (its candidates may still be another
    # song's best proposal) but is closed, never an open decision again.
    for sid, dec in (no_source_decisions or {}).items():
        entry = by_song.get(sid)
        if entry is not None:
            entry["status"] = "no-source-decided"
            entry["no_source_decision"] = dec
    # Songs split three ways: in by_song (reviewable), candidates existed
    # but the relevance gate removed them all (no_reviewable), or no keep
    # record ever mentioned them (no_source).
    no_source = [s for s in songs if s["id"] not in candidate_ids]
    no_reviewable = [s for s in songs
                     if s["id"] in candidate_ids and s["id"] not in by_song]
    return by_song, no_source, no_reviewable


def write_plan_md(by_song, no_source, no_reviewable, path, tiers,
                  harvest_path, harvest_count):
    e = html_mod.escape
    lines = []
    lines.append("# Proposed Aethr upload plan — Suno song → local source")
    lines.append("")
    lines.append(f"- Generated: {date.today().isoformat()} by `tools/suno-crawl/wav_suno_match.py`")
    lines.append(f"- Harvest: `{harvest_path}` ({harvest_count} songs)")
    lines.append(f"- Duration tiers: exact ≤{tiers[0]:g}s, match ≤{tiers[1]:g}s, "
                 f"near ≤{tiers[2]:g}s, tie ±{tiers[3]:g}s")
    n_conf = sum(1 for x in by_song.values() if x["status"] == "confirmed")
    n_res = sum(1 for x in by_song.values() if x["status"] == "resolved")
    n_dec = sum(1 for x in by_song.values() if x["status"] == "decision")
    n_lock = sum(1 for x in by_song.values()
                 if x["status"] == "no-source-decided")
    lines.append(f"- Songs with a reviewable source: {len(by_song)} "
                 f"({n_conf} confirmed, {n_res} resolved by the matcher, "
                 f"{n_dec} need your decision, {n_lock} closed by your "
                 f"'no local source' decision); candidates exist but none is "
                 f"reviewable: {len(no_reviewable)}; no local candidate: "
                 f"{len(no_source)}")
    lines.append("- Resolved/confirmed rows show the proposal only (further "
                 "equivalent candidates are counted, not listed); decision "
                 "rows list every candidate — pick one.")
    lines.append("- \"also duration-compatible (title points elsewhere) — not "
                 "proposed\" lists files whose duration fits this song but that "
                 "the matcher proposes for a different song (their filename "
                 "matches that song). Not proposals — listen and say so if one "
                 "belongs here.")
    lines.append("- Sources are ranked best-evidence first (corroborated "
                 "tier, then file-date proximity, then |diff|, then '+' "
                 "emphasis). Evidence: consistent ≤14d, plausible ≤60d, "
                 "distant >60d (soft, never a filter).")
    lines.append("- Nothing here is uploaded: private-first batches need explicit "
                 "per-batch approval (`aethr_post.py post <file>`, no `--publish`).")
    lines.append("")
    lines.append(f"## Songs with a reviewable source ({len(by_song)}) — proposed upload units")
    lines.append("")
    lines.append("| Suno song | created | dur | status | private? | source WAVs (ranked: Δ, tier, evidence, copy) | proposed Aethr title |")
    lines.append("|---|---|---|---|---|---|---|")
    for sid in sorted(by_song, key=lambda k: by_song[k]["song"]["created_at"]):
        entry = by_song[sid]
        song = entry["song"]

        def fmt_src(s):
            bits = [f"Δ{s['diff_s']:+.1f}s" if s["diff_s"] is not None else "Δ?",
                    s["conf"]]
            if s.get("evidence"):
                bits.append(s["evidence"])
            bits.append("copied" if s.get("dest") else "NO COPY")
            return f"`{e(s['wav'])}` ({', '.join(bits)})"

        srcs = []
        show_all = entry["status"] == "decision"
        for i, s in enumerate(entry["sources"]):
            item = fmt_src(s)
            if i == 0:
                item = f"**{item}**"
            elif not show_all:
                continue
            srcs.append(item)
        if len(entry["sources"]) > 1:
            srcs.append("pick one" if show_all else
                        f"_(+{len(entry['sources']) - 1} further candidates)_")
        if not entry["sources"]:
            srcs.append("_(no proposed source — duration alternates only)_")
        alts = entry.get("alternates") or []
        if alts:
            shown = "; ".join(fmt_src(a) for a in alts[:MAX_ALTERNATE_ROWS])
            more = (f" (+{len(alts) - MAX_ALTERNATE_ROWS} more in the results "
                    f"JSON)" if len(alts) > MAX_ALTERNATE_ROWS else "")
            srcs.append(f"also duration-compatible (title points elsewhere) — "
                        f"not proposed: {shown}{more}")
        priv = "YES — duplicate check" if entry["private"] else ""
        lines.append(f"| [{e(song['title'])}]({song['url']}) | {song['created_at'][:10]} | "
                     f"{song['duration_seconds']:.1f}s | {entry['status']} | {priv} | "
                     f"{'; '.join(srcs)} | {e(song['title'])} |")
    lines.append("")
    locked = {sid: x for sid, x in by_song.items()
              if x["status"] == "no-source-decided"}
    lines.append(f"## Closed — no local source ({len(locked)}) — your decision, "
                 "not re-proposed by later runs")
    lines.append("")
    lines.append("| Suno song | created | dur | decided | why | candidates still listed |")
    lines.append("|---|---|---|---|---|---|")
    for sid in sorted(locked, key=lambda k: locked[k]["song"]["created_at"]):
        entry = locked[sid]
        song = entry["song"]
        dec = entry.get("no_source_decision") or {}
        lines.append(f"| [{e(song['title'])}]({song['url']}) | {song['created_at'][:10]} | "
                     f"{song['duration_seconds']:.1f}s | {dec.get('date', '?')} | "
                     f"{e(dec.get('reason') or '')} | {len(entry['sources'])} |")
    lines.append("")
    lines.append(f"## Songs with no reviewable candidate ({len(no_reviewable)}) — "
                 "duration-only hits on unrelated titles, none copied")
    lines.append("")
    lines.append("| Suno song | created | dur |")
    lines.append("|---|---|---|")
    for s in sorted(no_reviewable, key=lambda s: s["created_at"]):
        lines.append(f"| [{e(s['title'])}]({s['url']}) | {s['created_at'][:10]} | "
                     f"{s['duration_seconds']:.1f}s |")
    lines.append("")
    lines.append(f"## Songs with no local source ({len(no_source)}) — cannot upload from local "
                 "(Suno stream URLs are encrypted for anonymous clients)")
    lines.append("")
    lines.append("| Suno song | created | dur |")
    lines.append("|---|---|---|")
    for s in sorted(no_source, key=lambda s: s["created_at"]):
        lines.append(f"| [{e(s['title'])}]({s['url']}) | {s['created_at'][:10]} | "
                     f"{s['duration_seconds']:.1f}s |")
    lines.append("")
    with open(path, "w") as f:
        f.write("\n".join(lines))


REVIEW_CSS = """
/* Styling follows the Mondocraft UI style bible.
   Dark teal — the default theme: same tokens, chip/button/input treatments,
   11px uppercase accent section labels, 14px/1.4 system-ui. */
:root {
  color-scheme: dark;
  --bg: #091216;
  --sidebar: #0d1d23;
  --panel: #102127;
  --panel2: #182d34;
  --line: #2b4852;
  --text: #e7f1f3;
  --dim: #9aafb5;
  --accent: #2ea9bf;
  --accent2: #135f70;
  --bad: #ff7676;
  --ok: #43bbca;
  --warn: #dbc181;
}
* { box-sizing: border-box; }
body { font: 14px/1.4 system-ui, sans-serif; margin: 0; background: var(--bg); color: var(--text); }
header { background: var(--sidebar); padding: 12px 20px; border-bottom: 1px solid var(--line); }
h1 { font-size: 15px; font-weight: 600; margin: 0 0 8px; }
#controls { display: flex; gap: 14px; align-items: center; flex-wrap: wrap; margin-bottom: 6px; }
#controls label { font-size: 12px; color: var(--dim); }
#controls input[type="checkbox"] { accent-color: var(--accent); }
button { background: var(--panel2); color: var(--text); border: 1px solid var(--line); border-radius: 6px; padding: 7px 12px; font: inherit; cursor: pointer; }
button:hover { border-color: var(--accent); }
button:focus-visible { outline: 1px solid var(--accent); outline-offset: 1px; border-color: var(--accent); }
#cp { background: var(--accent2); border-color: var(--accent); font-weight: 600; padding: 8px 12px; }
#cp:hover { background: var(--accent); color: #08252c; }
#count { font-weight: 600; }
#lockbar { font-size: 12px; margin: 4px 0 6px; padding: 7px 10px; border-radius: 6px;
  border: 1px solid var(--warn); color: var(--warn); max-width: 110ch; }
#lockbar.empty { border-color: var(--line); color: var(--dim); }
#jsr { width: 100%; max-width: 110ch; min-height: 140px; margin-top: 6px;
  background: var(--panel2); color: var(--text); border: 1px solid var(--line);
  border-radius: 6px; padding: 7px 9px; font: 12px/1.4 ui-monospace, monospace; }
.instr { color: var(--dim); font-size: 12px; margin: 4px 0 0; }
details.instr summary { cursor: pointer; }
details.instr p { margin: 6px 0 0; max-width: 95ch; line-height: 1.5; }
main { padding: 8px 20px 40px; }
h2.sec { margin: 26px 0 6px; font-size: 11px; font-weight: 600; text-transform: uppercase; letter-spacing: .08em; color: var(--accent); border-bottom: 1px solid var(--line); padding-bottom: 4px; }
.card { border: 1px solid var(--line); border-radius: 8px; padding: 8px; margin: 12px 0; background: var(--panel); }
.card h3 { margin: 0 0 6px; font-size: 14px; font-weight: 600; }
.card code { word-break: break-all; }
.meta { color: var(--dim); font-weight: 400; font-size: 12px; }
.warn { color: var(--warn); font-size: 12px; margin: 4px 0; }
.track { margin: 8px 0; padding: 6px 8px; border-left: 3px solid var(--line); background: var(--panel2); border-radius: 4px; }
.track.local { border-left-color: var(--accent); }
.thead { font-size: 13px; margin-bottom: 4px; }
.thead > span { color: var(--dim); margin-left: 8px; }
.hintline { display: block; color: var(--dim); font-size: 12px; }
.pickline { display: none; margin: 6px 0; padding: 6px 9px; border-radius: 6px;
  border: 1px solid var(--ok); color: var(--ok); font-size: 13px; }
.pickline.on { display: block; }
.pickline code { color: inherit; word-break: break-all; }
audio { width: 100%; max-width: 620px; height: 32px; }
.pick { display: inline-block; margin: 6px 14px 0 0; font-size: 13px; }
.pick input { accent-color: var(--accent); }
.note { width: 100%; margin-top: 8px; background: var(--panel2); color: var(--text); border: 1px solid var(--line); border-radius: 6px; padding: 7px 9px; font: inherit; }
.note:focus { outline: 1px solid var(--accent); border-color: var(--accent); }
a { color: var(--accent); }
.badge { display: inline-block; padding: 4px 9px; border-radius: 14px; font-size: 12px; margin-left: 6px; background: var(--panel2); border: 1px solid var(--line); color: var(--dim); }
.badge.exact, .badge.ev-consistent, .badge.confirmed, .badge.st-confirmed, .badge.st-resolved { color: var(--ok); border-color: var(--ok); }
.badge.close, .badge.near, .badge.tie, .badge.amb-dur, .badge.ev-plausible, .badge.st-decision, .badge.st-needs-confirmation { color: var(--warn); border-color: var(--warn); }
.badge.probable, .badge.prob-close { color: var(--accent); border-color: var(--accent); }
.badge.ev-distant { color: var(--dim); }
.badge.alt { color: var(--dim); border-style: dashed; }
.badge.prop { color: var(--accent); border-color: var(--accent); border-style: dashed; }
.track.distant { opacity: 0.55; }
.track.distant .thead > code { color: var(--dim); }
.row { border: 1px solid var(--line); border-radius: 8px; padding: 8px; margin: 8px 0; background: var(--panel); font-size: 13px; }
.row .proposal { margin-top: 4px; }
.row audio { max-width: 420px; height: 28px; margin-top: 4px; }
.row code { word-break: break-all; }
.card.decided { border-left: 3px solid var(--ok); opacity: 0.85; }
.empty { color: var(--dim); font-size: 12px; margin: 8px 0; }
"""

REVIEW_JS = """
const KEY = "__STORE_KEY__";
const FILES = __FILES_JSON__;
const EXPORTED_KEY = KEY + "::exported-at";
function load() { try { return JSON.parse(localStorage.getItem(KEY) || "{}"); } catch (e) { return {}; } }
function persist(s) { localStorage.setItem(KEY, JSON.stringify(s)); }
function esc(t) { const d = document.createElement("div"); d.textContent = t; return d.innerHTML; }
function radios(f) { return Array.from(document.querySelectorAll('[name="s' + f.i + '"]')); }
function radioFor(f, stored) {
  // Picks are stored by FILENAME, not by radio index: regenerating the page
  // renumbers cards and reorders candidates, and a stored index then silently
  // selects a different file. Old saves hold an index - honour it only when it
  // still points at the same file.
  const rs = radios(f);
  const byName = rs.find(r => r.dataset.wav === stored);
  if (byName) return byName;
  if (stored === "none" || stored === "skip") return rs.find(r => r.value === stored);
  if (/^\\d+$/.test(stored)) {
    const byIdx = rs.find(r => r.value === stored);
    if (byIdx && (f.wavs[parseInt(stored, 10)] || null) === (byIdx.dataset.wav || null)) return byIdx;
  }
  return null;
}
function choiceOf(f, r) {
  if (!r) return null;
  if (r.dataset.wav) {
    const k = f.wavs.indexOf(r.dataset.wav);
    if (k >= 0) return k;
  }
  return r.value;
}
function showPick(f, r) {
  const line = document.querySelector('[data-pickline-idx="' + f.i + '"]');
  if (!line) return;
  if (!r) { line.classList.remove("on"); line.textContent = ""; return; }
  line.classList.add("on");
  if (r.dataset.wav) {
    line.innerHTML = "Your pick: <code>" + esc(r.dataset.wav) +
      "</code> — Copy the review JSON, or read this filename. review_locks.py turns the JSON into lock lines.";
  } else if (r.value === "none") {
    line.innerHTML = "Your pick: <b>no local source</b> for this song.";
  } else {
    line.innerHTML = "Skipped — not decided yet.";
  }
}
function moveToDecided(card) {
  if (!card || card.closest("#decided-list")) return;
  const list = document.getElementById("decided-list");
  const empty = list.querySelector(".empty");
  if (empty) empty.remove();
  card.classList.add("decided");
  list.prepend(card);
}
function moveToOpen(card) {
  if (!card || card.closest("#decision-cards")) return;
  card.classList.remove("decided");
  document.getElementById("decision-cards").appendChild(card);
}
function isDecided(v) { return !!v && v !== "skip"; }
function refreshCount() {
  const s = load();
  const done = FILES.filter(f => isDecided(s[f.suno_id])).length;
  document.getElementById("count").textContent = done + " / " + FILES.length + " decided";
  const bar = document.getElementById("lockbar");
  if (!bar) return;
  const when = s[EXPORTED_KEY];
  if (!done) {
    bar.className = "empty";
    bar.textContent = "Nothing decided yet. A radio click is saved in THIS browser only — " +
      "the matcher cannot see it until you hand over the review JSON.";
  } else {
    bar.className = "";
    bar.textContent = done + " decision" + (done === 1 ? "" : "s") +
      " saved in THIS BROWSER only — the matcher cannot see them. Press " +
      "'Copy review JSON' or Download it, then run review_locks.py on that " +
      "file. Until then the decision is not locked." +
      (when ? " Last export from this browser: " + when +
              " — anything decided after that is not in it, export again." : "");
  }
}
function applyFilter() {
  const only = document.getElementById("unreviewed").checked;
  const s = load();
  for (const f of FILES) {
    const el = document.getElementById("card" + f.i);
    if (!el) continue;
    el.style.display = (only && isDecided(s[f.suno_id])) ? "none" : "";
  }
}
function applyDistant() {
  const hide = document.getElementById("distant").checked;
  document.querySelectorAll(".track.local.distant").forEach(el => {
    el.style.display = hide ? "none" : "";
  });
}
function buildExport() {
  const s = load();
  const out = [];
  for (const f of FILES) {
    const stored = s[f.suno_id];
    if (!stored) continue;
    const r = radioFor(f, stored);
    const choice = r ? choiceOf(f, r) : stored;
    const entry = { suno_id: f.suno_id, title: f.title, url: f.url,
                    created: f.created, duration_seconds: f.dur,
                    is_remix: f.remix, already_private: f.private, choice: choice };
    if (typeof choice === "number") {
      entry.source_wav = f.wavs[choice] || null;
      entry.choice_index = choice;
    }
    const noteEl = document.querySelector('[data-note-idx="' + f.i + '"]');
    if (noteEl && noteEl.value.trim()) entry.note = noteEl.value.trim();
    out.push(entry);
  }
  return out;
}
function showJson() {
  const txt = JSON.stringify(buildExport(), null, 1);
  const ta = document.getElementById("jsr");
  if (ta) ta.value = txt;
  const panel = document.getElementById("jsonpanel");
  if (panel) panel.open = true;
  return txt;
}
function markExported() {
  const s = load();
  s[EXPORTED_KEY] = new Date().toLocaleString();
  persist(s);
  refreshCount();
}
function downloadJson() {
  const txt = showJson();
  const blob = new Blob([txt], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "__EXPORT_NAME__";
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(a.href);
  markExported();
}
async function copyJson() {
  const txt = showJson();
  try {
    await navigator.clipboard.writeText(txt);
    alert("Review JSON copied to clipboard. Run review_locks.py on it to record the locks.");
  } catch (e) {
    const ta = document.getElementById("jsr");
    if (ta) { ta.focus(); ta.select(); }
    alert("Clipboard blocked: the JSON is shown in the box below (and in the " +
          "Download file) - copy it from there or press Download review JSON.");
  }
  markExported();
}
document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("audio").forEach(a => { a.volume = 0.4; });
  const s = load();
  for (const f of FILES) {
    const stored = s[f.suno_id];
    if (stored) {
      const card = document.getElementById("card" + f.i);
      const r = radioFor(f, stored);
      if (r) {
        r.checked = true;
        showPick(f, r);
        if (r.value === "skip") moveToOpen(card); else moveToDecided(card);
      } else {
        const line = document.querySelector('[data-pickline-idx="' + f.i + '"]');
        if (line) {
          line.classList.add("on");
          const what = /^\\d+$/.test(stored)
            ? "candidate number " + stored + " of this card"
            : "<code>" + esc(stored) + "</code>";
          line.innerHTML = "Your saved pick — " + what +
            " — is not offered by this version of the page. Re-pick if that changed.";
        }
        moveToDecided(card);
      }
    }
    const noteEl = document.querySelector('[data-note-idx="' + f.i + '"]');
    if (noteEl && s[f.suno_id + "::note"]) noteEl.value = s[f.suno_id + "::note"];
  }
  document.querySelectorAll('input[type=radio][name^="s"]').forEach(r => {
    r.addEventListener("change", () => {
      const card = r.closest(".card");
      const f = FILES.find(x => x.suno_id === card.dataset.suno);
      const st = load();
      st[card.dataset.suno] = r.dataset.wav || r.value;
      persist(st);
      if (f) showPick(f, r);
      refreshCount();
      if (r.value === "skip") moveToOpen(card); else moveToDecided(card);
      applyFilter();
    });
  });
  document.querySelectorAll("[data-note-idx]").forEach(n => {
    n.addEventListener("change", () => {
      const st = load();
      st[n.closest(".card").dataset.suno + "::note"] = n.value;
      persist(st);
    });
  });
  document.getElementById("unreviewed").addEventListener("change", applyFilter);
  document.getElementById("distant").addEventListener("change", applyDistant);
  document.getElementById("dl").addEventListener("click", downloadJson);
  document.getElementById("cp").addEventListener("click", copyJson);
  document.getElementById("reset").addEventListener("click", () => {
    if (confirm("Clear all saved picks and notes for this review?")) {
      localStorage.removeItem(KEY);
      location.reload();
    }
  });
  refreshCount();
  applyFilter();
});
"""

REVIEW_PAGE = """<!doctype html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
__CSS__
</style>
</head>
<body>
<header>
<h1>__TITLE__</h1>
<div id="controls">
  <span id="count">0 / 0 decided</span>
  <label><input type="checkbox" id="unreviewed"> show unreviewed only</label>
  <label><input type="checkbox" id="distant"> hide distant candidates</label>
  <button id="cp">Copy review JSON</button>
  <button id="dl">Download review JSON</button>
  <button id="reset">Clear saved picks</button>
</div>
<div id="lockbar"></div>
<details class="instr" id="jsonpanel"><summary>Review JSON (for review_locks.py)</summary>
<p>Opens when you Copy or Download. Save this text as a <code>.json</code> file
and run <code>review_locks.py</code> on it. That appends lock lines. Until you
do that, the matcher knows nothing about your picks.</p>
<textarea id="jsr" readonly spellcheck="false"></textarea>
</details>
<details class="instr"><summary>How to use this page</summary>
<p>Top: songs needing your decision — play a candidate, then click its radio, or
choose "no local source" / "skip". <b>No radio is preselected:</b> an empty card
is not a decision, and the matcher's own suggestion is labelled "matcher's
proposal" instead of being clicked for you. Your pick is shown in a green line on
the card, so the chosen filename is visible without exporting. The card moves to
"Decided" once you pick; "skip" moves it back up. Below: <b>Resolved</b> songs
need no action, <b>Closed</b> songs are decisions already locked in the TSVs, and
<b>No reviewable candidates</b> lists songs with no usable local source. Picks
live in this browser only — Copy or Download the JSON before closing the page,
and again after any later change.</p>
__GATENOTE__
</details>
</header>
<main>
<h2 class="sec" id="sec-decision">Needs your decision (__N_DECISION__)</h2>
<div id="decision-cards">
__DECISION__
</div>
<h2 class="sec" id="sec-decided">Decided in this session</h2>
<div id="decided-list">
<p class="empty">No picks yet — choose a source above and the card moves here.</p>
</div>
<h2 class="sec" id="sec-resolved">Resolved — no action needed (__N_RESOLVED__)</h2>
<div id="resolved-list">
__RESOLVED__
</div>
<h2 class="sec" id="sec-locked">Closed — no local source, your decision (__N_LOCKED__)</h2>
<div id="locked-list">
__LOCKED__
</div>
<h2 class="sec" id="sec-none">No reviewable local candidates (__N_NONE__)</h2>
<div id="none-list">
__NONE__
</div>
</main>
<script>
__JS__
</script>
</body>
</html>
"""

TIER_BADGE = {"matched-exact": ("exact", "exact"), "matched-close": ("close", "close"),
              "near-miss": ("near", "near"), "ambiguous-tie": ("tie", "tie"),
              "probable-renamed": ("probable", "renamed?"),
              "probable-close": ("prob-close", "close, no title"),
              "ambiguous-duration": ("amb-dur", "multi-hit"),
              "duration-alternate": ("alt", "not proposed")}
EVIDENCE_BADGE = {"consistent": ("ev-consistent", "date consistent"),
                  "plausible": ("ev-plausible", "date plausible"),
                  "distant": ("ev-distant", "date distant")}


def _source_badges(w):
    """Tier + evidence badges for one candidate row."""
    badges = []
    if w.get("confirmed"):
        badges.append('<span class="badge confirmed">confirmed ✓</span>')
    cls, label = TIER_BADGE.get(w["conf"], ("near", w["conf"]))
    badges.append(f'<span class="badge {cls}">{html_mod.escape(label)}</span>')
    ev = w.get("evidence")
    if ev in EVIDENCE_BADGE:
        ev_cls, ev_label = EVIDENCE_BADGE[ev]
        days = w.get("date_days")
        if days is not None:
            ev_label += f' ({days}d)'
        badges.append(f'<span class="badge {ev_cls}">{html_mod.escape(ev_label)}</span>')
    return badges


def _track_row(i, w, html_dir, k, alt=False):
    """One candidate file row inside a decision card: info line, player,
    source radio. Returns (html, next_radio_index) — the index is what the
    JSON export maps a numeric choice back to, so alternates rendered after
    the proposed candidates keep the same numbering. The radio carries its
    filename in data-wav: the page stores picks by filename, because card
    numbers and candidate order move when the page is regenerated."""
    e = html_mod.escape
    dur = f'{w["wav_dur"]:.1f}s' if w.get("wav_dur") is not None else "?"
    d = w.get("diff_s")
    delta = f"{d:+.1f}s" if d is not None else "?"
    size_mb = (w.get("size") or 0) / 2 ** 20
    bits = f'{dur} · Δ {delta} · {size_mb:.0f} MB'
    if w.get("wav_mtime"):
        bits += f' · file date {w["wav_mtime"]}'
    badges = _source_badges(w)
    ev = w.get("evidence")
    distant = ev == "distant" and not w.get("confirmed")
    if not w.get("dest"):
        return (f'<div class="hintline">no local copy yet — ask for a copy: '
                f'<code>{e(w["wav"])}</code> ({e(bits)})</div>'), k
    track_cls = "track local distant" if distant else "track local"
    rel = os.path.relpath(w["dest"], html_dir).replace(os.sep, "/")
    label = ("source for this song (the matcher proposes it for another song)"
             if alt else "source for this song")
    if k == 0 and not alt:
        badges.append('<span class="badge prop">matcher\'s proposal</span>')
    return (f'<div class="{track_cls}"><div class="thead"><code>{e(w["wav"])}</code>'
            f'<span>{e(bits)}</span>{"".join(badges)}</div>'
            f'<audio controls preload="metadata" src="{e(rel, True)}"></audio>'
            f'<label class="pick"><input type="radio" name="s{i}" value="{k}"'
            f' data-wav="{e(w["wav"], True)}"> {label}</label></div>'), k + 1


def _song_card(i, song, wavs, html_dir, private_flag, status="",
               alternates=(), alt_more=0):
    """Decision card: the Suno song (upload unit) with its listenable
    candidate WAVs as source radios (best-evidence first; the best one is
    badged as the matcher's proposal, none is preselected — a filled radio
    must mean a decision). A pickline div is filled by the page script with
    the filename chosen, so the decision is readable off the screen.
    Relevant candidates without a local copy render as one compact
    ask-for-copy hint — no player, no radio. Duration alternates (files the
    matcher proposes for another song whose duration also fits here) render
    below, listenable and pickable, labelled not proposed; alt_more counts
    the ones left in the results JSON."""
    e = html_mod.escape
    sid = song["id"]
    meta = (f'{song["created_at"][:10]} · {song["duration_seconds"]:.1f}s'
            + (" · remix" if song["is_remix"] else ""))
    pickable = [w for w in wavs if w.get("dest")]
    status_chip = ""
    if status:
        status_chip = f' <span class="badge st-{e(status, True)}">{e(status)}</span>'
    out = [f'<article class="card" id="card{i}" data-suno="{e(sid, True)}">',
           f'<h3><a href="{e(song["url"], True)}">{e(song["title"])}</a>'
           f' <span class="meta">{e(meta)} · {len(pickable)} listenable candidate'
           f'{"" if len(pickable) != 1 else "s"}</span>{status_chip}</h3>']
    if private_flag:
        out.append('<div class="warn">already private on Aethr — duplicate-upload check '
                   'before proposing this song for upload</div>')
    out.append('<div class="hintline">Listen, then pick the file that is the source '
               'for this song — or mark "no local source". Nothing is picked for you: '
               'a card with no filled radio is undecided. The pick is saved in this '
               'browser only until you run review_locks.py on the review JSON.</div>')
    out.append(f'<div class="pickline" data-pickline-idx="{i}"></div>')
    k = 0
    for w in wavs:
        row, k = _track_row(i, w, html_dir, k)
        out.append(row)
    if alternates:
        out.append('<div class="hintline">Also duration-compatible here, but the '
                   'filename title matches a different song — <b>not proposed</b>. '
                   "Pick one only if you are sure it is this song's source:</div>")
        for w in alternates:
            row, k = _track_row(i, w, html_dir, k, alt=True)
            out.append(row)
    if alt_more:
        out.append(f'<div class="hintline">+{alt_more} more duration-compatible '
                   'files for this song are in the results JSON.</div>')
    out.append('<div class="track cand"><span class="thead">Verdict:</span><br>'
               f'<label class="pick"><input type="radio" name="s{i}" value="none"> no local source for this song</label>'
               f'<label class="pick"><input type="radio" name="s{i}" value="skip"> skip / decide later</label></div>')
    out.append(f'<input type="text" class="note" data-note-idx="{i}" placeholder="note (optional) — saved in this browser">')
    out.append("</article>")
    return "\n".join(out)


def _resolved_row(entry, html_dir):
    """Compact bottom-section row for a song the matcher resolved: song
    info + the proposed source. No radios — the decision is made."""
    e = html_mod.escape
    song = entry["song"]
    meta = (f'{song["created_at"][:10]} · {song["duration_seconds"]:.1f}s'
            + (" · remix" if song["is_remix"] else ""))
    w = entry["sources"][0]
    badges = _source_badges(w)
    dur = f'{w["wav_dur"]:.1f}s' if w.get("wav_dur") is not None else "?"
    d = w.get("diff_s")
    delta = f"{d:+.1f}s" if d is not None else "?"
    ev = w.get("evidence")
    distant = ev == "distant" and not w.get("confirmed")
    cls = "row track local distant" if distant else "row"
    out = [f'<div class="{cls}">'
           f'<a href="{e(song["url"], True)}">{e(song["title"])}</a>'
           f' <span class="meta">{e(meta)}</span>'
           + (' <span class="warn">already private on Aethr — duplicate-upload '
              'check</span>' if entry.get("private") else "")
           + '</div>']
    out.append(f'<div class="proposal">→ <code>{e(w["wav"])}</code>'
               f' <span class="meta">{dur} · Δ {delta}</span>{"".join(badges)}')
    if w.get("dest"):
        rel = os.path.relpath(w["dest"], html_dir).replace(os.sep, "/")
        out.append(f'<audio controls preload="metadata" src="{e(rel, True)}"></audio>')
    else:
        out.append('<div class="hintline">no local copy yet — ask for a copy '
                   'before its upload batch</div>')
    alts = entry.get("alternates") or []
    if alts:
        names = ", ".join(f"<code>{e(a['wav'])}</code>"
                          f" <span class=\"meta\">Δ{a['diff_s']:+.1f}s</span>"
                          for a in alts[:MAX_ALTERNATE_ROWS])
        more = (f" <span class=\"meta\">(+{len(alts) - MAX_ALTERNATE_ROWS} more "
                "in the results JSON)</span>"
                if len(alts) > MAX_ALTERNATE_ROWS else "")
        out.append(f'<div class="hintline">also duration-compatible (title points '
                   f"elsewhere) — not proposed: {names}{more}</div>")
    out.append("</div>")
    return "\n".join(out)


def _none_row(song, reason=""):
    """Compact bottom-section row for a song with no reviewable local
    candidates."""
    e = html_mod.escape
    meta = (f'{song["created_at"][:10]} · {song["duration_seconds"]:.1f}s'
            + (" · remix" if song["is_remix"] else ""))
    hint = f'<div class="hintline">{e(reason)}</div>' if reason else ""
    return (f'<div class="row"><a href="{e(song["url"], True)}">{e(song["title"])}</a>'
            f' <span class="meta">{e(meta)}</span>{hint}</div>')


def write_review_html(by_song, no_reviewable, no_source, html_out, store_key,
                      export_name, gate_note="", private_titles=None):
    """Review page in decision order: songs needing the user's pick come
    first (cards with radios); picking a source auto-moves the card to the
    bottom "Decided" section. Resolved songs follow as compact rows (the
    matcher's proposal, no radios), then songs with no reviewable local
    candidates. Selections persist in localStorage and export as JSON for
    review_locks.py to turn into TSV locks."""
    private_titles = private_titles or set()
    html_dir = os.path.dirname(os.path.abspath(html_out)) or "."
    files_json = []
    decision_cards = []
    resolved_rows = []
    locked_rows = []
    none_rows = []
    i = 0
    decision_ids = sorted((sid for sid, x in by_song.items()
                           if x["status"] == "decision"),
                          key=lambda k: by_song[k]["song"]["title"].casefold())
    for sid in decision_ids:
        entry = by_song[sid]
        song = entry["song"]
        # sources arrive best-evidence-first from build_plan
        wavs = list(entry["sources"])
        alts = list(entry.get("alternates") or [])
        shown_alts = alts[:MAX_ALTERNATE_ROWS]
        pickable = [w for w in wavs + shown_alts if w.get("dest")]
        priv = entry.get("private", False)
        files_json.append({
            "i": i, "suno_id": sid, "title": song["title"], "url": song["url"],
            "created": song["created_at"][:10], "dur": song["duration_seconds"],
            "remix": song["is_remix"], "private": priv,
            "n_wavs": len(pickable), "wavs": [w["wav"] for w in pickable],
        })
        decision_cards.append(_song_card(i, song, wavs, html_dir, priv,
                                         entry.get("status", ""), shown_alts,
                                         len(alts) - len(shown_alts)))
        i += 1
    resolved_ids = sorted((sid for sid, x in by_song.items()
                           if x["status"] not in ("decision", "no-source-decided")),
                          key=lambda k: (by_song[k]["status"] != "confirmed",
                                         by_song[k]["song"]["created_at"]))
    for sid in resolved_ids:
        resolved_rows.append(_resolved_row(by_song[sid], html_dir))
    for sid in sorted((sid for sid, x in by_song.items()
                       if x["status"] == "no-source-decided"),
                      key=lambda k: by_song[k]["song"]["created_at"]):
        entry = by_song[sid]
        dec = entry.get("no_source_decision") or {}
        why = (f"closed {dec.get('date', '?')} — you decided none of these is "
               "the source" + (f": {dec['reason']}" if dec.get("reason") else ""))
        locked_rows.append(_none_row(entry["song"], why))
    for s in sorted(no_reviewable, key=lambda s: s["created_at"]):
        none_rows.append(_none_row(s))
    for s in sorted(no_source, key=lambda s: s["created_at"]):
        none_rows.append(_none_row(s, "no local candidate"))
    js = (REVIEW_JS
          .replace("__STORE_KEY__", store_key)
          .replace("__EXPORT_NAME__", export_name)
          .replace("__FILES_JSON__", json.dumps(files_json).replace("</", "<\\/")))
    page = (REVIEW_PAGE
            .replace("__TITLE__", "Suno song → local source review — " + store_key)
            .replace("__CSS__", REVIEW_CSS)
            .replace("__JS__", js)
            .replace("__GATENOTE__", gate_note)
            .replace("__N_DECISION__", str(len(decision_cards)))
            .replace("__N_RESOLVED__", str(len(resolved_rows)))
            .replace("__N_LOCKED__", str(len(locked_rows)))
            .replace("__N_NONE__", str(len(none_rows)))
            .replace("__DECISION__", "\n".join(decision_cards))
            .replace("__RESOLVED__", "\n".join(resolved_rows))
            .replace("__LOCKED__", "\n".join(locked_rows))
            .replace("__NONE__", "\n".join(none_rows)))
    with open(html_out, "w") as f:
        f.write(page)


def write_report(results, args, tiers, harvest_path, harvest_count, wav_dir_label,
                 copy_stats, removed, removed_bytes, total_files, by_song,
                 no_source, no_reviewable, from_json):
    def fmt_dur(d):
        return f"{d:.1f}s" if d is not None else "?"

    def fmt_cands(r):
        """Ranked candidate list for one file: rank, song link, Δ, evidence."""
        out = []
        for rank, c in enumerate(r["candidates"], 1):
            if c.get("diff_s") is not None:
                ev = c.get("evidence") or "date unknown"
                days = c.get("date_days")
                ev_s = f"{ev} ({days}d)" if days is not None else ev
                out.append(f'{rank}. [{html_mod.escape(c["title"])}]({c["url"]}) '
                           f'Δ{c["diff_s"]:+.1f}s — {ev_s}')
            else:
                out.append(f'{rank}. [{html_mod.escape(c["title"])}]({c["url"]})')
        alts = r.get("alternates") or []
        if alts:
            names = ", ".join(
                f'[{html_mod.escape(a["title"])}]({a["url"]}) Δ{a["diff_s"]:+.1f}s'
                for a in alts[:MAX_ALTERNATE_ROWS])
            more = (f" (+{len(alts) - MAX_ALTERNATE_ROWS} more)"
                    if len(alts) > MAX_ALTERNATE_ROWS else "")
            out.append("<i>also duration-compatible, title points elsewhere — "
                       f"not proposed: {names}{more}</i>")
        return "<br>".join(out)

    lines = []
    lines.append("# WAV -> Suno matching report (duration-first 1:1, v4)")
    lines.append("")
    gen_note = " (re-matched offline from a previous results JSON)" if from_json else ""
    lines.append(f"- Generated: {date.today().isoformat()} by `tools/suno-crawl/wav_suno_match.py`{gen_note}")
    lines.append(f"- WAV repository: `{wav_dir_label}` (top level; subfolders ignored)")
    lines.append(f"- Harvest: `{harvest_path}` ({harvest_count} songs)")
    lines.append(f"- Duration tiers: exact ≤{tiers[0]:g}s, match ≤{tiers[1]:g}s, "
                 f"near ≤{tiers[2]:g}s, tie ±{tiers[3]:g}s")
    lines.append(f"- Physical rule: a WAV more than {getattr(args, 'short_tol', tiers[0]):g}s "
                 "SHORTER than a published song is not that song's source (a download "
                 "of the render carries its length); longer files stay allowed")
    lines.append("- Duration alone is the primary key (titles are renamed at "
                 "publish); file-date evidence is soft only: consistent ≤14d, "
                 "plausible ≤60d, distant >60d")
    if args.aethr_private:
        lines.append("- Already-private Aethr titles supplied for duplicate annotation")
    if getattr(args, "confirmed", None):
        lines.append(f"- User-confirmed matches: `{args.confirmed}`")
    if getattr(args, "no_source", None):
        lines.append(f"- User-decided 'no local source': `{args.no_source}`")
    if copy_stats[0] or copy_stats[1]:
        lines.append(f"- Candidate copies: `{args.copy_dir}` — {copy_stats[0]} files, "
                     f"{copy_stats[1]/2**30:.2f} GiB present "
                     f"({args.copied} copied this run, {removed} stale culled)")
    lines.append("")
    lines.append("## Summary")
    lines.append("")
    lines.append(f"- Files processed: {total_files} (+{results['dirs']} subfolders ignored)")
    n_exact = sum(1 for r in results["matched"] if r["confidence"] == "matched-exact")
    n_close = sum(1 for r in results["matched"] if r["confidence"] == "matched-close")
    lines.append(f"- Matched 1:1 — corroborated by title+duration: {len(results['matched'])} "
                 f"({n_exact} exact, {n_close} close/Suno-rounding)")
    n_ren = sum(1 for r in results["probable"] if r["confidence"] == "probable-renamed")
    n_pc = sum(1 for r in results["probable"] if r["confidence"] == "probable-close")
    lines.append(f"- Probable — duration alone (renamed downloads?): {len(results['probable'])} "
                 f"({n_ren} within ±{tiers[0]:g}s exact tier — unique or date-resolved, "
                 f"{n_pc} within the ±{tiers[1]:g}s rounding tier)")
    lines.append(f"- Near-miss (corroborated, verify): {len(results['near-miss'])}")
    n_tie = sum(1 for r in results["ambiguous"] if r["confidence"] == "ambiguous-tie")
    n_ad = sum(1 for r in results["ambiguous"] if r["confidence"] == "ambiguous-duration")
    lines.append(f"- Ambiguous — user must pick: {len(results['ambiguous'])} "
                 f"({n_tie} corroborated ties, {n_ad} duration-only multi-hit)")
    lines.append(f"- Near-duration-only (verify; NOT in keep set): {len(results['near-duration'])}")
    lines.append(f"- Title-only (different recording / local mix): {len(results['title-only'])}")
    lines.append(f"- No Suno candidate: {len(results['unmatched'])}")
    lines.append(f"- Non-WAV skipped: {len(results['skipped_nonwav'])}")
    lines.append(f"- Header errors: {len(results['header_errors'])}")
    n_conf_files = sum(1 for b in KEEP_BUCKETS for r in results[b] if r.get("confirmed"))
    lines.append(f"- User-confirmed source matches: {n_conf_files}")
    n_conf_songs = sum(1 for x in by_song.values() if x["status"] == "confirmed")
    n_res_songs = sum(1 for x in by_song.values() if x["status"] == "resolved")
    n_dec_songs = sum(1 for x in by_song.values() if x["status"] == "decision")
    n_lock_songs = sum(1 for x in by_song.values()
                       if x["status"] == "no-source-decided")
    lines.append(f"- Upload plan: {len(by_song)} songs with a reviewable source "
                 f"({n_conf_songs} confirmed, {n_res_songs} resolved by the "
                 f"matcher, {n_dec_songs} need the user's decision, "
                 f"{n_lock_songs} closed by a 'no local source' decision), "
                 f"{len(no_reviewable)} with candidates but none reviewable, "
                 f"{len(no_source)} without a local candidate")
    ev_counts = {}
    for b in ("probable", "ambiguous"):
        for r in results[b]:
            if r["confidence"] in ("probable-renamed", "probable-close",
                                   "ambiguous-duration"):
                t = r.get("evidence") or "unknown"
                ev_counts[t] = ev_counts.get(t, 0) + 1
    if ev_counts:
        lines.append(f"- Duration-only files by best file-date evidence: "
                     + ", ".join(f"{k}: {v}" for k, v in
                                 sorted(ev_counts.items(),
                                        key=lambda kv: EVIDENCE_RANK.get(kv[0], 9))))
    lines.append("")
    locked = {sid: x for sid, x in by_song.items()
              if x["status"] == "no-source-decided"}
    lines.append(f"## Closed — no local source ({len(locked)}) — user decision, "
                 "not re-proposed by later runs")
    lines.append("")
    if not locked:
        lines.append("_none_")
    else:
        lines.append("| Suno song | created | dur | decided | why | candidates still listed |")
        lines.append("|---|---|---|---|---|---|")
        for sid in sorted(locked, key=lambda k: locked[k]["song"]["created_at"]):
            entry = locked[sid]
            song = entry["song"]
            dec = entry.get("no_source_decision") or {}
            lines.append(f"| `{html_mod.escape(song['title'])}` | "
                         f"{song['created_at'][:10]} | {song['duration_seconds']:.1f}s | "
                         f"{dec.get('date', '?')} | "
                         f"{html_mod.escape(dec.get('reason') or '')} | "
                         f"{len(entry['sources'])} |")
    lines.append("")

    def table(rows, title):
        lines.append(f"## {title} ({len(rows)})")
        lines.append("")
        if not rows:
            lines.append("_none_")
            lines.append("")
            return
        lines.append("| WAV | file date | dur | candidates (ranked: song, Δ, evidence) | notes |")
        lines.append("|---|---|---|---|---|")
        for r in rows:
            conf_mark = " ✓confirmed" if r.get("confirmed") else ""
            notes_cell = html_mod.escape("; ".join(
                n.replace("|", "∣") for n in r["notes"]))
            lines.append(f"| `{html_mod.escape(r['name'])}` | {r.get('mtime') or '?'} | "
                         f"{fmt_dur(r['duration'])} | {fmt_cands(r)}{conf_mark} | "
                         f"{notes_cell} |")
        lines.append("")

    confirmed_rows = [r for b in KEEP_BUCKETS for r in results[b] if r.get("confirmed")]
    table(confirmed_rows, "Confirmed by user (verified source matches)")
    table(results["matched"], "Matched 1:1 — corroborated (exact + close tiers)")
    table(results["probable"], "Probable — duration alone (renamed downloads?)")
    table(results["near-miss"], "Near-miss — corroborated, verify")
    table(results["ambiguous"], "Ambiguous — user must pick (ranked by file-date proximity)")
    table(results["near-duration"], "Near-duration-only — 3-5s off, no corroboration (verify; not in keep set)")
    table(results["title-only"], "Title-only — different recording (local mixes)")

    lines.append(f"## No Suno candidate ({len(results['unmatched'])}) — pre-Suno work or local/Aethr-only mixes")
    lines.append("")
    lines.append("| WAV | file date | dur | suggested Aethr title |")
    lines.append("|---|---|---|---|")
    for r in results["unmatched"]:
        lines.append(f"| `{html_mod.escape(r['name'])}` | {r.get('mtime') or '?'} | "
                     f"{fmt_dur(r['duration'])} | {html_mod.escape(r['aethr_title'])} |")
    lines.append("")

    if results["skipped_nonwav"]:
        lines.append("## Non-WAV files skipped")
        lines.append("")
        for n in results["skipped_nonwav"]:
            lines.append(f"- `{n}`")
        lines.append("")
    if results["header_errors"]:
        lines.append("## WAV header errors (duration unknown)")
        lines.append("")
        for n in results["header_errors"]:
            lines.append(f"- `{n}`")
        lines.append("")

    with open(args.report_out, "w") as f:
        f.write("\n".join(lines))


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--wav-dir", help="WAV repository (top level scanned); "
                                      "not needed with --from-json")
    ap.add_argument("--harvest", help="suno-crawl JSON (default: newest "
                                      "suno-*.json in the current directory)")
    ap.add_argument("--report-out", default="wav-suno-match-report.md")
    ap.add_argument("--json-out", default="wav-suno-match.json")
    ap.add_argument("--plan-out", help="song-first upload plan markdown")
    ap.add_argument("--plan-json-out", help="song-first upload plan JSON")
    ap.add_argument("--copy-dir", help="copy the review/upload set here for offline work")
    ap.add_argument("--copy-missing", action="store_true",
                    help="copy keep-set files that have no local copy yet, from their "
                         "recorded source paths (reads the repository — opt-in; use "
                         "with --from-json to materialize newly-kept files)")
    ap.add_argument("--mtimes", help='JSON {"mtimes": {filename: "YYYY-MM-DD"}} with '
                                     "recovered file dates (soft evidence; e.g. parsed "
                                     "from a saved ls -la dump)")
    ap.add_argument("--confirmed", help="TSV of user-confirmed source matches: "
                                        "<wav filename><TAB><suno song id or url> "
                                        "per line; '#' comments allowed")
    ap.add_argument("--no-source", help="TSV of Suno songs the user decided have no "
                                        "local source: <suno song id or url><TAB><date>"
                                        "<TAB>reason per line; '#' comments allowed. "
                                        "Locked songs are closed, never re-surfaced as "
                                        "an open decision")
    ap.add_argument("--manifest", metavar="PATH", help="write a TSV audit of every "
                    "file in --copy-dir (bucket, proposal, candidates, keep/cull/review)")
    ap.add_argument("--no-cull", action="store_true",
                    help="do not delete stale copies from --copy-dir; report and log "
                         "them to cull-log.tsv as a dry run instead")
    ap.add_argument("--aethr-private", help="file with one already-uploaded Aethr title per line")
    ap.add_argument("--html-out", help="write the song-first review page (audio players, "
                                       "source radios, JSON export); best with --copy-dir")
    ap.add_argument("--dur-exact", type=float, default=DEFAULT_DUR_EXACT,
                    help="1:1 match tier, exact (seconds; default 0.5)")
    ap.add_argument("--dur-match", type=float, default=DEFAULT_DUR_MATCH,
                    help="1:1 match tier allowing Suno duration rounding (seconds; default 3)")
    ap.add_argument("--dur-near", type=float, default=DEFAULT_DUR_NEAR,
                    help="near-miss verify tier (seconds; default 5)")
    ap.add_argument("--tie-eps", type=float, default=DEFAULT_TIE_EPS,
                    help="corroborated songs within this |diff| of each other are "
                         "an ambiguous tie (seconds; default 0.15)")
    ap.add_argument("--short-tol", type=float, default=None,
                    help="physical rule: a WAV shorter than a published song by "
                         "more than this cannot be that song's source (seconds; "
                         "default = --dur-exact). Pass a value >= --dur-near to "
                         "disable the rule")
    ap.add_argument("--from-json", metavar="RESULTS.json",
                    help="re-match a previous results JSON offline using stored WAV "
                         "durations + the harvest (no repository access); culls the "
                         "copy folder and regenerates all outputs")
    args = ap.parse_args()
    tiers = (args.dur_exact, args.dur_match, args.dur_near, args.tie_eps)
    short_tol = args.short_tol if args.short_tol is not None else args.dur_exact
    args.short_tol = short_tol  # the report prints the effective window

    private_titles = set()
    if args.aethr_private:
        with open(args.aethr_private) as f:
            for line in f:
                n = norm_basic(line)
                if n:
                    private_titles.add(n)

    restored_mtis = {}
    if args.mtimes:
        with open(args.mtimes) as f:
            restored_mtis = json.load(f).get("mtimes") or {}

    confirmed_pairs = {}
    if args.confirmed:
        with open(args.confirmed) as f:
            for line in f:
                line = line.rstrip("\n")
                if not line.strip() or line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) < 2:
                    sys.exit(f"--confirmed: bad line (need TAB-separated "
                             f"wav + song id/url): {line[:60]}")
                wav_name, song_ref = parts[0].strip(), parts[1].strip()
                m = re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-"
                              r"[0-9a-f]{4}-[0-9a-f]{12}", song_ref)
                confirmed_pairs[wav_name] = m.group(0) if m else song_ref

    no_source_decisions = {}
    if args.no_source:
        with open(args.no_source) as f:
            for line in f:
                line = line.rstrip("\n")
                if not line.strip() or line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) < 2:
                    sys.exit(f"--no-source: bad line (need TAB-separated song "
                             f"id/url + date + reason): {line[:60]}")
                m = re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-"
                              r"[0-9a-f]{4}-[0-9a-f]{12}", parts[0])
                sid = m.group(0) if m else parts[0].strip()
                no_source_decisions[sid] = {
                    "date": parts[1].strip(),
                    "reason": parts[2].strip() if len(parts) > 2 else ""}

    results = {b: [] for b in ("matched", "probable", "near-miss", "ambiguous",
                               "near-duration", "title-only", "unmatched")}
    results["skipped_nonwav"] = []
    results["header_errors"] = []
    results["dirs"] = 0
    copied_bytes = 0
    copied = 0
    total_files = 0
    args.copied = 0

    old = None
    if args.from_json:
        with open(args.from_json) as f:
            old = json.load(f)
        harvest_path = old.get("harvest") or args.harvest
        if not harvest_path:
            sys.exit("--from-json: harvest path missing; pass --harvest")
        with open(harvest_path) as f:
            songs = json.load(f)["songs"]
        harvest_count = len(songs)
        wav_dir_label = old.get("wav_dir") or "(previous run)"
        copy_dir = args.copy_dir or old.get("copy_dir")
    else:
        if not args.wav_dir:
            sys.exit("--wav-dir is required unless --from-json is given")
        if args.harvest:
            harvest_path = args.harvest
        else:
            cached = sorted(glob.glob("suno-*.json"))
            if not cached:
                sys.exit("no harvest JSON found (pass --harvest, or place "
                         "suno-*.json in the current directory)")
            harvest_path = cached[-1]
        with open(harvest_path) as f:
            songs = json.load(f)["songs"]
        harvest_count = len(songs)
        wav_dir_label = args.wav_dir
        copy_dir = args.copy_dir
        if copy_dir:
            os.makedirs(copy_dir, exist_ok=True)

    durs, pairs, by_basic, by_base = build_catalog_index(songs)

    def finish_rec(name, stem, src, dest, size, mtime, dur, dur_src, rec_out):
        bucket, conf, matches, notes, alternates = rec_out
        if matches and private_titles and norm_basic(matches[0][0]["title"]) in private_titles:
            notes = notes + ["winner matches an already-private Aethr track - "
                             "check for duplicate upload"]
        if bucket in ("probable", "ambiguous") and emphasis_count(stem) >= 4:
            notes = notes + ["filename carries 4+ '+' emphasis markers (the "
                             "'stands out' convention) - likely a published "
                             "track"]
        aethr_title = clean_suggestion(stem)
        if bucket in KEEP_BUCKETS and matches:
            aethr_title = matches[0][0]["title"]
        evs = [date_evidence(mtime, s["created_at"])[0] for s, _ in matches]
        best_ev = min(evs, key=lambda t: EVIDENCE_RANK[t]) if evs else None
        return {
            "name": name, "src": src, "dest": dest, "size": size, "mtime": mtime,
            "duration": round(dur, 2) if dur is not None else None,
            "duration_source": dur_src, "mode": bucket, "confidence": conf,
            "aethr_title": aethr_title, "notes": notes,
            "evidence": best_ev, "confirmed": None,
            "candidates": [cand_view(s, d, mtime) for s, d in matches],
            "alternates": [cand_view(s, d, mtime) for s, d in alternates],
        }, bucket

    if args.from_json:
        recs = []
        for bucket_old, rows in old.get("files", {}).items():
            recs.extend(rows)
        for rec_old in recs:
            total_files += 1
            name = rec_old["name"]
            stem = os.path.splitext(name)[0]
            dur = rec_old.get("duration")
            mtime = restored_mtis.get(name) or rec_old.get("mtime")
            out = match_file(stem, dur, durs, pairs, by_basic, by_base, tiers,
                             mtime, short_tol)
            bucket = out[0]
            dest = None
            if copy_dir and bucket in KEEP_BUCKETS:
                cand = os.path.join(copy_dir, name)
                if os.path.exists(cand):
                    dest = cand
                    if mtime is None and os.path.getsize(cand) == rec_old.get("size"):
                        mtime = date.fromtimestamp(os.stat(cand).st_mtime).isoformat()
            rec, bucket = finish_rec(name, stem, rec_old.get("src"), dest,
                                     rec_old.get("size"), mtime, dur,
                                     rec_old.get("duration_source"), out)
            results[bucket].append(rec)
        results["skipped_nonwav"] = old.get("skipped_nonwav", [])
        results["header_errors"] = old.get("header_errors", [])
        results["dirs"] = old.get("dirs_ignored", 0)
        total_files += len(results["skipped_nonwav"])
    else:
        for entry in sorted(os.scandir(args.wav_dir), key=lambda e: e.name):
            if entry.is_dir(follow_symlinks=False):
                results["dirs"] += 1
                continue
            total_files += 1
            name = entry.name
            stem, ext = os.path.splitext(name)
            if ext.lower() != ".wav":
                results["skipped_nonwav"].append(name)
                continue
            st = entry.stat()
            size = st.st_size
            mtime = datetime.fromtimestamp(st.st_mtime).date().isoformat()
            dur, dur_src = wav_duration(entry.path)
            if dur is None:
                results["header_errors"].append(name)
            out = match_file(stem, dur, durs, pairs, by_basic, by_base, tiers,
                             mtime, short_tol)
            bucket = out[0]
            dest = None
            if copy_dir and bucket in KEEP_BUCKETS:
                dest = os.path.join(copy_dir, name)
                if not (os.path.exists(dest) and os.path.getsize(dest) == size):
                    shutil.copy2(entry.path, dest)
                    copied += 1
                    copied_bytes += size
            rec, bucket = finish_rec(name, stem, entry.path, dest, size, mtime,
                                     dur, dur_src, out)
            results[bucket].append(rec)

    # apply user-confirmed source matches (wav -> song id)
    conf_warnings = []
    if confirmed_pairs:
        by_name = {}
        for b in ("matched", "probable", "near-miss", "ambiguous",
                  "near-duration", "title-only", "unmatched"):
            for r in results[b]:
                by_name[r["name"]] = (b, r)
        for wav_name, song_id in confirmed_pairs.items():
            found = by_name.get(wav_name)
            if found is None:
                conf_warnings.append(f"confirmed: '{wav_name}' not among processed "
                                     "files - not applied")
                continue
            b, rec = found
            if rec.get("confirmed"):
                conf_warnings.append(f"confirmed: '{wav_name}' already confirmed for "
                                     "another song - not applied")
                continue
            hit = next((c for c in rec["candidates"] if c["id"] == song_id), None)
            # A user confirmation may also name a duration alternate: the file
            # is proposed for another song (its title matches there), but the
            # user listened and says it is THIS song's source.
            from_alternate = hit is None
            if from_alternate:
                hit = next((c for c in rec.get("alternates") or []
                            if c["id"] == song_id), None)
            if hit is not None:
                rec["confirmed"] = song_id
                rec["notes"].append(
                    f"user-confirmed source for '{hit['title']}'"
                    + (" (duration-compatible; the filename title matches a "
                       "different song, which this file is still proposed for)"
                       if from_alternate else ""))
                if b not in KEEP_BUCKETS:
                    # A user-confirmed pair is a decided match even when the
                    # automatic tiers could not propose it (e.g. the user
                    # located the file for a no-source song themselves) -
                    # promote it into the keep set so plan/review see it.
                    results[b].remove(rec)
                    results["probable"].append(rec)
                    rec["mode"] = "probable"
                    rec["notes"].append("promoted into keep set by confirmation")
            else:
                conf_warnings.append(f"confirmed: '{wav_name}' has no candidate song "
                                     f"{song_id} (duration too far off?) - not applied")

    # --copy-missing: materialize keep-set files that have no local copy yet
    copy_missing = 0
    missing_warnings = []
    if args.copy_missing and copy_dir:
        os.makedirs(copy_dir, exist_ok=True)
        for b in KEEP_BUCKETS:
            for rec in results[b]:
                if rec.get("dest"):
                    continue
                src = rec.get("src")
                if not src or not os.path.exists(src):
                    missing_warnings.append(f"copy-missing: '{rec['name']}' source "
                                            f"unavailable: {src}")
                    continue
                dest = os.path.join(copy_dir, rec["name"])
                try:
                    if not (os.path.exists(dest)
                            and os.path.getsize(dest) == rec.get("size")):
                        shutil.copy2(src, dest)
                        copy_missing += 1
                        copied_bytes += rec.get("size") or 0
                    rec["dest"] = dest
                except OSError as ex:
                    missing_warnings.append(f"copy-missing: '{rec['name']}': {ex}")

    args.copied = copied + copy_missing
    manifest_rows = 0
    if copy_dir and args.manifest:
        manifest_rows = write_manifest(results, copy_dir, args.manifest,
                                       (durs, pairs, by_basic, by_base), tiers)
    removed, removed_bytes = cull_copy_dir(results, copy_dir, args.no_cull)
    copy_stats = (0, 0)
    if copy_dir:
        present = [e for e in os.scandir(copy_dir)
                   if e.is_file() and e.name.lower().endswith(".wav")]
        copy_stats = (len(present), sum(e.stat().st_size for e in present))

    by_song, no_source, no_reviewable = build_plan(results, songs, private_titles,
                                                   no_source_decisions)

    write_report(results, args, tiers, harvest_path, harvest_count, wav_dir_label,
                 copy_stats, removed, removed_bytes, total_files, by_song,
                 no_source, no_reviewable, bool(args.from_json))

    with open(args.json_out, "w") as f:
        json.dump({
            "generated_at": date.today().isoformat(),
            "wav_dir": wav_dir_label,
            "harvest": harvest_path,
            "harvest_count": harvest_count,
            "tiers": {"exact": tiers[0], "match": tiers[1], "near": tiers[2],
                      "tie_eps": tiers[3], "short_tol": short_tol},
            "from_json": bool(args.from_json),
            "mtimes_source": args.mtimes,
            "copy_dir": copy_dir,
            "copied_this_run": copied + copy_missing,
            "copied_bytes": copied_bytes,
            "copy_missing_this_run": copy_missing,
            "cull_removed": removed,
            "cull_removed_bytes": removed_bytes,
            "copy_dir_files": copy_stats[0],
            "copy_dir_bytes": copy_stats[1],
            "confirmed_matches": {r["name"]: r["confirmed"]
                                  for b in KEEP_BUCKETS for r in results[b]
                                  if r.get("confirmed")},
            "confirmed_warnings": conf_warnings,
            "no_source_decisions": no_source_decisions,
            "plan": {"songs_with_source": len(by_song),
                     "songs_without_source": len(no_source),
                     "songs_no_reviewable_candidates": len(no_reviewable),
                     "songs_with_duration_alternates": sum(
                         1 for x in by_song.values() if x["alternates"]),
                     "duration_alternate_rows": sum(
                         len(x["alternates"]) for x in by_song.values()),
                     "song_status": {st: sum(1 for x in by_song.values()
                                             if x["status"] == st)
                                     for st in ("confirmed", "resolved",
                                                "decision",
                                                "no-source-decided")}},
            "counts": {k: len(v) for k, v in results.items() if isinstance(v, list)},
            "dirs_ignored": results["dirs"],
            "files": {k: v for k, v in results.items()
                      if k in ("matched", "probable", "near-miss", "ambiguous",
                               "near-duration", "title-only", "unmatched")},
            "skipped_nonwav": results["skipped_nonwav"],
            "header_errors": results["header_errors"],
        }, f, indent=1)

    if args.plan_out:
        write_plan_md(by_song, no_source, no_reviewable, args.plan_out, tiers,
                      harvest_path, harvest_count)
    if args.plan_json_out:
        with open(args.plan_json_out, "w") as f:
            json.dump({"generated_at": date.today().isoformat(),
                       "songs_with_source": [
                           {"song": e["song"], "private": e["private"],
                            "status": e["status"], "sources": e["sources"],
                            "alternates": e["alternates"]}
                           for e in sorted(by_song.values(),
                                           key=lambda e: e["song"]["created_at"])],
                       "songs_no_reviewable_candidates": [
                           {"id": s["id"], "title": s["title"], "url": s["url"],
                            "created_at": s["created_at"],
                            "duration_seconds": s["duration_seconds"]}
                           for s in sorted(no_reviewable,
                                           key=lambda s: s["created_at"])],
                       "songs_without_source": [
                           {"id": s["id"], "title": s["title"], "url": s["url"],
                            "created_at": s["created_at"],
                            "duration_seconds": s["duration_seconds"]}
                           for s in sorted(no_source, key=lambda s: s["created_at"])]},
                      f, indent=1)

    if args.html_out:
        # store key derives from the output file so each review page keeps its
        # own picks (and stale index-based picks from other pages can't leak in)
        stem = os.path.splitext(os.path.basename(args.html_out))[0]
        write_review_html(by_song, no_reviewable, no_source, args.html_out,
                          stem, stem + ".json",
                          gate_note=(f"<p>Badges: match tier (exact ≤{tiers[0]:g}s, "
                                     f"close ≤{tiers[1]:g}s, renamed?, tie) and "
                                     f"file-date evidence (consistent ≤14d, plausible "
                                     f"≤60d, distant — soft evidence; distant is "
                                     f"dimmed and hideable). 'confirmed ✓' = "
                                     f"user-verified source.</p>"),
                          private_titles=private_titles)

    verb = "re-matched" if args.from_json else "scanned"
    print(f"{verb} {total_files} files; matched={len(results['matched'])} "
          f"probable={len(results['probable'])} near-miss={len(results['near-miss'])} "
          f"ambiguous={len(results['ambiguous'])} "
          f"near-duration={len(results['near-duration'])} "
          f"title-only={len(results['title-only'])} unmatched={len(results['unmatched'])} "
          f"skipped_nonwav={len(results['skipped_nonwav'])} "
          f"header_errors={len(results['header_errors'])}")
    n_conf_songs = sum(1 for x in by_song.values() if x["status"] == "confirmed")
    n_res_songs = sum(1 for x in by_song.values() if x["status"] == "resolved")
    n_dec_songs = sum(1 for x in by_song.values() if x["status"] == "decision")
    n_lock_songs = sum(1 for x in by_song.values()
                       if x["status"] == "no-source-decided")
    print(f"plan: {len(by_song)} songs with a reviewable source "
          f"({n_conf_songs} confirmed, {n_res_songs} resolved, {n_dec_songs} "
          f"need decision, {n_lock_songs} closed no-source), "
          f"{len(no_reviewable)} no-reviewable, "
          f"{len(no_source)} without a candidate")
    n_alt_songs = sum(1 for x in by_song.values() if x["alternates"])
    n_alt_rows = sum(len(x["alternates"]) for x in by_song.values())
    print(f"alternates: {n_alt_rows} duration-compatible rows on {n_alt_songs} "
          "songs (the file's title points elsewhere — listed, not proposed)")
    n_conf_files = sum(1 for b in KEEP_BUCKETS for r in results[b] if r.get("confirmed"))
    if confirmed_pairs:
        print(f"confirmed matches applied: {n_conf_files}"
              + (f" (warnings: {len(conf_warnings)})" if conf_warnings else ""))
        for w in conf_warnings:
            print(f"  ! {w}")
    if copy_dir:
        print(f"copied {copied} scan-copied + {copy_missing} copy-missing "
              f"({copied_bytes/2**30:.2f} GiB) to {copy_dir}")
        for w in missing_warnings[:10]:
            print(f"  ! {w}")
        print(f"cull: {'would remove' if args.no_cull else 'removed'} {removed} "
              f"stale copies ({removed_bytes/2**30:.2f} GiB)"
              + (f" — logged to {os.path.join(copy_dir, CULL_LOG_NAME)}" if removed else ""))
    if manifest_rows:
        print(f"manifest: {manifest_rows} rows -> {args.manifest}")
    print(f"report: {args.report_out}\njson:   {args.json_out}")
    if args.plan_out:
        print(f"plan:   {args.plan_out}")
    if args.plan_json_out:
        print(f"plan-json: {args.plan_json_out}")
    if args.html_out:
        print(f"html:   {args.html_out}")


if __name__ == "__main__":
    main()