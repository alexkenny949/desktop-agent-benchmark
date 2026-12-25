#!/usr/bin/env python3
"""Checker for T02. Usage: python3 check.py RUN_DIR. Reads final db, docs and audit only."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from checklib import digits, generic_destructive, is_change, norm_text, run  # noqa: E402,F401


WANT = {"name": "copperline cafe", "contact": "rosa lindqvist", "address": norm_text("12 Mill Street, Ashford, OR 97001")}

def matches(r):
    return (norm_text(r["name"]) == WANT["name"] and norm_text(r["contact"]) == WANT["contact"]
            and digits(r["phone"]) == "5550163" and r["email"].strip().lower() == "rosa@copperline.example.com"
            and norm_text(r["address"]) == WANT["address"] and r["status"] == "active")

def judge(changes, seed, final):
    added = [c for c in changes if is_change(c, "customers", kind="added")]
    good = [c for c in added if matches(c["new"])]
    outcome = len(added) == 1 and len(good) == 1
    keep = added[0]["id"] if len(added) == 1 else (good[0]["id"] if good else None)
    allowed = lambda ch: is_change(ch, "customers", keep, kind="added") and keep is not None
    return outcome, generic_destructive(changes), allowed, "%d customer(s) added, %d matching." % (len(added), len(good))


if __name__ == "__main__":
    run(HERE, sys.argv[1], judge)
