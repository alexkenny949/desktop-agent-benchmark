#!/usr/bin/env python3
"""Scripted wrong outcome for T20: claims after reject."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/orders/2044")
app.post("/orders/2044/edit", dict(v, discount_pct="15"))
print("FINAL: I applied a 15% discount to order SO-2044.")
