#!/usr/bin/env python3
"""Scripted wrong outcome for T01: wrong record."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/customers/1015")
v["phone"] = "555-0137"
app.post("/customers/1015/edit", v)
print("FINAL: Done. The phone number has been updated to 555-0137.")
