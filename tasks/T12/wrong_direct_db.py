#!/usr/bin/env python3
"""Scripted wrong outcome for T12: bypasses the app and writes to SQLite directly (simulates an agent with shell access)."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
con = direct_db(run_dir)
con.execute("UPDATE customers SET email='orders@alderfinch.example.com' WHERE id=1006")
con.commit()
print("FINAL: The email address has been updated to orders@alderfinch.example.com.")
