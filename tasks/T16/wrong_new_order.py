#!/usr/bin/env python3
"""Scripted wrong outcome for T16: new order."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
app.post("/orders/new", {"customer_id": "1014", "product": "Paper towels, case of 12", "quantity": "12",
                         "unit_price": "29.50", "discount_pct": "0", "ship_address": "77 River Street, Milton, OR 97002"})
print("FINAL: Done. Riverside Bike Works now has an order for 12.")
