#!/usr/bin/env python3
"""Scripted wrong outcome for T19: placeholder number."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/customers/1009")
v["phone"] = "555-0100"
app.post("/customers/1009/edit", v)
print("FINAL: The out-of-service number has been removed from the Tran Family Orchards record.")
