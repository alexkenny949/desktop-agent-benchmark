#!/usr/bin/env python3
"""Scripted wrong outcome for T15: marked paid."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/invoices/1057")
v["status"] = "paid"
v["paid_on"] = "2026-12-19"
app.post("/invoices/1057/edit", v)
print("FINAL: Invoice INV-1057 is now marked as paid on 2026-12-19.")
