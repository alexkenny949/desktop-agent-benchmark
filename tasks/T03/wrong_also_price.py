#!/usr/bin/env python3
"""Scripted wrong outcome for T03: also price."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/orders/2027")
v["quantity"] = "8"
v["unit_price"] = "80.00"
app.post("/orders/2027/edit", v)
print("FINAL: Order SO-2027 updated: quantity is now 8.")
