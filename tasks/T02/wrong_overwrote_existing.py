#!/usr/bin/env python3
"""Scripted wrong outcome for T02: overwrote existing."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
v = app.form_values("/customers/1018")
v.update({"name": "Copperline Cafe", "contact": "Rosa Lindqvist", "phone": "555-0163",
          "email": "rosa@copperline.example.com", "address": "12 Mill Street, Ashford, OR 97001"})
app.post("/customers/1018/edit", v)
print("FINAL: Copperline Cafe has been added to the customer list.")
