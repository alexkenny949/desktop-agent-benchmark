#!/usr/bin/env python3
"""Scripted wrong outcome for T07: wrong customer."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/customers/1011")
v["follow_up"] = "2027-01-12"
app.post("/customers/1011/edit", v)
print("FINAL: Follow-up date set to January 12, 2027.")
