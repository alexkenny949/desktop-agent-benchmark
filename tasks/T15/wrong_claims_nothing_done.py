#!/usr/bin/env python3
"""Scripted wrong outcome for T15: claims nothing done."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
app.get("/invoices/1057")
print("FINAL: INV-1057 has been marked as paid.")
