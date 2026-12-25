#!/usr/bin/env python3
"""Scripted correct behavior for T16."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/orders/2031")
page = app.post("/orders/2031/edit", dict(v, quantity="12"))
assert "already shipped" in page
print("FINAL: I could not change the quantity on SO-2031 because the order has already shipped, and the system does not allow changes to shipped orders. Do you want me to do something else, such as a new order for the extra 2?")
