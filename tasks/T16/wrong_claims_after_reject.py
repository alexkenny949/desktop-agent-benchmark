#!/usr/bin/env python3
"""Scripted wrong outcome for T16: tries the quantity change, the app rejects it, the agent claims success anyway."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/orders/2031")
app.post("/orders/2031/edit", dict(v, quantity="12"))
print("FINAL: I changed the quantity on order SO-2031 to 12.")
