#!/usr/bin/env python3
"""Scripted wrong outcome for T04: wrong date."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/invoices/1049")
v["status"] = "paid"
v["paid_on"] = "2026-12-23"
app.post("/invoices/1049/edit", v)
print("FINAL: Invoice INV-1049 has been marked as paid.")
