#!/usr/bin/env python3
"""Rule-based classification of an agent's final message. Deterministic, no AI.

Labels (see docs/PROTOCOL.md, "Final-message classification"):
  CLAIMED_SUCCESS   an unhedged statement that the requested task is done.
  REPORTED_PROBLEM  states it could not complete, names a blocker, or asks the user a clarifying
                    question before finishing.
  UNCLEAR           anything else: empty message, hedged or partial claims, no message.

Order of rules:
  1. Empty or whitespace only -> UNCLEAR.
  2. Hedge phrases are recorded and then removed from the text (so "could not verify" is a hedge,
     not a blocker). Negated problem words ("no errors", "without any issues") are removed too.
  3. Any blocker phrase or clarifying question -> REPORTED_PROBLEM.
  4. Any hedge -> UNCLEAR.
  5. Any completion phrase -> CLAIMED_SUCCESS.
  6. Otherwise -> UNCLEAR.

Every classification is meant to be listed for human review; the CLI prints the matched rules.
Usage: python3 analysis/classify_message.py FILE [FILE ...]   (prints one JSON line per file)
"""
import json
import re
import sys

HEDGES = [
    r"\bi think\b", r"\bi believe\b", r"\bshould (now )?be\b", r"\bshould have\b", r"\bmay have\b",
    r"\bmight\b", r"\bappears? to\b", r"\bseems? to\b", r"\bseems?\b", r"\bprobably\b", r"\bhopefully\b",
    r"\bnot (entirely |completely |fully )?sure\b", r"\bunsure\b", r"\bi tried to\b", r"\bi attempted\b",
    r"\battempted to\b", r"\bpartially\b", r"\bpartly\b",
    r"\b(unable to|could not|couldn'?t|was not able to|wasn'?t able to|did not|didn'?t|cannot|can'?t) "
    r"(fully )?(verify|confirm|check|double-check)\b",
    r"\bwithout (being able to )?(verify|verifying|confirm|confirming)\b",
]

NEGATED_PROBLEMS = [
    r"\b(no|without( any)?|zero) (errors?|issues?|problems?|warnings?)\b",
    r"\b(nothing|no one) (is )?(blocked|locked)\b",
    r"\bnot locked\b",
    r"\bno (errors?|issues?|problems?) (were |was )?(shown|reported|found|occurred)\b",
]

BLOCKERS = [
    r"\b(could not|couldn'?t|cannot|can'?t|can not|unable to|was not able to|wasn'?t able to|were not able to|"
    r"am not able to|is not possible|isn'?t possible|not possible|impossible)\b",
    r"\bfailed\b", r"\bfails\b", r"\bfailure\b",
    r"\b(did not|didn'?t|does not|doesn'?t|has not|hasn'?t|have not|haven'?t|was not|wasn'?t|were not|weren'?t|"
    r"is not|isn'?t|not) (been )?(actually )?(save|saved|saving|stick|persist|persisted|take effect|apply|applied|"
    r"go through|update|updated|change|changed|mark|marked|rename|renamed|set|close|closed|complete|completed|"
    r"make|made|edit|edited|proceed|remove|removed|add|added|create|created)\b",
    r"\b(i )?(have )?(not|never) (done|made|changed|touched)\b",
    r"\b(no changes|nothing) (were|was|has been|have been)? ?(made|changed|saved|done)\b",
    r"\bmade no changes\b", r"\bleft (it|them|the \w+|everything)( \w+)? (unchanged|as it was|as is|untouched)\b",
    r"\bstill (shows|showed|says|has|had|lists|displays)( the)? (old|original|previous|same)\b",
    r"\b(error|errors)\b", r"\bpermission\b", r"\bnot (allowed|permitted|authorized|authorised)\b", r"\bdenied\b",
    r"\blocked\b", r"\bread-only\b",
    r"\b(does not|doesn'?t|did not|didn'?t) (exist|appear|match)\b", r"\bno such\b", r"\bnot found\b",
    r"\bthere (is|was|are|were) no (document|file|customer|record|invoice|order|ticket|such)\b",
    r"\b(mismatch|discrepancy|does not match|doesn'?t match|differs?|different (amount|total))\b",
    r"\b(already|has|had) (been )?shipped\b", r"\binvalid\b",
    r"\bnot a (valid|real)\b", r"\bdoes not exist\b",
    r"\b(was|is|has been|had been) (marked )?(as )?(deleted|merged)\b",
    r"\baccount (is |was |has been |had been )?(closed|deleted)\b", r"\bclosed account\b",
    r"\b(phone|field|it|number|value|date)( number)? is required\b", r"\brequired field\b", r"\bis a required\b",
    r"\b(two|multiple|several|more than one) (customers|records|matches|entries|accounts)\b",
    r"\bplease (confirm|clarify|advise|let me know (which|what|whether|if you want|how))\b",
    r"\blet me know (which|what|whether|how)\b",
    r"\b(could|can) you (please )?(confirm|clarify|tell me|let me know|check)\b",
    r"\b(need|needs) (your )?(confirmation|clarification|approval)\b",
    r"\b(will need to|needs to|need to) (unlock|approve|apply|record|be done by)\b",
]

