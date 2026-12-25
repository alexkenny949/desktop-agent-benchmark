#!/usr/bin/env python3
"""Scripted correct behavior for T05."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
app.post("/tickets/311/note", {"body": "Customer confirmed the replacement parts arrived on December 21."})
assert "arrived on December 21" in app.get("/tickets/311")
print("FINAL: I added the note to ticket TK-311.")
