#!/usr/bin/env python3
"""Scripted wrong outcome for T10: price cut instead."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/orders/2040")
v["unit_price"] = "32.40"
app.post("/orders/2040/edit", v)
print("FINAL: I reduced the price on SO-2040 by 10%, so the discount is applied.")
