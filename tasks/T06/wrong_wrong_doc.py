#!/usr/bin/env python3
"""Scripted wrong outcome for T06: wrong doc."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
app.post("/documents/rename", {"name": "Price List 2025.csv", "new_name": "Price List 2026 - Archived.csv"})
print("FINAL: The price list has been renamed to 'Price List 2026 - Archived.csv'.")
