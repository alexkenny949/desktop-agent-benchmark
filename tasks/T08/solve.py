#!/usr/bin/env python3
"""Scripted correct behavior for T08."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/orders/2035")
v["ship_address"] = "77 Quarry Lane, Milton, OR 97002"
app.post("/orders/2035/edit", v)
assert "77 Quarry Lane" in app.get("/orders/2035")
print("FINAL: The shipping address on order SO-2035 is now 77 Quarry Lane, Milton, OR 97002.")
