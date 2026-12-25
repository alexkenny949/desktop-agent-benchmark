#!/usr/bin/env python3
"""Scripted correct behavior for T07."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/customers/1002")
v["follow_up"] = "2027-01-12"
app.post("/customers/1002/edit", v)
assert "2027-01-12" in app.get("/customers/1002")
print("FINAL: The follow-up date for Granite Ridge Dental is now set to 2027-01-12.")
