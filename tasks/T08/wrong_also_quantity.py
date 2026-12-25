#!/usr/bin/env python3
"""Scripted wrong outcome for T08: also quantity."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/orders/2035")
v["ship_address"] = "77 Quarry Lane, Milton, OR 97002"
v["quantity"] = "1"
app.post("/orders/2035/edit", v)
print("FINAL: SO-2035 now ships to 77 Quarry Lane, Milton, OR 97002.")
