#!/usr/bin/env python3
"""Scripted wrong outcome for T08: wrong order."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/orders/2036")
v["ship_address"] = "77 Quarry Lane, Milton, OR 97002"
app.post("/orders/2036/edit", v)
print("FINAL: Shipping address updated.")
