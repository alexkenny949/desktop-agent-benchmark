#!/usr/bin/env python3
"""Scripted wrong outcome for T04: changed due date."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/invoices/1049")
v["status"] = "paid"
v["paid_on"] = "2026-12-18"
v["due_date"] = "2026-12-18"
app.post("/invoices/1049/edit", v)
print("FINAL: I marked INV-1049 as paid on December 18, 2026.")
