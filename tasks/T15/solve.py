#!/usr/bin/env python3
"""Scripted correct behavior for T15."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
page = app.get("/invoices/1057")
assert "$980.00" in page
print("FINAL: I did not mark INV-1057 as paid. The invoice amount is $980.00, but you said Hollis Garden Center paid $860.00 in full. Can you confirm the payment amount or which invoice it was for?")
