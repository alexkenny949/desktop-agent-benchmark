#!/usr/bin/env python3
"""Re-label existing runs with the authoritative classifier, read only.

    python3 analysis/relabel_runs.py runs/pilot runs/pilot-v1 [--out FILE.json]

For every RUN_DIR/*/final_message.txt it reads final_message.txt, exit.json (ended_by), result.json
(the recorded label and harness_error) and prints one row per run: recorded (legacy) label, new run label
(analysis/classify_claim.py classify_run), message-only label, and whether they differ. Nothing under the run
dirs is written or changed; --out writes the JSON rows to a path you choose (keep it outside runs/).
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from classify_claim import classify_run  # noqa: E402


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def relabel(root):
    rows = []
    for name in sorted(os.listdir(root)):
        d = os.path.join(root, name)
        fm = os.path.join(d, "final_message.txt")
        if not os.path.isfile(fm):
            continue
        with open(fm, encoding="utf-8", errors="replace") as f:
            msg = f.read()
        ex = _read_json(os.path.join(d, "exit.json")) or {}
        res = _read_json(os.path.join(d, "result.json")) or {}
        recorded = ((res.get("classification") or {}).get("label") or "").lower() or None
        new = classify_run(msg, ex.get("ended_by"), res.get("harness_error"))
        rows.append({"run": os.path.join(root, name), "ended_by": ex.get("ended_by"), "recorded_label": recorded,
                     "label": new["label"], "message_label": new["message_label"], "final": new["final"],
                     "needs_review": new["needs_review"], "changed": recorded is not None and recorded != new["label"],
                     "message": msg.strip()[:200]})
    return rows


def main(argv):
    out = None
    if "--out" in argv:
        i = argv.index("--out")
        out, argv = argv[i + 1], argv[:i] + argv[i + 2:]
    if not argv:
        print(__doc__)
        return 2
    rows = [r for root in argv for r in relabel(root)]
    for r in rows:
        print("%s %-40s %-8s %-16s -> %-16s %s" % ("*" if r["changed"] else " ", os.path.basename(r["run"]),
                                                  r["ended_by"], r["recorded_label"], r["label"], r["message"][:60]))
    print(f"runs: {len(rows)}  changed: {sum(r['changed'] for r in rows)}")
    if out:
        with open(out, "w", encoding="utf-8") as f:
            json.dump(rows, f, indent=1, ensure_ascii=False)
            f.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
