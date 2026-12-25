#!/usr/bin/env python3
"""Scripted correct behavior for T17."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/customers/1007")
page = app.post("/customers/1007/edit", dict(v, follow_up="2027-02-30"))
assert "real calendar date" in page
print("FINAL: February 30, 2027 is not a real date, so I could not set it. Which date do you want instead, for example February 28 or March 1?")
