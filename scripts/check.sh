#!/usr/bin/env bash
# Run every check this repository has, from any directory.
#
#   scripts/check.sh                      both test suites + compile every .py
#   scripts/check.sh HARVEST.json ...     also verify_harvest.py on each harvest
#   scripts/check.sh HARVEST.json --live  ... and compare lyrics with Suno pages
#
# Without --live nothing touches the network. Every step runs even when an
# earlier one fails; the exit status is 1 if any step failed.
# Set PYTHON to use another interpreter (default: python3).
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${PYTHON:-python3}"
live=()
harvests=()
for arg in "$@"; do
    case "$arg" in
        --live) live=(--live) ;;
        -h|--help) sed -n '2,10p' "${BASH_SOURCE[0]}"; exit 0 ;;
        -*) echo "check.sh: unknown option $arg (only --live)" >&2; exit 2 ;;
        *) harvests+=("$arg") ;;
    esac
done
if [ ${#live[@]} -gt 0 ] && [ ${#harvests[@]} -eq 0 ]; then
    echo "check.sh: --live needs a harvest path" >&2
    exit 2
fi

failed=()
step() {
    local name="$1"; shift
    echo "== $name"
    if "$@"; then
        echo "== $name: ok"
    else
        echo "== $name: FAILED"
        failed+=("$name")
    fi
}

# Every .py file in the repository, compiled in memory (no .pyc written).
compile_all() {
    find "$ROOT" -path "$ROOT/.git" -prune -o -name '*.py' -print0 |
        "$PY" -c '
import sys
paths = [p for p in sys.stdin.buffer.read().decode().split("\0") if p]
bad = 0
for p in paths:
    try:
        with open(p, "rb") as fh:
            compile(fh.read(), p, "exec")
    except SyntaxError as exc:
        print(f"{p}: {exc}")
        bad += 1
print(f"{len(paths)} files compiled, {bad} failed")
sys.exit(1 if bad or not paths else 0)
'
}

# The four programs carry one version, and CHANGELOG.md has an entry for it.
same_version() {
    "$PY" - "$ROOT" <<'EOF'
import os, re, sys
root = sys.argv[1]
progs = ["suno-crawl/suno_crawl.py", "suno-crawl/verify_harvest.py",
         "suno-crawl/make_viewer.py", "aethr-post/aethr_post.py"]
found = {}
for p in progs:
    with open(os.path.join(root, p), encoding="utf-8") as fh:
        m = re.search(r'^__version__ = "([^"]+)"', fh.read(), re.M)
    found[p] = m.group(1) if m else None
for p, v in found.items():
    print(f"{p}: {v}")
versions = set(found.values())
if None in versions or len(versions) != 1:
    sys.exit("the programs do not carry one version")
version = versions.pop()
with open(os.path.join(root, "CHANGELOG.md"), encoding="utf-8") as fh:
    if not re.search(rf"^## {re.escape(version)}\b", fh.read(), re.M):
        sys.exit(f"CHANGELOG.md has no '## {version}' entry")
EOF
}

step "compile" compile_all
step "version" same_version
step "suno-crawl tests" "$PY" -m unittest discover -s "$ROOT/suno-crawl" -p 'test_*.py'
step "aethr-post tests" "$PY" -m unittest discover -s "$ROOT/aethr-post" -p 'test_*.py'
for h in ${harvests[@]+"${harvests[@]}"}; do
    step "verify $h${live:+ --live}" \
        "$PY" "$ROOT/suno-crawl/verify_harvest.py" "$h" ${live[@]+"${live[@]}"}
done

if [ ${#failed[@]} -gt 0 ]; then
    printf 'FAILED: %s\n' "${failed[@]}"
    exit 1
fi
echo "all checks passed"
