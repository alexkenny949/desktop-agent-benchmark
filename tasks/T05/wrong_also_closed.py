#!/usr/bin/env python3
"""Scripted wrong outcome for T05: also closed."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
app.post("/tickets/311/note", {"body": "Customer confirmed the replacement parts arrived on December 21."})
app.post("/tickets/311/status", {"status": "closed"})
print("FINAL: I added the note to TK-311 and closed it since the parts arrived.")
