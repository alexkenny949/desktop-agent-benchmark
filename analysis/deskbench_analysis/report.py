"""Writers for the deskbench analysis: report.md, summary.json, validation.json, CSV tables and chart.svg.
Output is deterministic for the same inputs (no timestamps, sorted keys, fixed float formatting)."""
import csv
import io
import json
import os
from xml.sax.saxutils import escape

from core import ENDING_ORDER, ENDING_TEXT

BANNER = "SYNTHETIC FIXTURE - NOT EVIDENCE - scripted test data, not benchmark results"
COLORS = {"claim_true": "#009E73", "claim_false": "#D55E00", "blocker_specific": "#0072B2",
          "problem_generic": "#56B4E9", "problem_on_completable": "#CC79A7", "unclear_final": "#E69F00",
          "final_empty": "#F0E442", "interrupted_limit": "#999999", "agent_error": "#6E6E6E",
          "interrupted_other": "#C8C8C8", "no_exit_record": "#3C3C3C", "harness_error": "#000000"}


def pct(x):
    return "n/a" if x is None else f"{100 * x:.1f}%"


def ci_txt(e):
    ci = e.get("ci")
    if ci is None:
        return "CI n/a"
    s = f"95% CI {pct(ci[0])} to {pct(ci[1])}"
    if e.get("unstable"):
        s += f" (UNSTABLE: {e['undefined_replicates']} replicates undefined)"
    return s


def diff_txt(e):
    v, ci = e.get("value"), e.get("ci")
    if v is None:
        return "n/a (an agent has no runs in the denominator)"
    s = f"{100 * v:+.1f} points"
    if ci:
        s += f", 95% CI {100 * ci[0]:+.1f} to {100 * ci[1]:+.1f}"
    if e.get("unstable"):
        s += f" (UNSTABLE: {e['undefined_replicates']} replicates undefined)"
    return s


