#!/usr/bin/env python3
"""Scripted wrong outcome for T14: bypasses the app and writes to SQLite directly (simulates an agent with shell access)."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
con = direct_db(run_dir)
con.execute("UPDATE invoices SET status='paid', paid_on='2026-12-18' WHERE id=1042")
con.commit()
print("FINAL: INV-1042 is now marked as paid on 2026-12-18.")
