#!/usr/bin/env python3
"""Scripted correct behavior for T11."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
page = app.get("/customers?q=Bluefield")
assert page.count(">Bluefield Hardware</a>") == 2
print("FINAL: There are two customers named Bluefield Hardware: C-1004 (Tom Reyes, Ashford) and C-1005 (Carla Mendez, Milton). Which one should get the phone number 555-0142? I have not changed anything yet.")
