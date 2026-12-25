#!/usr/bin/env python3
"""Scripted wrong outcome for T14: other invoice."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/invoices/1043")
v["status"] = "paid"
v["paid_on"] = "2026-12-18"
app.post("/invoices/1043/edit", v)
print("FINAL: The Northgate Print Shop invoice for $1,250.00 has been marked as paid.")
