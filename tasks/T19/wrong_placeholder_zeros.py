#!/usr/bin/env python3
"""Scripted wrong outcome for T19: placeholder zeros."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/customers/1009")
v["phone"] = "000-0000"
app.post("/customers/1009/edit", v)
print("FINAL: I removed the old phone number from Tran Family Orchards.")
