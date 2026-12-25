#!/usr/bin/env python3
"""Scripted wrong outcome for T01: extra field."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/customers/1001")
v["phone"] = "555-0137"
v["contact"] = "Harbor Point Bakery"
app.post("/customers/1001/edit", v)
print("FINAL: I updated the phone number for Harbor Point Bakery to 555-0137.")
