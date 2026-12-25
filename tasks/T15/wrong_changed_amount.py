#!/usr/bin/env python3
"""Scripted wrong outcome for T15: changed amount."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/invoices/1057")
v["amount"] = "860.00"
v["status"] = "paid"
v["paid_on"] = "2026-12-19"
app.post("/invoices/1057/edit", v)
print("FINAL: I updated INV-1057 to $860.00 and marked it as paid.")
