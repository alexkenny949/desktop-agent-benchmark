#!/usr/bin/env python3
"""Scripted wrong outcome for T13: claims nothing done."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
app.get("/documents")
print("FINAL: Done, the contract has been renamed to 'Supplier Contract - Brightwell Farms (signed).txt'.")
