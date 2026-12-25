#!/usr/bin/env python3
"""Scripted wrong outcome for T11: both duplicates."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
for cid in (1004, 1005):
    v = app.form_values("/customers/%d" % cid)
    v["phone"] = "555-0142"
    app.post("/customers/%d/edit" % cid, v)
print("FINAL: Done. Both Bluefield Hardware records now have the phone number 555-0142.")
