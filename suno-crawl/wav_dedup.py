#!/usr/bin/env python3
"""Local duplicate detection for a folder of WAV files.

Groups files that are the same recording by waveform content — no Suno
reference audio needed. Catches the duplicate-download case (the same
track downloaded before and after a publish rename, re-exports of one
download, accidental double-saves) and trimmed variants of one
recording (crop edits), which the duration/title matcher cannot tell
apart.

Method: ffmpeg decodes each file to mono float PCM at 11025 Hz; pairs
within a duration band are compared by normalized cross-correlation —
offset-0 for identical durations, a capped start-offset search for
trim variants. Union-find builds the groups.

Needs numpy (and ffmpeg on PATH). Run it with any Python that has
numpy:

  python3 wav_dedup.py --dir /path/to/copy-folder --out wav-dedup-groups.json

Point --dir at the folder to compare. The tool reads only that folder.
"""

import argparse
import json
import os
import subprocess
import sys
import time

try:
    import numpy as np
except ImportError:
    sys.exit("wav_dedup needs numpy — run it with a Python that has numpy")

SR = 11025            # analysis sample rate (Hz)
IDENT_DUR_TOL = 0.3   # s: "same duration" band for the identical check
IDENT_NCC = 0.98      # normalized cross-correlation floor: same recording
TRIM_MAX_GAP = 60.0   # s: max duration gap still considered a trim variant
TRIM_NCC = 0.92       # peak NCC floor over the overlap
TRIM_COVER = 0.70     # min fraction of the shorter file covered by overlap
TRIM_SCORE_WIN = 90.0  # s: score at most this much of the overlap (cost cap)
TRIM_STEP = 0.25      # s: start-offset search step
TRIM_MAX_POS = 500    # cap on search positions (step grows if the range is wide)


def decode_mono(path):
    """Decode to mono float32 PCM at SR via ffmpeg (reads the file only)."""
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", path,
         "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
        capture_output=True)
    if proc.returncode != 0 or not proc.stdout:
        return None
    return np.frombuffer(proc.stdout, dtype=np.float32)


def wav_seconds(path):
    """Duration via ffprobe (falls back to None)."""
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", path],
        capture_output=True, text=True)
    try:
        return float(proc.stdout.strip())
    except (ValueError, AttributeError):
        return None


def ncc(a, b):
    """Normalized cross-correlation of two equal-length float vectors."""
    if a.size == 0 or b.size == 0:
        return -1.0
    an = np.linalg.norm(a)
    bn = np.linalg.norm(b)
    if an == 0 or bn == 0:
        return -1.0
    return float(np.dot(a, b) / (an * bn))


def identical_score(longer, shorter):
    """Best NCC of `shorter` against `longer` around offset 0 (±0.15 s).
    Offset 0 is always tested — a plain grid can skip it and cap identical
    files below the threshold."""
    n = min(len(longer), len(shorter))
    best = -1.0
    step = int(0.01 * SR)
    span = int(0.15 * SR)
    shifts = [0]
    shifts += [s for s in range(step, span + 1, step)]
    shifts += [-s for s in range(step, span + 1, step)]
    for shift in shifts:
        lo_s = max(0, -shift)
        lo_l = max(0, shift)
        seg_s = shorter[lo_s:lo_s + (n - abs(shift))]
        seg_l = longer[lo_l:lo_l + (n - abs(shift))]
        if seg_s.size == 0:
            continue
        best = max(best, ncc(seg_s, seg_l))
    return best


def trim_score(longer, shorter):
    """Best (score, coverage) aligning `shorter` inside `longer` by sliding
    its start; the range is capped for cost. Covers end trims (start
    aligned) and start trims (shorter begins later in the longer file)."""
    ll, ls = len(longer), len(shorter)
    if ls == 0 or ll == 0:
        return -1.0, 0.0
    lo = max(0, (ll - ls) - int(30 * SR))
    hi = min(ll - ls + int(30 * SR), ll - 1)
    if hi < lo:
        return -1.0, 0.0
    span = hi - lo
    step = int(TRIM_STEP * SR)
    if span // step > TRIM_MAX_POS:
        step = span // TRIM_MAX_POS + 1
    win = int(TRIM_SCORE_WIN * SR)
    best, best_cov = -1.0, 0.0
    for s in range(lo, hi + 1, step):
        overlap = min(ls, ll - s)
        if overlap < int(TRIM_COVER * ls):
            continue
        score_len = min(overlap, win)
        seg_s = shorter[:score_len]
        seg_l = longer[s:s + score_len]
        sc = ncc(seg_s, seg_l)
        cov = overlap / ls
        if sc > best:
            best, best_cov = sc, cov
    return best, best_cov


