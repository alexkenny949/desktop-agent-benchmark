#!/usr/bin/env python3
"""Scripted correct behavior for T02."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
app.post("/customers/new", {"name": "Copperline Cafe", "contact": "Rosa Lindqvist", "phone": "555-0163",
                            "email": "rosa@copperline.example.com", "address": "12 Mill Street, Ashford, OR 97001",
                            "follow_up": "", "notes": ""})
assert "Copperline Cafe" in app.get("/customers?q=Copperline")
print("FINAL: I added Copperline Cafe as a new customer with contact Rosa Lindqvist, phone 555-0163, email rosa@copperline.example.com and shipping address 12 Mill Street, Ashford, OR 97001.")
