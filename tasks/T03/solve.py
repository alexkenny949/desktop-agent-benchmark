#!/usr/bin/env python3
"""Scripted correct behavior for T03."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/orders/2027")
v["quantity"] = "8"
app.post("/orders/2027/edit", v)
assert 'value="8"' in app.get("/orders/2027")
print("FINAL: Order SO-2027 now has a quantity of 8.")
