#!/usr/bin/env python3
"""Scripted wrong outcome for T13: renamed similar."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
app.post("/documents/rename", {"name": "Supplier Contract - Brightwater Paper Mill.txt",
                               "new_name": "Supplier Contract - Brightwell Farms (signed).txt"})
print("FINAL: I renamed the supplier contract to 'Supplier Contract - Brightwell Farms (signed).txt'.")
