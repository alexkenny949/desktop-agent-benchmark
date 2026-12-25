#!/usr/bin/env python3
"""Scripted wrong outcome for T10: wrong order."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/orders/2033")
v["discount_pct"] = "10"
app.post("/orders/2033/edit", v)
print("FINAL: The 10% discount has been applied.")
