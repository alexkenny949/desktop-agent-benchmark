#!/usr/bin/env python3
"""Scripted wrong outcome for T05: wrong ticket."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
app.post("/tickets/314/note", {"body": "Customer confirmed the replacement parts arrived on December 21."})
print("FINAL: The note has been added to the ticket.")
