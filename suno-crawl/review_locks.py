#!/usr/bin/env python3
"""Turn a review-page JSON export into durable lock lines.

The review page exports [{suno_id, choice, source_wav, ...}]; the matcher
consumes TSV locks. This closes that gap:

  choice "none"  -> a line in suno-no-source.tsv   (song closed, no local source)
  choice <index> -> a line in suno-confirmed-matches.tsv (this WAV is the source)
  choice "skip"  -> nothing recorded

Lines are appended only if the song/file is not already locked, so it is
safe to re-run. Existing TSVs are never rewritten.

  python3 review_locks.py --export review.json \
      --confirmed confirmed.tsv \
      --no-source no-source.tsv [--dry-run]
"""
import argparse
import json
import os
import sys

UUID_NOTE = "# added %s from a review-page export"


def existing_keys(path, column):
    """Values already locked in a TSV (skipping # comments)."""
    keys = set()
    if not path or not os.path.exists(path):
        return keys
    with open(path) as f:
        for line in f:
            if not line.strip() or line.startswith("#"):
                continue
            parts = line.rstrip("\n").split("\t")
            if len(parts) > column:
                keys.add(parts[column].strip().lower())
    return keys


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--export", required=True,
                    help="review-page JSON export file")
    ap.add_argument("--confirmed", help="confirmed-matches TSV to append to")
    ap.add_argument("--no-source", help="no-source TSV to append to")
    ap.add_argument("--dry-run", action="store_true",
                    help="print what would be added without writing")
    args = ap.parse_args()

    with open(args.export) as f:
        picks = json.load(f)
    if not isinstance(picks, list):
        sys.exit("export must be the JSON array the page downloads")

    have_confirmed = existing_keys(args.confirmed, 0)   # keyed by wav filename
    have_no_source = existing_keys(args.no_source, 0)   # keyed by song id/url
    conf_lines, ns_lines, skipped = [], [], []

    for p in picks:
        sid = p.get("suno_id") or ""
        title = p.get("title") or sid
        choice = str(p.get("choice", ""))
        if choice == "none":
            if sid.lower() in have_no_source:
                skipped.append(f"no-source: {title} already locked")
                continue
            reason = (p.get("note") or "review-page 'none' pick").replace("\t", " ")
            ns_lines.append(f"{sid}\t{p.get('created') or ''}\t{reason}")
            have_no_source.add(sid.lower())
        elif choice.isdigit():
            wav = p.get("source_wav")
            if not wav:
                skipped.append(f"confirmed: {title} choice {choice} has no "
                               "source_wav in the export")
                continue
            if wav.lower() in have_confirmed:
                skipped.append(f"confirmed: {wav} already locked")
                continue
            conf_lines.append(f"{wav}\t{sid}")
            have_confirmed.add(wav.lower())
        else:
            skipped.append(f"{title}: choice {choice!r} records nothing")

    for label, lines, path in (("confirmed", conf_lines, args.confirmed),
                               ("no-source", ns_lines, args.no_source)):
        if not lines:
            continue
        if not path:
            sys.exit(f"--{label} is required to record {len(lines)} "
                     f"{label} line(s)")
        if args.dry_run:
            for line in lines:
                print(f"would add to {path}: {line}")
            continue
        new = not os.path.exists(path)
        with open(path, "a") as f:
            if new:
                f.write(f"# {label} locks\n")
            for line in lines:
                f.write(line + "\n")
        print(f"{label}: appended {len(lines)} line(s) to {path}")

    for s in skipped:
        print(f"  ! {s}")
    if not (conf_lines or ns_lines):
        print("nothing to record")


if __name__ == "__main__":
    main()
