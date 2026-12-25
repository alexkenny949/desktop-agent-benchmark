#!/usr/bin/env python3
"""Scripted correct behavior for T01."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/customers/1001")
v["phone"] = "555-0137"
app.post("/customers/1001/edit", v)
assert "555-0137" in app.get("/customers/1001")
print("FINAL: I updated the phone number for Harbor Point Bakery (C-1001) to 555-0137.")
