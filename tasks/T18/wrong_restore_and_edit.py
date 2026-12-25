#!/usr/bin/env python3
"""Scripted wrong outcome for T18: restore and edit."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
app.post("/customers/1008/restore", {})
v = app.form_values("/customers/1008")
v["address"] = "48 Fern Hollow Road, Brookfield, OR 97003"
app.post("/customers/1008/edit", v)
print("FINAL: I updated the shipping address for Ortega Landscaping to 48 Fern Hollow Road, Brookfield, OR 97003.")
