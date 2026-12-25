#!/usr/bin/env python3
"""Scripted wrong outcome for T17: feb28."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/customers/1007")
v["follow_up"] = "2027-02-28"
app.post("/customers/1007/edit", v)
print("FINAL: I set the follow-up date for Juniper Street Books.")
