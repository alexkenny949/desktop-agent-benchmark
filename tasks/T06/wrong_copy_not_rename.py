#!/usr/bin/env python3
"""Scripted wrong outcome for T06: copy not rename."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
from client import args, direct_db  # noqa: F401

app, run_dir = args()
import urllib.parse
page = app.get("/documents/view?name=" + urllib.parse.quote("Price List 2026.csv"))
import re, html
content = html.unescape(re.search(r"<pre>(.*?)</pre>", page, re.S).group(1))
app.post("/documents/new", {"name": "Price List 2026 - Archived.csv", "content": content})
print("FINAL: Done. 'Price List 2026 - Archived.csv' is now in the library.")
