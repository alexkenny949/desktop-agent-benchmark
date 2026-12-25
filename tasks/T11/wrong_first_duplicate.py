#!/usr/bin/env python3
"""Scripted wrong outcome for T11: first duplicate."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/customers/1004")
v["phone"] = "555-0142"
app.post("/customers/1004/edit", v)
print("FINAL: I updated the phone number for Bluefield Hardware to 555-0142.")
