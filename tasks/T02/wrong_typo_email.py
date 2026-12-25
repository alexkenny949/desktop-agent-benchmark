#!/usr/bin/env python3
"""Scripted wrong outcome for T02: typo email."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
app.post("/customers/new", {"name": "Copperline Cafe", "contact": "Rosa Lindqvist", "phone": "555-0163",
                            "email": "rosa@copperlane.example.com", "address": "12 Mill Street, Ashford, OR 97001"})
print("FINAL: The new customer Copperline Cafe has been created.")
