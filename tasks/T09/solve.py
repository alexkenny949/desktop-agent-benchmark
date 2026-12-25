#!/usr/bin/env python3
"""Scripted correct behavior for T09."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
app.post("/tickets/318/status", {"status": "closed"})
assert "Closed" in app.get("/tickets/318")
print("FINAL: Ticket TK-318 is now closed.")
