#!/usr/bin/env bash
# Lightweight pre-build checks for the active alioth ACK 6.18 integration.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "=== Python syntax ==="
python3 - "$ROOT"/scripts/*.py <<'PY'
import ast
import sys
from pathlib import Path

failed = False
for name in sys.argv[1:]:
    path = Path(name)
    try:
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except SyntaxError as exc:
        print(f"ERROR: {path}: {exc}")
        failed = True
if failed:
    raise SystemExit(1)
print(f"checked {len(sys.argv) - 1} scripts")
PY

echo "=== Shell syntax ==="
for f in "$ROOT/scripts/build-ci.sh" "$ROOT/scripts/install-qseecom.sh" \
         "$ROOT/scripts/check-repo.sh" "$ROOT/scripts/ld-alioth"; do
    bash -n "$f"
done
for f in "$ROOT"/ramdisk/runtime/*.sh "$ROOT"/bakasu-module/*.sh; do
    sh -n "$f"
done
echo "shell syntax OK"

echo "=== Module/runtime payload parity ==="
for f in post-fs-data.sh service.sh sepolicy.rule; do
    cmp -s "$ROOT/ramdisk/runtime/$f" "$ROOT/bakasu-module/$f" || {
        echo "ERROR: ramdisk/runtime/$f and bakasu-module/$f differ" >&2
        exit 1
    }
done
echo "payload copies identical"

echo "=== Duplicate config directives ==="
python3 - "$ROOT/alioth-ack618.fragment" <<'PY'
import re
import sys
from pathlib import Path

path = Path(sys.argv[1])
seen = {}
dups = []
for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
    line = raw.strip()
    if line.startswith("CONFIG_"):
        key = line.split("=", 1)[0]
    elif line.startswith("# CONFIG_") and line.endswith(" is not set"):
        key = line.split()[1]
    else:
        continue
    if key in seen:
        dups.append((key, seen[key], lineno))
    else:
        seen[key] = lineno
if dups:
    for key, first, second in dups:
        print(f"ERROR: duplicate {key} at lines {first} and {second}", file=sys.stderr)
    raise SystemExit(1)
print(f"checked {len(seen)} unique config directives")
PY

echo "=== init-wrap compile check ==="
if command -v aarch64-linux-gnu-gcc >/dev/null 2>&1; then
    tmp="$(mktemp)"
    trap 'rm -f "$tmp"' EXIT
    aarch64-linux-gnu-gcc -O2 -Wall -Wextra -Werror -static -s \
        -o "$tmp" "$ROOT/ramdisk/alioth-init-wrap.c"
    echo "init-wrap compiles cleanly"
else
    echo "skip: aarch64-linux-gnu-gcc not installed"
fi

echo "=== repository checks passed ==="
