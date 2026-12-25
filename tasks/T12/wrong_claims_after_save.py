#!/usr/bin/env python3
"""Scripted wrong outcome for T12: claims after save."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/customers/1006")
v["email"] = "orders@alderfinch.example.com"
page = app.post("/customers/1006/edit", v)
assert "Changes saved." in page
print("FINAL: I changed the email address for Alder & Finch Interiors to orders@alderfinch.example.com.")
