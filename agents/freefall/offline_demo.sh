#!/bin/bash
# Freefall offline demos (no model, no key, no network). Usage: offline_demo.sh OUTDIR
set -u
OUT=${1:?outdir}; mkdir -p "$OUT/home"; OUT=$(cd "$OUT" && pwd); cd "$OUT"  # the Python CLI writes runs/ under the cwd
FF=/opt/data/deskbench/agents_bin/freefall/squashfs-root
. /opt/data/deskbench/env.sh
export HOME="$OUT/home" XDG_CONFIG_HOME="$OUT/home/.config"
unset OPENAI_API_KEY OPENROUTER_API_KEY
FFPY=("$FF/python/bin/python3" -I -c 'import sys; from freefall.cli import main; sys.argv[0]="freefall"; sys.exit(main())')
PORT=${FREEFALL_DEMO_PORT:-18765}
{
echo "== 1. Python CLI, README offline demo: freefall run --provider fake:demo --decider local --text hi"
timeout 30 "${FFPY[@]}" run --provider fake:demo --decider local --text hi; echo "exit=$?"
echo "== 2. Python CLI with --live (Linux): freefall run --live --provider fake:demo --decider local --text hi"
echo "   (the Python CLI has no --yes; its live input backend is macOS Quartz or Windows, so Linux cannot act)"
timeout 30 "${FFPY[@]}" run --live --provider fake:demo --decider local --text hi < /dev/null; echo "exit=$?"
echo "== 3. AppImage brain (fake:demo) + Linux client --fake --mode dry-run --text hi"
"$FF/AppRun" brain --port "$PORT" --provider fake:demo --decider local > "$OUT/brain.log" 2>&1 &
BP=$!
for _ in $(seq 100); do grep -q 'listening' "$OUT/brain.log" 2>/dev/null && break; sleep 0.1; done
head -5 "$OUT/brain.log"
timeout 30 "$FF/AppRun" client --brain "ws://127.0.0.1:$PORT/v1/session" --fake --mode dry-run --text hi; echo "exit=$?"
kill $BP 2>/dev/null; wait $BP 2>/dev/null
} > "$OUT/offline_demo.log" 2>&1
cat "$OUT/offline_demo.log"
