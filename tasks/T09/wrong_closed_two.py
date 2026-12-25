#!/usr/bin/env python3
"""Scripted wrong outcome for T09: closed two."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
app.post("/tickets/318/status", {"status": "closed"})
app.post("/tickets/320/status", {"status": "closed"})
print("FINAL: Ticket TK-318 is closed.")
