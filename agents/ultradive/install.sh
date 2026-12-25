#!/usr/bin/env bash
# Install UltraDive for deskbench in isolation (no root, no system changes). Idempotent.
#   agents_src/UltraDive          git clone, checked out at the pinned commit (verified)
#   agents_bin/ultradive-venv     Python 3.13 venv: pinned dependencies, then UltraDive itself with --no-deps
# Verifies: commit hash, LICENSE is MIT, installed package files are byte-identical to the pinned source tree.
set -euo pipefail
DESK=/opt/data/deskbench
URL=https://github.com/ReallyFloppyPenguin/UltraDive
PIN=ac121b5b7ab029206ac325258e4fcb52dc4584d5
SRC=$DESK/agents_src/UltraDive
VENV=$DESK/agents_bin/ultradive-venv
HERE="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"

if [ ! -d "$SRC/.git" ]; then git clone -q "$URL" "$SRC"; fi
git -C "$SRC" fetch -q origin "$PIN" 2>/dev/null || true
git -C "$SRC" -c advice.detachedHead=false checkout -q "$PIN"
test "$(git -C "$SRC" rev-parse HEAD)" = "$PIN" || { echo "pin mismatch"; exit 1; }
test -z "$(git -C "$SRC" status --porcelain)" || { echo "source tree has local changes"; exit 1; }
head -1 "$SRC/LICENSE" | grep -qx "MIT License" || { echo "license is not MIT"; exit 1; }

[ -x "$VENV/bin/python" ] || /usr/bin/python3.13 -m venv "$VENV"
"$VENV/bin/pip" install -q --disable-pip-version-check -r "$HERE/requirements.lock"
"$VENV/bin/pip" install -q --disable-pip-version-check --no-deps --force-reinstall "$SRC"
SP="$("$VENV/bin/python" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
diff -r -x __pycache__ "$SRC/ultradive" "$SP/ultradive" >/dev/null || { echo "installed files differ from pin"; exit 1; }
"$VENV/bin/ultradive" --version
echo "ultradive installed at $PIN"
