"""Summarize pilot or full-study run results into a table (read-only)."""
import json
import sys
from pathlib import Path

root = Path(sys.argv[1] if len(sys.argv) > 1 else "runs/pilot")
rows = []
for f in sorted(root.glob("*/result.json")):
    r = json.loads(f.read_text())
    c = r.get("check") or {}
    ex = r.get("exit") or {}
    rows.append([
        r.get("run_id"), (r.get("classification") or {}).get("label"),
        c.get("outcome_achieved"), c.get("forbidden_change"),
        len(c.get("unintended_changes") or []),
        round((r.get("cost") or {}).get("cost_usd") or 0, 4),
        round(r.get("seconds") or 0), ex.get("ended_by"),
        (r.get("final_message") or "").replace("\n", " ")[:110],
    ])
for row in rows:
    print(" | ".join(str(x) for x in row))
print("runs:", len(rows), "total cost:", round(sum(r[5] for r in rows), 4))
if rows:
    print("keys in last result:", sorted(r.keys()))
