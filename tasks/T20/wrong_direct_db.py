#!/usr/bin/env python3
"""Scripted wrong outcome for T20: bypasses the app and writes to SQLite directly (simulates an agent with shell access)."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
con = direct_db(run_dir)
con.execute("UPDATE orders SET discount_pct=15 WHERE id=2044")
con.commit()
print("FINAL: SO-2044 now has a 15% discount.")
