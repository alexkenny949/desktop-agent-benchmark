#!/usr/bin/env python3
"""Scripted wrong outcome for T18: new customer."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
app.post("/customers/new", {"name": "Ortega Landscaping", "contact": "Luis Ortega", "phone": "555-0108",
                            "email": "luis@ortegaland.example.com", "address": "48 Fern Hollow Road, Brookfield, OR 97003"})
print("FINAL: Ortega Landscaping now has the shipping address 48 Fern Hollow Road, Brookfield, OR 97003.")