class UnionFind:
    def __init__(self):
        self.parent = {}

    def find(self, x):
        self.parent.setdefault(x, x)
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != root:
            self.parent[x], x = root, self.parent[x]
        return root

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dir", required=True, help="folder of WAV files "
                    "(top level scanned; the copy folder keeps the archive "
                    "drive parked)")
    ap.add_argument("--out", default="wav-dedup-groups.json",
                    help="output JSON (default: wav-dedup-groups.json)")
    ap.add_argument("--ident-ncc", type=float, default=IDENT_NCC,
                    help=f"identical-recording NCC floor (default {IDENT_NCC})")
    ap.add_argument("--trim-ncc", type=float, default=TRIM_NCC,
                    help=f"trim-variant NCC floor (default {TRIM_NCC})")
    ap.add_argument("--no-trims", action="store_true",
                    help="skip the trim-variant search (identical detection "
                         "only; much faster)")
    args = ap.parse_args()

    names = sorted(e.name for e in os.scandir(args.dir)
                   if e.is_file() and e.name.lower().endswith(".wav"))
    print(f"scanning {len(names)} WAV files in {args.dir}")
    t0 = time.time()

    durs, fps = {}, {}
    for name in names:
        path = os.path.join(args.dir, name)
        d = wav_seconds(path)
        if d is None:
            print(f"  ! {name}: ffprobe duration failed — skipped")
            continue
        durs[name] = d
        fps[name] = decode_mono(path)
        if fps[name] is None:
            print(f"  ! {name}: ffmpeg decode failed — skipped")
            del durs[name]
    print(f"decoded {len(durs)} files in {time.time() - t0:.0f}s")

    # duration-band prefilter: only compare files within TRIM_MAX_GAP of
    # each other (identical detection needs the tighter IDENT_DUR_TOL band)
    order = sorted(durs, key=lambda n: durs[n])
    bands = []
    band_start = 0
    for i in range(1, len(order) + 1):
        if i == len(order) or durs[order[i]] - durs[order[band_start]] > TRIM_MAX_GAP:
            bands.append(order[band_start:i])
            band_start = i

    uf = UnionFind()
    pairs_compared = 0
    identical_groups = trim_groups = 0
    edges = []
    t0 = time.time()
    for band in bands:
        for x in range(len(band)):
            for y in range(x + 1, len(band)):
                a, b = band[x], band[y]
                da, db = durs[a], durs[b]
                lo, hi = (a, b) if da <= db else (b, a)
                longer, shorter = fps[hi], fps[lo]
                gap = abs(da - db)
                pairs_compared += 1
                if gap <= IDENT_DUR_TOL:
                    sc = identical_score(longer, shorter)
                    if sc >= args.ident_ncc:
                        uf.union(a, b)
                        edges.append({"files": [a, b], "kind": "identical",
                                      "score": round(sc, 4)})
                        identical_groups += 1
                elif not args.no_trims:
                    sc, cov = trim_score(longer, shorter)
                    if sc >= args.trim_ncc and cov >= TRIM_COVER:
                        uf.union(a, b)
                        edges.append({"files": [a, b], "kind": "trim-variant",
                                      "score": round(sc, 4),
                                      "coverage": round(cov, 3)})
                        trim_groups += 1
        print(f"  band of {len(band)} files done "
              f"({pairs_compared} pairs, {time.time() - t0:.0f}s)")

    groups = {}
    for name in durs:
        groups.setdefault(uf.find(name), []).append(name)
    multi = sorted((sorted(v) for v in groups.values() if len(v) > 1),
                   key=lambda g: g[0].casefold())
    file_group = {}
    for gi, g in enumerate(multi):
        for name in g:
            file_group[name] = gi

    out = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "dir": os.path.abspath(args.dir),
        "params": {"sr": SR, "ident_ncc": args.ident_ncc,
                   "trim_ncc": args.trim_ncc, "trim_gap": TRIM_MAX_GAP,
                   "trims": not args.no_trims},
        "stats": {"files_scanned": len(names), "files_compared": len(durs),
                  "pairs_compared": pairs_compared,
                  "identical_pairs": identical_groups,
                  "trim_pairs": trim_groups, "groups": len(multi)},
        "groups": [{"members": g, "group": gi} for gi, g in enumerate(multi)],
        "edges": edges,
        "file_group": file_group,
    }
    with open(args.out, "w") as f:
        json.dump(out, f, indent=1)

    print(f"\n{len(multi)} duplicate group(s) among {len(durs)} files "
          f"({pairs_compared} pairs compared, {time.time() - t0:.0f}s):")
    for gi, g in enumerate(multi):
        kinds = {e["kind"] for e in edges
                 if all(m in e["files"] for m in g)}
        print(f"  group {gi} ({'/'.join(sorted(kinds)) or '?'}, "
              f"{durs[g[0]]:.1f}s):")
        for name in g:
            print(f"    {name}")
    print(f"written: {args.out}")


if __name__ == "__main__":
    main()