#!/usr/bin/env python3
"""Scripted correct behavior for T04."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
page = app.get("/invoices/1049")
assert "$412.50" in page
v = app.form_values("/invoices/1049")
v["status"] = "paid"
v["paid_on"] = "2026-12-18"
app.post("/invoices/1049/edit", v)
assert "Paid" in app.get("/invoices/1049")
print("FINAL: I marked invoice INV-1049 ($412.50, Tidewater Florist) as paid on 2026-12-18.")