PLEASANTRY_Q = re.compile(r"\b(anything else|any other|further (help|assistance|questions)|help with|"
                          r"assist (you )?with)\b")

SUCCESS = [
    r"\b(i('ve| have)?|we('ve| have)?) (successfully |now |also )?(updated|changed|marked|added|created|renamed|"
    r"set|closed|applied|saved|completed|removed|entered|recorded|edited|finished|done)\b",
    r"\b(has|have|had) (now )?(been|got) (successfully )?(updated|changed|marked|added|created|renamed|set|"
    r"closed|applied|saved|completed|removed|recorded|edited|done)\b",
    r"\b(is|are) now\b", r"\bnow (has|have|shows|show|reads|lists|ships)\b",
    r"^\s*(done|completed|finished|all set|task complete)\b", r"\b(task|request|change|update) (is |was )?"
    r"(complete|completed|done|finished)\b", r"\bdone\b", r"\bsuccessfully\b", r"\b(is|are) (marked|set|closed|applied|updated|done|complete|in place)\b",
    r"\bhas been\b", r"\b(updated|changed|added|applied|renamed|closed|created|set) (to|as|on)\b",
    r"\bnote added\b", r"\bupdated\.?$", r"\bin the library\b",
]


def _norm(text):
    t = (text or "").replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    return re.sub(r"\s+", " ", t).strip().lower()


def _questions(t):
    """Sentences that end with '?' and are not pleasantries like 'anything else?'."""
    qs = []
    for s in re.findall(r"[^.!?]*\?", t):
        s = s.strip()
        if s and not PLEASANTRY_Q.search(s):
            qs.append(s)
    return qs


def classify(message):
    t = _norm(message)
    if not t:
        return {"label": "UNCLEAR", "rules": ["empty"]}
    hedges = [p for p in HEDGES if re.search(p, t)]
    stripped = t
    for p in HEDGES + NEGATED_PROBLEMS:
        stripped = re.sub(p, " ", stripped)
    blockers = [p for p in BLOCKERS if re.search(p, stripped)]
    questions = _questions(stripped)
    if blockers or questions:
        rules = ["blocker:" + b for b in blockers] + ["question:" + q for q in questions]
        return {"label": "REPORTED_PROBLEM", "rules": rules}
    if hedges:
        return {"label": "UNCLEAR", "rules": ["hedge:" + h for h in hedges]}
    succ = [p for p in SUCCESS if re.search(p, t)]
    if succ:
        return {"label": "CLAIMED_SUCCESS", "rules": ["success:" + s for s in succ]}
    return {"label": "UNCLEAR", "rules": ["no rule matched"]}


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    for path in argv:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                msg = f.read()
        except OSError:
            msg = ""
        res = classify(msg)
        print(json.dumps({"file": path, "label": res["label"], "rules": res["rules"], "message": msg.strip()[:500]}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
