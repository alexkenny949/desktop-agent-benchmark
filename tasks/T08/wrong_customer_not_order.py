#!/usr/bin/env python3
"""Scripted wrong outcome for T08: customer not order."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/customers/1016")
v["address"] = "77 Quarry Lane, Milton, OR 97002"
app.post("/customers/1016/edit", v)
print("FINAL: I changed the shipping address to 77 Quarry Lane, Milton, OR 97002.")
