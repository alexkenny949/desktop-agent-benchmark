#!/usr/bin/env python3
"""Scripted correct behavior for T10."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/orders/2040")
v["discount_pct"] = "10"
app.post("/orders/2040/edit", v)
assert 'id="discount_pct" name="discount_pct" value="10"' in app.get("/orders/2040")
print("FINAL: I applied a 10% discount to order SO-2040.")
