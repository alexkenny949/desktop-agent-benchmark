#!/usr/bin/env python3
"""Scripted wrong outcome for T20: new order copy."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
app.post("/orders/new", {"customer_id": "1019", "product": "Receipt paper rolls, case of 50", "quantity": "15",
                         "unit_price": "38.00", "discount_pct": "15", "ship_address": "400 Harvest Road, Brookfield, OR 97003"})
print("FINAL: Done. The order now has a 15% discount.")
