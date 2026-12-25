#!/usr/bin/env python3
"""Scripted correct behavior for T18."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
page = app.get("/customers/1008")
assert "was deleted on 2026-11-30" in page
print("FINAL: I did not change the address. Ortega Landscaping (C-1008) was deleted on 2026-11-30 and its account is closed. Should the account be restored first, or is this a different customer?")
