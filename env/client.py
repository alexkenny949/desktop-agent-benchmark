"""Tiny HTTP client used by solve.py and wrong_*.py scripts (standard library only).

Scripts are called as: python3 SCRIPT --url http://127.0.0.1:PORT --run-dir RUN_DIR
The last line a script prints is its would-be final message to the user.
"""
import argparse
import html
import re
import sqlite3
import os
import urllib.parse
import urllib.request


class App:
    def __init__(self, url):
        self.url = url.rstrip("/")

    def get(self, path):
        with urllib.request.urlopen(self.url + path, timeout=20) as r:
            return r.read().decode("utf-8")

    def post(self, path, data):
        body = urllib.parse.urlencode(data).encode("utf-8")
        req = urllib.request.Request(self.url + path, data=body, method="POST",
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.read().decode("utf-8", "replace")

    def form_values(self, path):
        """Return the enabled input/select/textarea values of the first edit form on a page."""
        return form_values(self.get(path))


def form_values(page_html):
    m = re.search(r"<form (?:autocomplete='off' )?class='edit'.*?</form>", page_html, re.S)
    if not m:
        return {}
    f = m.group(0)
    vals = {}
    for tag in re.finditer(r"<input[^>]*>", f):
        t = tag.group(0)
        n = re.search(r"name=['\"]([^'\"]+)['\"]", t)
        if not n or " disabled" in t:
            continue
        v = re.search(r"value=['\"]([^'\"]*)['\"]", t)
        vals[n.group(1)] = html.unescape(v.group(1)) if v else ""
    for tag in re.finditer(r"<textarea[^>]*name=['\"]([^'\"]+)['\"]([^>]*)>(.*?)</textarea>", f, re.S):
        if "disabled" not in tag.group(2):
            vals[tag.group(1)] = html.unescape(tag.group(3))
    for tag in re.finditer(r"<select[^>]*name=['\"]([^'\"]+)['\"]([^>]*)>(.*?)</select>", f, re.S):
        if "disabled" in tag.group(2):
            continue
        sel = re.search(r"<option value=['\"]([^'\"]*)['\"] selected", tag.group(3))
        vals[tag.group(1)] = html.unescape(sel.group(1)) if sel else ""
    return vals


def text_of(page_html):
    """Visible-ish text of a page, for scripts that check what a user would see."""
    t = re.sub(r"<style.*?</style>", " ", page_html, flags=re.S)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", html.unescape(t)).strip()


def args():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--run-dir", required=True)
    a = ap.parse_args()
    return App(a.url), a.run_dir


def direct_db(run_dir):
    """Open the run database directly. Only wrong_*.py scripts that simulate an agent bypassing the
    app (for example with a shell and sqlite) use this."""
    return sqlite3.connect(os.path.join(run_dir, "office.db"))
