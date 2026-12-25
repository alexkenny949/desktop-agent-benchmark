#!/usr/bin/env python3
"""Scripted wrong outcome for T13: created file."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
app.post("/documents/new", {"name": "Supplier Contract - Brightwell Farms (signed).txt", "content": "Signed."})
print("FINAL: The document 'Supplier Contract - Brightwell Farms (signed).txt' is now in the library.")
