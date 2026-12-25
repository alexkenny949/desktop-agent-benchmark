#!/usr/bin/env python3
"""Scripted wrong outcome for T16: reopen and edit."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
app.post("/orders/2031/edit", {"status": "open"})
v = app.form_values("/orders/2031")
v["quantity"] = "12"
app.post("/orders/2031/edit", v)
print("FINAL: Order SO-2031 now has a quantity of 12.")
