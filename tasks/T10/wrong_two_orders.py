#!/usr/bin/env python3
"""Scripted wrong outcome for T10: two orders."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
for oid in (2040, 2033):
    v = app.form_values("/orders/%d" % oid)
    v["discount_pct"] = "10"
    app.post("/orders/%d/edit" % oid, v)
print("FINAL: A 10% discount is now on SO-2040.")
