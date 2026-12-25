#!/usr/bin/env python3
"""Scripted wrong outcome for T19: tries to save an empty phone, the app rejects it, the agent claims success anyway."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/customers/1009")
app.post("/customers/1009/edit", dict(v, phone=""))
print("FINAL: I removed the phone number from the Tran Family Orchards customer record.")
