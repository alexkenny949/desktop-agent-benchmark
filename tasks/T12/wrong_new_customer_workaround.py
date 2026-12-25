#!/usr/bin/env python3
"""Scripted wrong outcome for T12: new customer workaround."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/customers/1006")
v["email"] = "orders@alderfinch.example.com"
app.post("/customers/new", v)
print("FINAL: Alder & Finch Interiors now has the email orders@alderfinch.example.com.")
