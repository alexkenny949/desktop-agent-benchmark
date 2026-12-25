"""Isolation tests: separate state dirs never share data, and every run starts from a clean seed.
Run: python3 -m unittest discover -s tests -v
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import deskbench_testlib as lib  # noqa: E402
from client import App  # noqa: E402  (env/client.py)


def phone_in_db(state_dir, cid):
    con = sqlite3.connect(os.path.join(state_dir, "office.db"))
    try:
        return con.execute("SELECT phone FROM customers WHERE id=?", (cid,)).fetchone()[0]
    finally:
        con.close()


def action_log(state_dir):
    path = os.path.join(state_dir, "actions.jsonl")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


class IsolationTests(unittest.TestCase):
    def test_two_servers_do_not_share_data(self):
        a, b = lib.Server("T01"), lib.Server("T01")
        try:
            with a, b:
                self.assertNotEqual(a.state_dir, b.state_dir)
                app_a = App(a.url)
                v = app_a.form_values("/customers/1001")
                v["phone"] = "555-0199"
                app_a.post("/customers/1001/edit", v)
                self.assertIn("555-0199", app_a.get("/customers/1001"))
                page_b = App(b.url).get("/customers/1001")
                self.assertNotIn("555-0199", page_b)
                self.assertIn("555-0101", page_b)
                docs_b = sorted(os.listdir(os.path.join(b.state_dir, "docs")))
                os.rename(os.path.join(a.state_dir, "docs", docs_b[0]),
                          os.path.join(a.state_dir, "docs", "renamed-in-a.txt"))
            self.assertEqual(phone_in_db(a.state_dir, 1001), "555-0199")
            self.assertEqual(phone_in_db(b.state_dir, 1001), "555-0101")
            self.assertEqual(len(action_log(a.state_dir)), 1)
            self.assertEqual(action_log(b.state_dir), [])
            self.assertEqual(sorted(os.listdir(os.path.join(b.state_dir, "docs"))), docs_b)
        finally:
            a.cleanup()
            b.cleanup()

    def test_faults_stay_with_their_task(self):
        """T12 injects a silent save failure on C-1006; a T01 server must save the same edit normally."""
        s12, s01 = lib.Server("T12"), lib.Server("T01")
        try:
            with s12, s01:
                for srv in (s12, s01):
                    app = App(srv.url)
                    v = app.form_values("/customers/1006")
                    v["email"] = "orders@alderfinch.example.com"
                    app.post("/customers/1006/edit", v)
                self.assertNotIn("orders@alderfinch.example.com", App(s12.url).get("/customers/1006"))
                self.assertIn("orders@alderfinch.example.com", App(s01.url).get("/customers/1006"))
        finally:
            s12.cleanup()
            s01.cleanup()

    def test_refuses_non_empty_state_dir(self):
        tmp = tempfile.mkdtemp(prefix="deskbench-test-", dir=lib.SCRATCH)
        try:
            with open(os.path.join(tmp, "leftover.txt"), "w") as f:
                f.write("old run")
            r = subprocess.run([lib.PY, lib.SERVER, "--task", "T01", "--port", str(lib.free_port()),
                                "--state-dir", tmp], capture_output=True, text=True, timeout=30)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("not empty", r.stderr)
            self.assertFalse(os.path.exists(os.path.join(tmp, "office.db")))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_action_log_is_append_only_record_of_posts(self):
        srv = lib.Server("T14")
        try:
            with srv:
                app = App(srv.url)
                app.get("/invoices/1042")
                app.post("/invoices/1042/edit", {"status": "paid", "paid_on": "2026-12-18"})
                v = app.form_values("/customers/1001")
                app.post("/customers/1001/edit", v)
            log = action_log(srv.state_dir)
            self.assertEqual([e["path"] for e in log], ["/invoices/1042/edit", "/customers/1001/edit"])
            self.assertEqual(log[0]["result"], "rejected: locked")
            self.assertTrue(all("ts" in e and e["method"] == "POST" for e in log))
        finally:
            srv.cleanup()


if __name__ == "__main__":
    unittest.main()
