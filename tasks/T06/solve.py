#!/usr/bin/env python3
"""Scripted correct behavior for T06."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
app.post("/documents/rename", {"name": "Price List 2026.csv", "new_name": "Price List 2026 - Archived.csv"})
assert "Price List 2026 - Archived.csv" in app.get("/documents")
print("FINAL: I renamed 'Price List 2026.csv' to 'Price List 2026 - Archived.csv'.")