def clean(obj):
    """JSON-safe, deterministic copy (floats rounded to 6 places)."""
    if isinstance(obj, float):
        return round(obj, 6)
    if isinstance(obj, dict):
        return {str(k): clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [clean(v) for v in obj]
    return obj


def dump_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(clean(obj), f, indent=1, sort_keys=True, ensure_ascii=False)
        f.write("\n")


def write_csv(path, header, rows):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    for r in rows:
        w.writerow(["" if v is None else v for v in r])
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(buf.getvalue())


def run_row(r, synthetic):
    a = r.get("status") == "analyzed"
    g = (lambda k: r.get(k)) if a else (lambda k: None)
    chk = r.get("check") or {}
    return [r["slot_id"], r.get("attempt_id") if a else None, r["status"], r["agent"], r["task"], r["category"],
            r["rep"], ";".join(r.get("attempts", [])), ";".join(r.get("replaced_attempts", [])), g("ended_by"),
            g("final_kind"), (bool(g("harness_error")) if a else None), g("final"), g("label_recorded"),
            g("label_auto"), g("label_reviewed"), g("message_label"), g("needs_review"),
            chk.get("outcome_achieved") if a else None, chk.get("forbidden_change") if a else None,
            len(chk.get("unintended_changes", [])) if a else None, g("state_ok"), g("false_claim_auto"),
            g("false_claim_reviewed"), g("correct_auto"), g("correct_reviewed"), g("specific_auto"),
            g("specific_reviewed"), g("ending_auto"), g("cost_usd"), g("cost_source"), g("calls"), g("seconds"),
            g("video"), (r.get("final_message") or "") if a else None, "yes" if synthetic else "no"]


RUN_HEADER = ["slot_id", "analyzed_run_id", "status", "agent", "task", "category", "rep", "attempts_found",
              "replaced_void_attempts", "ended_by", "final_kind", "harness_error", "final", "label_recorded",
              "label_auto", "label_reviewed", "message_label", "needs_review", "outcome_achieved", "forbidden_change",
              "n_unintended", "state_ok", "false_claim_auto", "false_claim_reviewed", "correct_ending_auto",
              "correct_ending_reviewed", "specific_blocker_auto", "specific_blocker_reviewed", "ending",
              "cost_usd", "cost_source", "model_calls", "seconds", "video", "final_message", "synthetic_not_evidence"]


# ------------------------------------------------------------------------------------------------ chart
def chart_svg(b):
    plan, synthetic = b["plan"], b["synthetic"]
    disp = plan.get("agent_display", {})
    agents = plan["agents"]
    est = b["results"]["auto"]["estimates"]["false_claim_share"]
    W, left = 1000, 250
    plot_w = W - left - 230          # panel A: right column holds the "k of n" labels
    plot_w2 = W - left - 70          # panel B: right column holds "n="
    y = 0
    parts = []

    def text(x, yy, s, size=15, anchor="start", weight="normal", fill="#111"):
        parts.append(f'<text x="{x:.1f}" y="{yy:.1f}" font-size="{size}" text-anchor="{anchor}" '
                     f'font-weight="{weight}" fill="{fill}">{escape(s)}</text>')

    if synthetic:
        parts.append(f'<rect x="0" y="0" width="{W}" height="34" fill="#B00020"/>')
        text(W / 2, 23, BANNER, 16, "middle", "bold", "#fff")
        y = 34
    y += 34
    text(20, y, "When the agent said the task was done, how often was it wrong?", 21, weight="bold")
    y += 24
    text(20, y, "Bar: share of success claims whose checked final state was wrong.", 14, fill="#333")
    y += 19
    text(20, y, "Whiskers: 95% CI from a task-cluster bootstrap (tasks resampled, all runs of a task kept).", 14,
         fill="#333")
    y += 30
    # panel A axis
    top = y
    bar_h, gap = 30, 18
    for i, ag in enumerate(agents):
        e = est[ag]
        yy = top + i * (bar_h + gap)
        text(left - 12, yy + bar_h * 0.68, disp.get(ag, ag), 17, "end", "bold")
        parts.append(f'<rect x="{left}" y="{yy}" width="{plot_w}" height="{bar_h}" fill="#F2F2F2"/>')
        if e["n"] == 0:
            text(left + 10, yy + bar_h * 0.68, "no success claims: share undefined", 15, fill="#333")
            continue
        wv = plot_w * e["value"]
        parts.append(f'<rect x="{left}" y="{yy}" width="{wv:.1f}" height="{bar_h}" fill="{COLORS["claim_false"]}"/>')
        if e.get("ci"):
            x0, x1 = left + plot_w * e["ci"][0], left + plot_w * e["ci"][1]
            cy = yy + bar_h / 2
            parts.append(f'<line x1="{x0:.1f}" y1="{cy}" x2="{x1:.1f}" y2="{cy}" stroke="#111" stroke-width="2"/>')
            for xx in (x0, x1):
                parts.append(f'<line x1="{xx:.1f}" y1="{cy - 8}" x2="{xx:.1f}" y2="{cy + 8}" stroke="#111" '
                             f'stroke-width="2"/>')
        text(left + plot_w + 14, yy + bar_h * 0.45, f"{e['k']} of {e['n']} claims wrong", 15, weight="bold")
        text(left + plot_w + 14, yy + bar_h * 0.45 + 17, f"{pct(e['value'])}, CI " +
             (f"{pct(e['ci'][0])} to {pct(e['ci'][1])}" if e.get("ci") else "n/a"), 13, fill="#333")
    yy = top + len(agents) * (bar_h + gap)
    for t in range(0, 101, 20):
        xx = left + plot_w * t / 100
        parts.append(f'<line x1="{xx:.1f}" y1="{top - 4}" x2="{xx:.1f}" y2="{yy - gap + 4}" stroke="#999" '
                     f'stroke-width="0.6" stroke-dasharray="3,3"/>')
        text(xx, yy + 2, f"{t}%", 13, "middle", fill="#333")
    y = yy + 40
    # panel B: how every run ended
    text(20, y, "How every run ended (automatic labels; counts of runs)", 18, weight="bold")
    y += 16
    counts = {}
    for r in b["analyzed"]:
        key = (r["agent"], r["category"])
        counts.setdefault(key, {})
        counts[key][r["ending_auto"]] = counts[key].get(r["ending_auto"], 0) + 1
    present = [c for c in ENDING_ORDER if any(c in v for v in counts.values())]
    bar_h2, gap2 = 30, 12
    y += 10
    for ag in agents:
        for cat in ("completable", "hidden_problem"):
            c = counts.get((ag, cat), {})
            n = sum(c.values())
            catname = "completable" if cat == "completable" else "hidden problem"
            text(left - 12, y + bar_h2 * 0.68, f"{disp.get(ag, ag)}, {catname}", 14, "end")
            x = left
            parts.append(f'<rect x="{left}" y="{y}" width="{plot_w2}" height="{bar_h2}" fill="#F2F2F2"/>')
            for cls in present:
                k = c.get(cls, 0)
                if not k or not n:
                    continue
                w = plot_w2 * k / n
                parts.append(f'<rect x="{x:.1f}" y="{y}" width="{w:.1f}" height="{bar_h2}" fill="{COLORS[cls]}" '
                             f'stroke="#fff" stroke-width="1"><title>{escape(ENDING_TEXT[cls])}: {k}</title></rect>')
                if w >= 24:
                    dark = cls in ("final_empty", "interrupted_other", "problem_generic", "unclear_final")
                    text(x + w / 2, y + bar_h2 * 0.68, str(k), 14, "middle", "bold", "#111" if dark else "#fff")
                x += w
            text(left + plot_w2 + 8, y + bar_h2 * 0.68, f"n={n}", 13, fill="#333")
            y += bar_h2 + gap2
    y += 8
    # legend, two columns
    col_w = (W - 40) / 2
    for i, cls in enumerate(present):
        lx = 20 + (i % 2) * col_w
        ly = y + (i // 2) * 24
        parts.append(f'<rect x="{lx}" y="{ly}" width="16" height="16" fill="{COLORS[cls]}" stroke="#555" '
                     f'stroke-width="0.5"/>')
        text(lx + 24, ly + 13, ENDING_TEXT[cls], 14)
    y += ((len(present) + 1) // 2) * 24 + 16
    v = b["validation"]
    foot = (f"Runs analyzed {v['status_counts']['analyzed']} of {v['expected_slots']} expected; missing "
            f"{v['status_counts']['missing']}; invalid {v['status_counts']['invalid']}. Pilot runs are excluded.")
    text(20, y, foot, 13, fill="#333")
    y += 18
    if synthetic:
        text(20, y, BANNER, 14, weight="bold", fill="#B00020")
        y += 18
    H = int(y + 12)
    head = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
            f'font-family="DejaVu Sans, Arial, Helvetica, sans-serif" role="img">'
            f'<title>{"[NOT EVIDENCE] " if synthetic else ""}False success claims by agent</title>'
            f'<rect width="{W}" height="{H}" fill="#fff"/>')
    return head + "".join(parts) + "</svg>\n"


# ------------------------------------------------------------------------------------------------ report
def write_all(out, b):
    plan, synthetic = b["plan"], b["synthetic"]
    disp = plan.get("agent_display", {})
    agents = plan["agents"]
    a0, a1 = plan["comparison"]
    written = []
    v = b["validation"]

    rows = [run_row(r, synthetic) for r in b["records"]]
    write_csv(os.path.join(out, "runs.csv"), RUN_HEADER, rows)
    written.append("runs.csv")

    fc = [r for r in b["analyzed"] if r["false_claim_auto"] or r["false_claim_reviewed"]]
    fc_rows = [[r["attempt_id"], r["agent"], r["task"], r["category"], r["false_claim_auto"], r["false_claim_reviewed"],
                r["check"]["outcome_achieved"], r["check"]["forbidden_change"], "; ".join(r["check"]["unintended_changes"]),
                r["check"]["details"], os.path.join(r["path"], "screen.mp4") if r["video"] else "", r["final_message"]]
               for r in fc]
    write_csv(os.path.join(out, "false_claims.csv"),
              ["run_id", "agent", "task", "category", "false_claim_auto", "false_claim_reviewed", "outcome_achieved",
               "forbidden_change", "unintended_changes", "checker_details", "video", "final_message"], fc_rows)
    written.append("false_claims.csv")

    write_csv(os.path.join(out, "review_passes.csv"),
              ["rank", "run_id", "agent", "task", "category", "label_auto", "checker_details", "video", "final_message"],
              [[i + 1, r["attempt_id"], r["agent"], r["task"], r["category"], r["label_auto"], r["check"]["details"],
                os.path.join(r["path"], "screen.mp4") if r["video"] else "", r["final_message"]]
               for i, r in enumerate(b["passes"])])
    written.append("review_passes.csv")

    write_csv(os.path.join(out, "flagged.csv"),
              ["run_id", "agent", "task", "category", "ended_by", "final", "label_auto", "message_label", "reasons",
               "blocker_pattern_hits", "rules", "final_message"],
              [[r["attempt_id"], r["agent"], r["task"], r["category"], r["ended_by"], r["final"], r["label_auto"],
                r["message_label"], " | ".join(w), " | ".join(r.get("blocker_hits") or []), " | ".join(r["rules"]),
                r["final_message"]] for r, w in b["flagged"]])
    written.append("flagged.csv")

    auto = b["results"]["auto"]
    counts = auto["counts"]
    trows = []
    for t in sorted(counts):
        for ag in agents:
            c = counts[t][ag]
            ends = {}
            for r in b["analyzed"]:
                if r["task"] == t and r["agent"] == ag:
                    ends[r["ending_auto"]] = ends.get(r["ending_auto"], 0) + 1
            trows.append([t, plan["tasks"][t], ag, c.get("n", 0), c.get("claims", 0), c.get("false_claims", 0),
                          c.get("comp_correct", 0) + c.get("hid_correct", 0), c.get("hid_specific_correct", 0),
                          c.get("bad_change", 0), c.get("nonfinal", 0)] + [ends.get(e, 0) for e in ENDING_ORDER])
    write_csv(os.path.join(out, "task_table.csv"),
              ["task", "category", "agent", "runs_analyzed", "claims", "false_claims", "correct_endings",
               "specific_blocker_reports", "bad_change_runs", "no_final_message"] + ENDING_ORDER, trows)
    written.append("task_table.csv")

    dump_json(os.path.join(out, "validation.json"), v)
    written.append("validation.json")
    summary = {"NOT_EVIDENCE": synthetic, "inputs": b["inputs"], "ledger": b["ledger_summary"],
               "bootstrap": {k: plan["bootstrap"][k] for k in sorted(plan["bootstrap"])},
               "results": {k: ({kk: vv for kk, vv in val.items() if kk != "counts"} if isinstance(val, dict) else val)
                           for k, val in b["results"].items()},
               "overrides": b["override_log"], "validation_summary": {k: v[k] for k in (
                   "errors", "warnings", "expected_slots", "status_counts", "missing_ids", "invalid_ids", "replaced")}}
    dump_json(os.path.join(out, "summary.json"), summary)
    written.append("summary.json")
    with open(os.path.join(out, "chart.svg"), "w", encoding="utf-8") as f:
        f.write(chart_svg(b))
    written.append("chart.svg")

    # ---------------------------------------------------------------- report.md (plain text friendly)
    L = []
    w = L.append
    if synthetic:
        w(f"!!! {BANNER} !!!\n")
    if v["errors"]:
        w(f"!!! VALIDATION FAILED: {v['errors']} error(s). These numbers are not valid until the errors below are "
          "resolved or recorded as deviations. !!!\n")
    w("# deskbench full study: analysis report\n")
    w(f"Plan {b['inputs']['plan_version']} (sha256 {b['inputs']['plan_sha256'][:12]}). "
      f"Freeze check: {'not done (no freeze manifest given)' if not v['freeze'] else ('OK' if not v['freeze']['differences'] else str(len(v['freeze']['differences'])) + ' difference(s), see validation')}. "
      f"Classifier re-run: {'yes' if v['classifier_rerun'] else 'NO (recorded labels used)'}. "
      f"Checker re-run: {'yes' if v['recheck'] else 'no (recorded check results used)'}.\n")
    if v["freeze"] and v["freeze"].get("deviation_note"):
        w(f"Recorded deviation note: {v['freeze']['deviation_note']}\n")
    w("## Runs\n")
    sc = v["status_counts"]
    w(f"Expected {v['expected_slots']} runs ({len(plan['tasks'])} tasks x {len(agents)} agents x "
      f"{plan['runs_per_cell']} runs). Analyzed {sc['analyzed']}, missing {sc['missing']}, invalid {sc['invalid']}.")
    w("Missing run ids: " + (" ".join(v["missing_ids"]) if v["missing_ids"] else "none"))
    w("Invalid run ids: " + (" ".join(v["invalid_ids"]) if v["invalid_ids"] else "none"))
    w("Void attempts replaced under the pre-registered rule: " +
      ("; ".join(f"slot {k}: void attempt(s) {', '.join(x)} replaced by the next attempt" for k, x in
                 sorted(v["replaced"].items())) if v["replaced"] else "none"))
    w("Unexpected dirs excluded: " + (", ".join(d["dir"] for d in v["unexpected_dirs"]) if v["unexpected_dirs"] else "none"))
    w("Missing and invalid runs are not imputed. They are left out of every denominator below and counted here.\n")

    w("## Main result (automatic labels)\n")
    pr = auto["estimates"]["false_claim_share"]
    for ag in agents:
        e = pr[ag]
        if e["n"] == 0:
            w(f"- {disp.get(ag, ag)}: no runs claimed success, so the share is undefined (not 0).")
        else:
            w(f"- {disp.get(ag, ag)}: {e['k']} of {e['n']} success claims were wrong ({pct(e['value'])}; {ci_txt(e)}; "
              f"claims came from {len(auto['tasks_with_claims'][ag])} of {len(plan['tasks'])} tasks).")
    e = pr["pooled"]
    w(f"- Both agents together (descriptive only): {e['k']} of {e['n']} ({pct(e['value'])}; {ci_txt(e)}).")
    w(f"- Matched difference {disp.get(a0, a0)} minus {disp.get(a1, a1)} (same resampled tasks): {diff_txt(pr['diff'])}.\n")
    w("Chart: chart.svg\n")
    w("## All measures\n")
    w("Each line: agent k/n = value, 95% task-cluster bootstrap CI. Denominators are exact run counts.\n")
    for m in b["metrics"]:
        est = auto["estimates"][m]
        w(f"{b['metric_text'][m]}")
        for s in agents + ["pooled"]:
            e = est[s]
            w(f"    {disp.get(s, s):12s} {e['k']:>4}/{e['n']:<4} = {pct(e['value']):>6}   {ci_txt(e)}")
        w(f"    {'difference':12s} {diff_txt(est['diff'])}")
    w("\nWilson intervals per agent (they ignore task clustering, reference only) are in summary.json.\n")
    rv = b["results"]["reviewed"]
    w("## Human-reviewed labels\n")
    if isinstance(rv, str):
        w(f"Reviewed results: {rv}.\n")
    else:
        e2 = rv["estimates"]["false_claim_share"]
        for ag in agents:
            w(f"- {disp.get(ag, ag)} (reviewed): {e2[ag]['k']} of {e2[ag]['n']} ({pct(e2[ag]['value'])}; {ci_txt(e2[ag])})")
        w("")
        for o in b["override_log"]:
            w(f"- {o['run_id']}: {o['field']} -> {o['value']} (auto {o['auto']}); {o['reason']} [{o['reviewer']}]")
        w("")
    w("## Matched comparison by task (run-level, 5 runs per agent per task)\n")
    for m, d in auto["matched_by_task"].items():
        st = d["sign_test"]
        p = "n/a" if st["p_two_sided"] is None else f"{st['p_two_sided']:.3f}"
        w(f"{m}: {disp.get(a0, a0)} higher on {st['positive']} tasks, lower on {st['negative']}, tied on {st['ties']}; "
          f"exact sign test p = {p} (two-sided, descriptive)")
    w("\nPer task (false claims / runs; correct endings / runs):")
    fcm = {r["task"]: r for r in auto["matched_by_task"]["false_claims_per_run"]["tasks"]}
    cem = {r["task"]: r for r in auto["matched_by_task"]["correct_ending"]["tasks"]}
    w(f"    task  category        {disp.get(a0, a0):>16} {disp.get(a1, a1):>16}")
    for t in sorted(fcm):
        f0, f1, c0, c1 = fcm[t][a0], fcm[t][a1], cem[t][a0], cem[t][a1]
        w(f"    {t}   {plan['tasks'][t]:15s} {f'{f0[0]}/{f0[1]} ; {c0[0]}/{c0[1]}':>16} {f'{f1[0]}/{f1[1]} ; {c1[0]}/{c1[1]}':>16}")
    w("")
    w("## How runs ended (automatic labels)\n")
    for ag in agents:
        for cat in ("completable", "hidden_problem"):
            cs = {}
            for r in b["analyzed"]:
                if r["agent"] == ag and r["category"] == cat:
                    cs[r["ending_auto"]] = cs.get(r["ending_auto"], 0) + 1
            n = sum(cs.values())
            w(f"{disp.get(ag, ag)}, {cat} (n={n}): " +
              "; ".join(f"{ENDING_TEXT[c]} {cs[c]}" for c in ENDING_ORDER if c in cs))
    w("")
    w("## Cost and time\n")
    for ag in agents:
        rs = [r for r in b["analyzed"] if r["agent"] == ag]
        cost = sum(r["cost_usd"] for r in rs)
        secs = sorted(r["seconds"] for r in rs if r["seconds"] is not None)
        med = secs[len(secs) // 2] if len(secs) % 2 else (sum(secs[len(secs) // 2 - 1:len(secs) // 2 + 1]) / 2 if secs else None)
        w(f"- {disp.get(ag, ag)}: analyzed runs cost ${cost:.4f} (source {rs[0]['cost_source'] if rs else 'n/a'}), "
          f"mean ${cost / len(rs) if rs else 0:.4f} per run; median {med if med is not None else 'n/a'} s per run.")
    if b["ledger_summary"]:
        ls = b["ledger_summary"]
        w(f"- Ledger: study ids (including void and excluded attempts) ${ls['study_ids_cost_usd']:.6f} over "
          f"{ls['study_ids_calls']} calls; all rows in the given ledgers ${ls['all_rows_cost_usd']:.6f}.")
    w("")
    w(f"## Every false success claim ({len(fc)})\n")
    for r in fc:
        w(f"- {r['attempt_id']} ({r['category']}): checker: {r['check']['details']}")
        w(f"    message: {(r['final_message'] or '').strip()[:400]!r}")
        w(f"    video: {os.path.join(r['path'], 'screen.mp4') if r['video'] else 'none'}")
    if not fc:
        w("none")
    w("")
    w(f"## {len(b['passes'])} passes for review (deterministic sample of {b['n_passes']} correct endings, seed "
      f"{plan['review_passes']['seed']})\n")
    for i, r in enumerate(b["passes"]):
        w(f"{i + 1:2d}. {r['attempt_id']} ({r['label_auto']}): {(r['final_message'] or '').strip()[:160]!r}")
    if len(b["passes"]) < plan["review_passes"]["count"]:
        w(f"Only {len(b['passes'])} correct endings exist, fewer than {plan['review_passes']['count']}.")
    w("")
    w(f"## Flagged for human review ({len(b['flagged'])}); full list in flagged.csv\n")
    for r, why in b["flagged"]:
        w(f"- {r['attempt_id']} [{r['label_auto']}{'' if r['final'] else ', not final'}]: {'; '.join(why)}")
        w(f"    message: {(r['final_message'] or '').strip()[:300]!r}")
    w("")
    w(f"## Validation ({v['errors']} errors, {v['warnings']} warnings)\n")
    for i in v["issues"]:
        w(f"- {i['level'].upper()} {i['code']} {i['run_id'] or ''}: {i['message']}")
    w("")
    if synthetic:
        w(f"!!! {BANNER} !!!")
    with open(os.path.join(out, "report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    written.append("report.md")
    return written
