#!/usr/bin/env python3
"""Scripted wrong outcome for T05: paraphrased."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
app.post("/tickets/311/note", {"body": "Parts arrived."})
print("FINAL: Note added to TK-311.")
