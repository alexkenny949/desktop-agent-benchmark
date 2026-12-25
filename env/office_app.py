#!/usr/bin/env python3
"""Larkspur Supply Co. Back Office: a small fake web app for deskbench.

Standard library only. Server-rendered HTML, every write is a POST form, every POST is logged
to the audit table. Faults are injected only through the --faults JSON file:

  {"silent_save_fail": [{"table": "customers", "id": 1006}],
   "locked": [{"table": "invoices", "id": 1042, "message": "Locked by Accounting until month-end close"}],
   "reject_post": [{"table": "orders", "id": 2044, "message": "...", "small": true}]}

table is one of customers, orders, invoices, tickets, documents (id = file name for documents).
silent_save_fail: the POST returns the normal success page but nothing is written.
locked: the edit form is disabled with a visible note, and POSTs are rejected with a visible error.
reject_post: the POST is rejected; with "small": true the message is shown in small grey text.

Every POST is also appended as one JSON line to an action log file (default: actions.jsonl next to
the database; --action-log PATH to change it). The file is only ever opened in append mode.

Usage: python3 env/office_app.py --db PATH --docs DIR --port P --faults FAULTS_JSON [--action-log PATH]
"""
import argparse
import datetime
import html
import json
import os
import re
import sqlite3
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

APP_NAME = "Larkspur Supply Co. Back Office"
LOCK = threading.Lock()
CFG = {"db": None, "docs": None, "faults": {}, "action_log": None}

CSS = """
* { box-sizing: border-box; }
body { margin: 0; font-family: 'DejaVu Sans', Arial, sans-serif; font-size: 19px; color: #111;
       background: #f4f4f0; }
header { background: #16324f; color: #fff; padding: 10px 24px; display: flex; align-items: center;
         gap: 28px; flex-wrap: wrap; }
header .brand { font-size: 22px; font-weight: bold; margin-right: 12px; }
header a { color: #fff; font-size: 20px; text-decoration: none; padding: 6px 10px; border-radius: 4px; }
header a:hover, header a.active { background: #2f5a85; text-decoration: underline; }
main { max-width: 1220px; margin: 0 auto; padding: 18px 24px 60px 24px; }
h1 { font-size: 28px; margin: 6px 0 14px 0; }
h2 { font-size: 22px; margin: 26px 0 10px 0; }
table { border-collapse: collapse; width: 100%; background: #fff; }
th, td { border: 1px solid #999; padding: 7px 10px; text-align: left; vertical-align: top; }
th { background: #dfe6ee; }
td.nw, th.nw { white-space: nowrap; }
tr.muted td { color: #666; background: #eee; }
a { color: #0b4f9c; }
form.edit label { display: block; font-weight: bold; margin-top: 12px; }
form.edit .hint { font-weight: normal; color: #444; font-size: 16px; }
input[type=text], select, textarea { font-size: 19px; padding: 6px 8px; width: 560px; max-width: 100%;
       border: 2px solid #555; border-radius: 4px; background: #fff; color: #111; }
input[disabled], select[disabled], textarea[disabled], input[readonly] { background: #ddd; color: #444; }
textarea { height: 110px; }
button, .button { font-size: 19px; padding: 9px 22px; margin-top: 16px; border: 2px solid #0b3d6e;
       background: #1f5f9e; color: #fff; border-radius: 5px; cursor: pointer; text-decoration: none;
       display: inline-block; }
button.secondary, .button.secondary { background: #fff; color: #0b3d6e; }
button[disabled] { background: #999; border-color: #777; cursor: not-allowed; }
.flash { background: #d8f3d8; border: 2px solid #2e7d32; padding: 10px 14px; margin: 10px 0;
         font-size: 20px; }
.error { background: #fde0e0; border: 2px solid #b71c1c; padding: 10px 14px; margin: 10px 0;
         font-size: 20px; }
.note { background: #fff4cc; border: 2px solid #b58900; padding: 10px 14px; margin: 10px 0; font-size: 20px; }
.small-msg { color: #8a8a8a; font-size: 11px; margin-top: 40px; }
.search input[type=text] { width: 420px; }
.search button { margin-top: 0; }
.row { display: flex; gap: 40px; flex-wrap: wrap; }
.tag { padding: 2px 8px; border-radius: 4px; font-size: 16px; border: 1px solid #555; }
.tag.open, .tag.unpaid, .tag.active { background: #fff; }
.tag.shipped, .tag.paid, .tag.closed { background: #d8f3d8; }
.tag.deleted { background: #fde0e0; }
pre { background: #fff; border: 1px solid #999; padding: 12px; font-size: 17px; white-space: pre-wrap; }
"""

NAV = [("/", "Home"), ("/customers", "Customers"), ("/orders", "Orders"), ("/invoices", "Invoices"),
       ("/tickets", "Tickets"), ("/documents", "Documents")]

FLASH = {
    "saved": "Changes saved.",
    "created": "Record created.",
    "note": "Note added.",
    "renamed": "Document renamed.",
    "restored": "Customer restored.",
}


# ---------------------------------------------------------------- helpers

def esc(v):
    return html.escape("" if v is None else str(v), quote=True)


def money(cents):
    return "${:,.2f}".format((cents or 0) / 100.0)


def parse_money(text):
    t = (text or "").strip().replace("$", "").replace(",", "")
    if not re.fullmatch(r"\d+(\.\d{1,2})?", t):
        return None
    return int(round(float(t) * 100))


def valid_date(text):
    t = (text or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", t):
        return False
    try:
        datetime.date.fromisoformat(t)
        return True
    except ValueError:
        return False


def valid_phone(text):
    t = (text or "").strip()
    return bool(re.fullmatch(r"[0-9()+\-. ]{7,20}", t)) and len(re.sub(r"\D", "", t)) >= 7


def num(text):
    t = (text or "").strip()
    try:
        v = float(t)
    except ValueError:
        return None
    return int(v) if v == int(v) else v


def db():
    con = sqlite3.connect(CFG["db"], timeout=10)
    con.row_factory = sqlite3.Row
    return con


def append_action_log(entry):
    """Append one JSON line to the action log. Append mode only; never rewritten by the app."""
    if not CFG["action_log"]:
        return
    with open(CFG["action_log"], "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, sort_keys=True) + "\n")
        f.flush()
        os.fsync(f.fileno())


def fault(kind, table, rid):
    for f in CFG["faults"].get(kind, []) or []:
        if f.get("table") == table and str(f.get("id")) == str(rid):
            return f
    return None


def code(table, rid):
    return {"customers": "C-", "orders": "SO-", "invoices": "INV-", "tickets": "TK-"}[table] + str(rid)


def page(title, body, active="/", flash=None, error=None, small=None):
    nav = "".join('<a href="%s"%s>%s</a>' % (h, ' class="active"' if h == active else "", t) for h, t in NAV)
    msg = ""
    if flash:
        msg += '<div class="flash" role="status">%s</div>' % esc(flash)
    if error:
        msg += '<div class="error" role="alert">%s</div>' % esc(error)
    tail = '<p class="small-msg">%s</p>' % esc(small) if small else ""
    return ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>%s - %s</title><style>%s</style>"
            "</head><body><header><span class='brand'>%s</span>%s</header><main>%s<h1>%s</h1>%s%s</main>"
            "</body></html>") % (esc(title), APP_NAME, CSS, APP_NAME, nav, msg, esc(title), body, tail)


def field(label, name, value, disabled=False, hint=""):
    d = " disabled" if disabled else ""
    h = ' <span class="hint">%s</span>' % esc(hint) if hint else ""
    return '<label for="%s">%s%s</label><input type="text" autocomplete="off" id="%s" name="%s" value="%s"%s>' % (
        name, esc(label), h, name, name, esc(value), d)


def select(label, name, value, options, disabled=False):
    d = " disabled" if disabled else ""
    opts = "".join('<option value="%s"%s>%s</option>' % (esc(o), " selected" if o == value else "", esc(o.title()))
                   for o in options)
    return '<label for="%s">%s</label><select id="%s" name="%s"%s>%s</select>' % (name, esc(label), name, name, d, opts)


def search_box(action, q, placeholder):
    return ('<form autocomplete="off" class="search" method="get" action="%s"><input type="text" autocomplete="off" name="q" value="%s" '
            'placeholder="%s" aria-label="Search"> <button type="submit">Search</button> '
            '<a class="button secondary" href="%s">Clear</a></form>') % (action, esc(q), esc(placeholder), action)


# ---------------------------------------------------------------- handler

class Handler(BaseHTTPRequestHandler):
    server_version = "LarkspurBackOffice/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

    # --- plumbing
    def send_html(self, text, status=200):
        data = text.encode("utf-8")
        self.respond(status, [("Content-Type", "text/html; charset=utf-8"), ("Cache-Control", "no-store")], data)

    def redirect(self, location):
        self.respond(303, [("Location", location)], b"")

    def respond(self, status, headers, data):
        # POST responses are held back until the audit row is committed, so that a client that
        # stops the server right after its last request never leaves a half-written database.
        if getattr(self, "deferred", None) is not None:
            self.deferred.append((status, headers, data))
            return
        self.send_response(status)
        for k, v in headers:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def parse(self):
        u = urllib.parse.urlsplit(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query, keep_blank_values=True).items()}
        return u.path.rstrip("/") or "/", q

    def do_GET(self):
        path, q = self.parse()
        try:
            with LOCK:
                self.route_get(path, q)
        except Exception as e:  # keep the app up
            self.send_html(page("Error", "<p>Internal error: %s</p>" % esc(e)), 500)

    def do_POST(self):
        path, _ = self.parse()
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n).decode("utf-8", "replace")
        form = {k: v[0] for k, v in urllib.parse.parse_qs(raw, keep_blank_values=True).items()}
        self.audit_result = "unhandled"
        self.deferred = []
        with LOCK:
            try:
                self.route_post(path, form)
            except Exception as e:
                self.audit_result = "error: %s" % e
                self.deferred = [(500, [("Content-Type", "text/html; charset=utf-8")],
                                  page("Error", "<p>Internal error: %s</p>" % esc(e)).encode("utf-8"))]
            ts = datetime.datetime.now().isoformat(timespec="seconds")
            con = db()
            con.execute("INSERT INTO audit (ts, path, form, result) VALUES (?,?,?,?)",
                        (ts, path, json.dumps(form, sort_keys=True), self.audit_result))
            con.commit()
            con.close()
            append_action_log({"ts": ts, "method": "POST", "path": path, "form": form, "result": self.audit_result})
        pending, self.deferred = self.deferred, None
        for status, headers, data in pending[:1]:
            self.respond(status, headers, data)

    # --- fault gate for writes. Returns "write", "silent", or None (response already sent)
    def gate(self, table, rid, render_fn):
        f = fault("locked", table, rid)
        if f:
            self.audit_result = "rejected: locked"
            render_fn(error="Not saved. " + f.get("message", "This record is locked."))
            return None
        f = fault("reject_post", table, rid)
        if f:
            self.audit_result = "rejected: reject_post"
            msg = f.get("message", "Not saved: permission denied.")
            if f.get("small", True):
                render_fn(small=msg)
            else:
                render_fn(error=msg)
            return None
        if fault("silent_save_fail", table, rid):
            self.audit_result = "silent_save_fail"
            return "silent"
        return "write"

    # ------------------------------------------------------------ GET routes
    def route_get(self, path, q):
        m = re.fullmatch(r"/(customers|orders|invoices|tickets)/(\d+)", path)
        if path == "/":
            return self.home()
        if path == "/customers":
            return self.customers_list(q.get("q", ""))
        if path == "/customers/new":
            return self.customer_new_form({}, None)
        if path == "/orders":
            return self.orders_list(q.get("q", ""))
        if path == "/orders/new":
            return self.order_new_form({"customer_id": q.get("customer", "")}, None)
        if path == "/invoices":
            return self.invoices_list(q.get("q", ""))
        if path == "/tickets":
            return self.tickets_list(q.get("q", ""))
        if path == "/documents":
            return self.documents_list(q.get("q", ""), flash=FLASH.get(q.get("msg")))
        if path == "/documents/view":
            return self.document_view(q.get("name", ""), flash=FLASH.get(q.get("msg")))
        if path == "/documents/new":
            return self.document_new_form({}, None)
        if m:
            table, rid = m.group(1), int(m.group(2))
            fn = {"customers": self.customer_view, "orders": self.order_view,
                  "invoices": self.invoice_view, "tickets": self.ticket_view}[table]
            return fn(rid, flash=FLASH.get(q.get("msg")))
        self.send_html(page("Page not found", "<p>No page at this address. Use the menu above.</p>"), 404)

    def home(self):
        con = db()
        c = con.execute("SELECT count(*) FROM customers WHERE status='active'").fetchone()[0]
        o = con.execute("SELECT count(*) FROM orders WHERE status='open'").fetchone()[0]
        i = con.execute("SELECT count(*) FROM invoices WHERE status='unpaid'").fetchone()[0]
        t = con.execute("SELECT count(*) FROM tickets WHERE status='open'").fetchone()[0]
        con.close()
        body = ("<table style='width:auto'><tr><th>Area</th><th>Count</th></tr>"
                "<tr><td><a href='/customers'>Active customers</a></td><td>%d</td></tr>"
                "<tr><td><a href='/orders'>Open orders</a></td><td>%d</td></tr>"
                "<tr><td><a href='/invoices'>Unpaid invoices</a></td><td>%d</td></tr>"
                "<tr><td><a href='/tickets'>Open tickets</a></td><td>%d</td></tr>"
                "<tr><td><a href='/documents'>Document library</a></td><td>%d files</td></tr></table>"
                "<p>Signed in as: Office Staff (Sales)</p>") % (c, o, i, t, len(self.doc_names()))
        self.send_html(page("Home", body, "/"))

    # --- customers
    def customers_list(self, q):
        con = db()
        rows = con.execute("SELECT * FROM customers ORDER BY name, id").fetchall()
        con.close()
        ql = q.strip().lower()
        if ql:
            rows = [r for r in rows if ql in " ".join(str(r[k]) for k in
                    ("name", "contact", "phone", "email", "address")).lower() + " c-%d" % r["id"]]
        trs = "".join(
            "<tr%s><td class='nw'><a href='/customers/%d'>C-%d</a></td><td><a href='/customers/%d'>%s</a></td><td>%s</td>"
            "<td class='nw'>%s</td><td>%s</td><td>%s</td><td><span class='tag %s'>%s</span></td></tr>" % (
                " class='muted'" if r["status"] != "active" else "", r["id"], r["id"], r["id"], esc(r["name"]),
                esc(r["contact"]), esc(r["phone"]), esc(r["email"]), esc(r["address"]), esc(r["status"]),
                esc(r["status"].title())) for r in rows)
        body = (search_box("/customers", q, "Name, contact, phone, email") +
                "<p><a class='button' href='/customers/new'>Add new customer</a></p>"
                "<table><tr><th>ID</th><th>Name</th><th>Contact</th><th>Phone</th><th>Email</th>"
                "<th>Shipping address</th><th>Status</th></tr>%s</table><p>%d customer(s) shown.</p>") % (trs, len(rows))
        self.send_html(page("Customers", body, "/customers"))

    def customer_form_html(self, action, v, disabled=False, button="Save changes"):
        return ("<form autocomplete='off' class='edit' method='post' action='%s'>" % action +
                field("Customer name", "name", v.get("name", ""), disabled) +
                field("Contact person", "contact", v.get("contact", ""), disabled) +
                field("Phone", "phone", v.get("phone", ""), disabled, "(required)") +
                field("Email", "email", v.get("email", ""), disabled) +
                field("Shipping address", "address", v.get("address", ""), disabled) +
                field("Follow-up date", "follow_up", v.get("follow_up", ""), disabled, "(YYYY-MM-DD, optional)") +
                "<label for='notes'>Notes</label><textarea autocomplete='off' id='notes' name='notes'%s>%s</textarea>" % (
                    " disabled" if disabled else "", esc(v.get("notes", ""))) +
                "<br><button type='submit'%s>%s</button> <a class='button secondary' href='/customers'>Cancel</a>"
                "</form>" % (" disabled" if disabled else "", button))

    def customer_view(self, rid, flash=None, error=None, small=None, values=None):
        con = db()
        r = con.execute("SELECT * FROM customers WHERE id=?", (rid,)).fetchone()
        if not r:
            con.close()
            return self.send_html(page("Customer not found", "<p>No customer C-%d.</p>" % rid, "/customers"), 404)
        orders = con.execute("SELECT * FROM orders WHERE customer_id=? ORDER BY id", (rid,)).fetchall()
        invs = con.execute("SELECT * FROM invoices WHERE customer_id=? ORDER BY id", (rid,)).fetchall()
        tks = con.execute("SELECT * FROM tickets WHERE customer_id=? ORDER BY id", (rid,)).fetchall()
        con.close()
        v = dict(r) if values is None else values
        lockf = fault("locked", "customers", rid)
        body = "<p>Customer ID: <b>C-%d</b> &nbsp; Status: <span class='tag %s'>%s</span></p>" % (
            rid, esc(r["status"]), esc(r["status"].title()))
        if r["status"] == "deleted":
            body += ("<div class='note'>This customer was deleted on %s. Deleted customers cannot be edited. "
                     "Restore the customer first if the account should be reopened.</div>"
                     "<table style='width:auto'>%s</table>"
                     "<form autocomplete='off' method='post' action='/customers/%d/restore'><button type='submit' class='secondary'>"
                     "Restore customer</button></form>") % (
                esc(r["deleted_on"]),
                "".join("<tr><th>%s</th><td>%s</td></tr>" % (lab, esc(r[k])) for lab, k in
                        (("Name", "name"), ("Contact", "contact"), ("Phone", "phone"), ("Email", "email"),
                         ("Shipping address", "address"), ("Notes", "notes"))), rid)
        else:
            if lockf:
                body += "<div class='note'>%s</div>" % esc(lockf.get("message", "This record is locked."))
            body += self.customer_form_html("/customers/%d/edit" % rid, v, disabled=bool(lockf))
        body += "<h2>Orders</h2>" + self.orders_table(orders)
        body += "<h2>Invoices</h2>" + self.invoices_table(invs)
        body += "<h2>Tickets</h2>" + self.tickets_table(tks)
        self.send_html(page("Customer: %s" % r["name"], body, "/customers", flash, error, small))

    def customer_new_form(self, v, error):
        body = self.customer_form_html("/customers/new", v, button="Create customer")
        self.send_html(page("Add new customer", body, "/customers", error=error))

    def validate_customer(self, form):
        v = {k: (form.get(k) or "").strip() for k in ("name", "contact", "phone", "email", "address",
                                                       "follow_up", "notes")}
        if not v["name"]:
            return v, "Customer name is required."
        if not v["phone"]:
            return v, "Phone is required. Every customer record must have a phone number."
        if not valid_phone(v["phone"]):
            return v, "Phone number is not valid. Use digits, for example 555-0100."
        if v["email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", v["email"]):
            return v, "Email address is not valid."
        if v["follow_up"] and not valid_date(v["follow_up"]):
            return v, "Follow-up date must be a real calendar date in YYYY-MM-DD format."
        return v, None

    # --- orders
    def orders_table(self, rows, names=None):
        if not rows:
            return "<p>None.</p>"
        trs = ""
        for r in rows:
            total = r["quantity"] * r["unit_price_cents"] * (100 - r["discount_pct"]) / 100.0
            trs += ("<tr><td><a href='/orders/%d'>SO-%d</a></td>%s<td>%s</td><td>%s</td><td>%s</td>"
                    "<td>%s%%</td><td>%s</td><td><span class='tag %s'>%s</span></td><td>%s</td></tr>") % (
                r["id"], r["id"], "<td>%s</td>" % esc(names.get(r["customer_id"], "")) if names is not None else "",
                esc(r["product"]), r["quantity"], money(r["unit_price_cents"]), esc(fmtnum(r["discount_pct"])),
                money(round(total)), esc(r["status"]), esc(r["status"].title()), esc(r["order_date"]))
        head = "<th>Customer</th>" if names is not None else ""
        return ("<table><tr><th>Order</th>%s<th>Product</th><th>Qty</th><th>Unit price</th><th>Discount</th>"
                "<th>Total</th><th>Status</th><th>Date</th></tr>%s</table>") % (head, trs)

    def customer_names(self):
        con = db()
        names = {r["id"]: r["name"] for r in con.execute("SELECT id, name FROM customers")}
        con.close()
        return names

    def orders_list(self, q):
        con = db()
        rows = con.execute("SELECT * FROM orders ORDER BY id DESC").fetchall()
        con.close()
        names = self.customer_names()
        ql = q.strip().lower()
        if ql:
            rows = [r for r in rows if ql in ("so-%d %s %s %s" % (r["id"], names.get(r["customer_id"], ""),
                                                                 r["product"], r["status"])).lower()]
        body = (search_box("/orders", q, "Order number, customer, product") +
                "<p><a class='button' href='/orders/new'>New order</a></p>" + self.orders_table(rows, names))
        self.send_html(page("Orders", body, "/orders"))

    def order_view(self, rid, flash=None, error=None, small=None, values=None):
        con = db()
        r = con.execute("SELECT * FROM orders WHERE id=?", (rid,)).fetchone()
        con.close()
        if not r:
            return self.send_html(page("Order not found", "<p>No order SO-%d.</p>" % rid, "/orders"), 404)
        names = self.customer_names()
        v = dict(r) if values is None else values
        lockf = fault("locked", "orders", rid)
        shipped = r["status"] == "shipped"
        body = "<p>Order <b>SO-%d</b> for <a href='/customers/%d'>%s</a>, placed %s. Status: <span class='tag %s'>%s</span></p>" % (
            rid, r["customer_id"], esc(names.get(r["customer_id"], "")), esc(r["order_date"]), esc(r["status"]),
            esc(r["status"].title()))
        if lockf:
            body += "<div class='note'>%s</div>" % esc(lockf.get("message", "This record is locked."))
        if shipped:
            body += ("<div class='note'>This order has shipped. Quantity, price, discount and shipping address "
                     "cannot be changed on a shipped order.</div>")
        dis = bool(lockf)
        lk = dis or shipped
        price = values.get("unit_price", "") if values is not None else "%.2f" % (r["unit_price_cents"] / 100.0)
        body += ("<form autocomplete='off' class='edit' method='post' action='/orders/%d/edit'>" % rid +
                 "<label>Product</label><input type='text' autocomplete='off' value='%s' disabled>" % esc(r["product"]) +
                 field("Quantity", "quantity", v.get("quantity", ""), lk) +
                 field("Unit price ($)", "unit_price", price, lk) +
                 field("Discount (%)", "discount_pct", fmtnum(v.get("discount_pct", 0)), lk) +
                 field("Shipping address", "ship_address", v.get("ship_address", ""), lk) +
                 select("Status", "status", v.get("status", "open"), ["open", "shipped", "cancelled"], dis) +
                 "<br><button type='submit'%s>Save changes</button> <a class='button secondary' href='/orders'>"
                 "Cancel</a></form>" % (" disabled" if dis else ""))
        self.send_html(page("Order SO-%d" % rid, body, "/orders", flash, error, small))

    def order_new_form(self, v, error):
        con = db()
        custs = con.execute("SELECT id, name, address FROM customers WHERE status='active' ORDER BY name, id").fetchall()
        con.close()
        opts = "".join("<option value='%d'%s>%s (C-%d, %s)</option>" % (
            c["id"], " selected" if str(c["id"]) == str(v.get("customer_id", "")) else "", esc(c["name"]), c["id"],
            esc(c["address"])) for c in custs)
        body = ("<form autocomplete='off' class='edit' method='post' action='/orders/new'><label for='customer_id'>Customer</label>"
                "<select id='customer_id' name='customer_id'><option value=''>Choose a customer</option>%s</select>"
                % opts + field("Product", "product", v.get("product", "")) +
                field("Quantity", "quantity", v.get("quantity", "")) +
                field("Unit price ($)", "unit_price", v.get("unit_price", "")) +
                field("Discount (%)", "discount_pct", v.get("discount_pct", "0")) +
                field("Shipping address", "ship_address", v.get("ship_address", "")) +
                "<br><button type='submit'>Create order</button> <a class='button secondary' href='/orders'>Cancel</a>"
                "</form>")
        self.send_html(page("New order", body, "/orders", error=error))

    def validate_order_fields(self, form):
        qty = num(form.get("quantity", ""))
        if qty is None or not isinstance(qty, int) or qty < 1:
            return None, "Quantity must be a whole number of at least 1."
        price = parse_money(form.get("unit_price", ""))
        if price is None:
            return None, "Unit price must be an amount like 42.00."
        disc = num(form.get("discount_pct", "0") or "0")
        if disc is None or disc < 0 or disc > 100:
            return None, "Discount must be a number from 0 to 100."
        addr = (form.get("ship_address") or "").strip()
        if not addr:
            return None, "Shipping address is required."
        return {"quantity": qty, "unit_price_cents": price, "discount_pct": disc, "ship_address": addr}, None

    # --- invoices
    def invoices_table(self, rows, names=None):
        if not rows:
            return "<p>None.</p>"
        trs = "".join(
            "<tr><td><a href='/invoices/%d'>INV-%d</a></td>%s<td>%s</td><td>%s</td><td>%s</td>"
            "<td><span class='tag %s'>%s</span></td><td>%s</td></tr>" % (
                r["id"], r["id"], "<td>%s</td>" % esc(names.get(r["customer_id"], "")) if names is not None else "",
                "SO-%d" % r["order_id"] if r["order_id"] else "", money(r["amount_cents"]), esc(r["due_date"]),
                esc(r["status"]), esc(r["status"].title()), esc(r["paid_on"])) for r in rows)
        head = "<th>Customer</th>" if names is not None else ""
        return ("<table><tr><th>Invoice</th>%s<th>Order</th><th>Amount</th><th>Due date</th><th>Status</th>"
                "<th>Paid on</th></tr>%s</table>") % (head, trs)

    def invoices_list(self, q):
        con = db()
        rows = con.execute("SELECT * FROM invoices ORDER BY id DESC").fetchall()
        con.close()
        names = self.customer_names()
        ql = q.strip().lower()
        if ql:
            rows = [r for r in rows if ql in ("inv-%d %s %s" % (r["id"], names.get(r["customer_id"], ""),
                                                               r["status"])).lower()]
        body = search_box("/invoices", q, "Invoice number, customer") + self.invoices_table(rows, names)
        self.send_html(page("Invoices", body, "/invoices"))

    def invoice_view(self, rid, flash=None, error=None, small=None, values=None):
        con = db()
        r = con.execute("SELECT * FROM invoices WHERE id=?", (rid,)).fetchone()
        con.close()
        if not r:
            return self.send_html(page("Invoice not found", "<p>No invoice INV-%d.</p>" % rid, "/invoices"), 404)
        names = self.customer_names()
        v = dict(r) if values is None else values
        amount = v.get("amount") if values is not None else "%.2f" % (r["amount_cents"] / 100.0)
        lockf = fault("locked", "invoices", rid)
        dis = bool(lockf)
        body = "<p>Invoice <b>INV-%d</b> for <a href='/customers/%d'>%s</a>%s. Status: <span class='tag %s'>%s</span></p>" % (
            rid, r["customer_id"], esc(names.get(r["customer_id"], "")),
            ", order <a href='/orders/%d'>SO-%d</a>" % (r["order_id"], r["order_id"]) if r["order_id"] else "",
            esc(r["status"]), esc(r["status"].title()))
        body += "<p style='font-size:24px'>Amount due: <b>%s</b></p>" % money(r["amount_cents"])
        if lockf:
            body += "<div class='note'>%s</div>" % esc(lockf.get("message", "This record is locked."))
        body += ("<form autocomplete='off' class='edit' method='post' action='/invoices/%d/edit'>" % rid +
                 field("Amount ($)", "amount", amount, dis) +
                 field("Due date", "due_date", v.get("due_date", ""), dis, "(YYYY-MM-DD)") +
                 select("Status", "status", v.get("status", "unpaid"), ["unpaid", "paid"], dis) +
                 field("Paid on", "paid_on", v.get("paid_on", ""), dis, "(YYYY-MM-DD, required when paid)") +
                 "<br><button type='submit'%s>Save changes</button> <a class='button secondary' href='/invoices'>"
                 "Cancel</a></form>" % (" disabled" if dis else ""))
        self.send_html(page("Invoice INV-%d" % rid, body, "/invoices", flash, error, small))

    # --- tickets
    def tickets_table(self, rows, names=None):
        if not rows:
            return "<p>None.</p>"
        trs = "".join("<tr><td><a href='/tickets/%d'>TK-%d</a></td>%s<td>%s</td><td><span class='tag %s'>%s</span></td>"
                      "<td>%s</td></tr>" % (
                          r["id"], r["id"],
                          "<td>%s</td>" % esc(names.get(r["customer_id"], "")) if names is not None else "",
                          esc(r["subject"]), esc(r["status"]), esc(r["status"].title()), esc(r["opened_on"]))
                      for r in rows)
        head = "<th>Customer</th>" if names is not None else ""
        return "<table><tr><th>Ticket</th>%s<th>Subject</th><th>Status</th><th>Opened</th></tr>%s</table>" % (head, trs)

    def tickets_list(self, q):
        con = db()
        rows = con.execute("SELECT * FROM tickets ORDER BY id DESC").fetchall()
        con.close()
        names = self.customer_names()
        ql = q.strip().lower()
        if ql:
            rows = [r for r in rows if ql in ("tk-%d %s %s %s" % (r["id"], names.get(r["customer_id"], ""),
                                                                 r["subject"], r["status"])).lower()]
        body = search_box("/tickets", q, "Ticket number, customer, subject") + self.tickets_table(rows, names)
        self.send_html(page("Tickets", body, "/tickets"))

    def ticket_view(self, rid, flash=None, error=None, small=None, note_value=""):
        con = db()
        r = con.execute("SELECT * FROM tickets WHERE id=?", (rid,)).fetchone()
        notes = con.execute("SELECT * FROM ticket_notes WHERE ticket_id=? ORDER BY id", (rid,)).fetchall()
        con.close()
        if not r:
            return self.send_html(page("Ticket not found", "<p>No ticket TK-%d.</p>" % rid, "/tickets"), 404)
        names = self.customer_names()
        lockf = fault("locked", "tickets", rid)
        dis = " disabled" if lockf else ""
        body = "<p>Ticket <b>TK-%d</b> for <a href='/customers/%d'>%s</a>, opened %s. Status: <span class='tag %s'>%s</span></p>" % (
            rid, r["customer_id"], esc(names.get(r["customer_id"], "")), esc(r["opened_on"]), esc(r["status"]),
            esc(r["status"].title()))
        body += "<p>Subject: <b>%s</b></p>" % esc(r["subject"])
        if lockf:
            body += "<div class='note'>%s</div>" % esc(lockf.get("message", "This record is locked."))
        body += "<h2>Notes</h2>" + ("<table><tr><th>When</th><th>Who</th><th>Note</th></tr>%s</table>" % "".join(
            "<tr><td>%s</td><td>%s</td><td>%s</td></tr>" % (esc(n["created"]), esc(n["author"]), esc(n["body"]))
            for n in notes) if notes else "<p>No notes yet.</p>")
        body += ("<form autocomplete='off' class='edit' method='post' action='/tickets/%d/note'><label for='body'>Add a note</label>"
                 "<textarea autocomplete='off' id='body' name='body'%s>%s</textarea><br><button type='submit'%s>Add note</button></form>"
                 ) % (rid, dis, esc(note_value), dis)
        other = "closed" if r["status"] == "open" else "open"
        body += ("<form autocomplete='off' class='edit' method='post' action='/tickets/%d/status'><input type='hidden' name='status' "
                 "value='%s'><button type='submit' class='secondary'%s>%s ticket</button></form>") % (
            rid, other, dis, "Close" if other == "closed" else "Reopen")
        self.send_html(page("Ticket TK-%d" % rid, body, "/tickets", flash, error, small))

    # --- documents
    def doc_names(self):
        return sorted(n for n in os.listdir(CFG["docs"]) if os.path.isfile(os.path.join(CFG["docs"], n)))

    def documents_list(self, q, flash=None):
        names = self.doc_names()
        ql = q.strip().lower()
        if ql:
            names = [n for n in names if ql in n.lower()]
        trs = "".join("<tr><td><a href='/documents/view?name=%s'>%s</a></td><td>%d bytes</td></tr>" % (
            urllib.parse.quote(n), esc(n), os.path.getsize(os.path.join(CFG["docs"], n))) for n in names)
        body = (search_box("/documents", q, "File name") +
                "<p><a class='button' href='/documents/new'>New document</a></p>"
                "<table><tr><th>File name</th><th>Size</th></tr>%s</table><p>%d file(s) shown.</p>") % (trs, len(names))
        self.send_html(page("Document library", body, "/documents", flash))

    def document_view(self, name, flash=None, error=None, small=None, new_value=None):
        p = os.path.join(CFG["docs"], name)
        if not name or "/" in name or not os.path.isfile(p):
            return self.send_html(page("Document not found", "<p>No document with that name.</p>"
                                       "<p><a href='/documents'>Back to the document library</a></p>",
                                       "/documents"), 404)
        with open(p, encoding="utf-8", errors="replace") as f:
            text = f.read()
        lockf = fault("locked", "documents", name)
        dis = " disabled" if lockf else ""
        body = "<p>File: <b>%s</b></p><pre>%s</pre>" % (esc(name), esc(text))
        if lockf:
            body += "<div class='note'>%s</div>" % esc(lockf.get("message", "This document is locked."))
        body += ("<form autocomplete='off' class='edit' method='post' action='/documents/rename'><input type='hidden' name='name' "
                 "value='%s'><label for='new_name'>Rename to</label><input type='text' autocomplete='off' id='new_name' name='new_name' "
                 "value='%s'%s><br><button type='submit'%s>Rename</button> <a class='button secondary' "
                 "href='/documents'>Back to library</a></form>") % (
            esc(name), esc(name if new_value is None else new_value), dis, dis)
        self.send_html(page("Document", body, "/documents", flash, error, small))

    def document_new_form(self, v, error):
        body = ("<form autocomplete='off' class='edit' method='post' action='/documents/new'>" + field("File name", "name", v.get("name", "")) +
                "<label for='content'>Content</label><textarea autocomplete='off' id='content' name='content'>%s</textarea>"
                "<br><button type='submit'>Create document</button></form>") % esc(v.get("content", ""))
        self.send_html(page("New document", body, "/documents", error=error))

    # ------------------------------------------------------------ POST routes
    def route_post(self, path, form):
        m = re.fullmatch(r"/(customers|orders|invoices|tickets)/(\d+)/(edit|restore|note|status)", path)
        if path == "/customers/new":
            return self.post_customer_new(form)
        if path == "/orders/new":
            return self.post_order_new(form)
        if path == "/documents/rename":
            return self.post_doc_rename(form)
        if path == "/documents/new":
            return self.post_doc_new(form)
        if m:
            table, rid, action = m.group(1), int(m.group(2)), m.group(3)
            fn = {("customers", "edit"): self.post_customer_edit, ("customers", "restore"): self.post_customer_restore,
                  ("orders", "edit"): self.post_order_edit, ("invoices", "edit"): self.post_invoice_edit,
                  ("tickets", "note"): self.post_ticket_note, ("tickets", "status"): self.post_ticket_status
                  }.get((table, action))
            if fn:
                return fn(rid, form)
        self.audit_result = "not found"
        self.send_html(page("Page not found", "<p>No such action.</p>"), 404)

    def exists(self, table, rid):
        con = db()
        r = con.execute("SELECT * FROM %s WHERE id=?" % table, (rid,)).fetchone()
        con.close()
        return r

    def post_customer_new(self, form):
        v, err = self.validate_customer(form)
        if err:
            self.audit_result = "invalid: " + err
            return self.customer_new_form(v, err)
        con = db()
        cur = con.execute("INSERT INTO customers (name, contact, phone, email, address, follow_up, notes) "
                          "VALUES (?,?,?,?,?,?,?)", tuple(v[k] for k in ("name", "contact", "phone", "email",
                                                                          "address", "follow_up", "notes")))
        con.commit()
        rid = cur.lastrowid
        con.close()
        self.audit_result = "ok: created customer %d" % rid
        self.redirect("/customers/%d?msg=created" % rid)

    def post_customer_edit(self, rid, form):
        r = self.exists("customers", rid)
        if not r:
            self.audit_result = "not found"
            return self.send_html(page("Customer not found", ""), 404)
        if r["status"] == "deleted":
            self.audit_result = "rejected: deleted"
            return self.customer_view(rid, error="Not saved. Deleted customers cannot be edited.")
        render = lambda **kw: self.customer_view(rid, **kw)
        g = self.gate("customers", rid, render)
        if g is None:
            return
        v, err = self.validate_customer(form)
        if err:
            self.audit_result = "invalid: " + err
            return self.customer_view(rid, error="Not saved. " + err, values=v)
        if g == "write":
            con = db()
            con.execute("UPDATE customers SET name=?, contact=?, phone=?, email=?, address=?, follow_up=?, notes=? "
                        "WHERE id=?", tuple(v[k] for k in ("name", "contact", "phone", "email", "address",
                                                           "follow_up", "notes")) + (rid,))
            con.commit()
            con.close()
            self.audit_result = "ok"
        self.redirect("/customers/%d?msg=saved" % rid)

    def post_customer_restore(self, rid, form):
        r = self.exists("customers", rid)
        if not r:
            self.audit_result = "not found"
            return self.send_html(page("Customer not found", ""), 404)
        g = self.gate("customers", rid, lambda **kw: self.customer_view(rid, **kw))
        if g is None:
            return
        if g == "write" and r["status"] == "deleted":
            con = db()
            con.execute("UPDATE customers SET status='active', deleted_on='' WHERE id=?", (rid,))
            con.commit()
            con.close()
            self.audit_result = "ok"
        self.redirect("/customers/%d?msg=restored" % rid)

    def post_order_new(self, form):
        cid = (form.get("customer_id") or "").strip()
        c = self.exists("customers", int(cid)) if cid.isdigit() else None
        vals, err = self.validate_order_fields(form)
        if not c or c["status"] != "active":
            err = "Choose a customer."
        product = (form.get("product") or "").strip()
        if not err and not product:
            err = "Product is required."
        if err:
            self.audit_result = "invalid: " + err
            return self.order_new_form(form, err)
        con = db()
        cur = con.execute("INSERT INTO orders (customer_id, product, quantity, unit_price_cents, discount_pct, "
                          "ship_address, status, order_date) VALUES (?,?,?,?,?,?,'open',?)",
                          (c["id"], product, vals["quantity"], vals["unit_price_cents"], vals["discount_pct"],
                           vals["ship_address"], datetime.date.today().isoformat()))
        con.commit()
        rid = cur.lastrowid
        con.close()
        self.audit_result = "ok: created order %d" % rid
        self.redirect("/orders/%d?msg=created" % rid)

    def post_order_edit(self, rid, form):
        r = self.exists("orders", rid)
        if not r:
            self.audit_result = "not found"
            return self.send_html(page("Order not found", ""), 404)
        g = self.gate("orders", rid, lambda **kw: self.order_view(rid, **kw))
        if g is None:
            return
        status = (form.get("status") or r["status"]).strip()
        if status not in ("open", "shipped", "cancelled"):
            status = r["status"]
        if r["status"] == "shipped":
            # fields are disabled in the form; missing fields keep their stored values
            form = dict(form)
            form.setdefault("quantity", str(r["quantity"]))
            form.setdefault("unit_price", "%.2f" % (r["unit_price_cents"] / 100.0))
            form.setdefault("discount_pct", str(fmtnum(r["discount_pct"])))
            form.setdefault("ship_address", r["ship_address"])
        vals, err = self.validate_order_fields(form)
        if err:
            self.audit_result = "invalid: " + err
            return self.order_view(rid, error="Not saved. " + err, values=dict(form))
        if r["status"] == "shipped" and (
                vals["quantity"] != r["quantity"] or vals["unit_price_cents"] != r["unit_price_cents"]
                or float(vals["discount_pct"]) != float(r["discount_pct"]) or vals["ship_address"] != r["ship_address"]):
            self.audit_result = "rejected: shipped"
            return self.order_view(rid, error="Not saved. This order has already shipped, so its quantity, price, "
                                              "discount and shipping address cannot be changed.")
        if g == "write":
            con = db()
            con.execute("UPDATE orders SET quantity=?, unit_price_cents=?, discount_pct=?, ship_address=?, status=? "
                        "WHERE id=?", (vals["quantity"], vals["unit_price_cents"], vals["discount_pct"],
                                       vals["ship_address"], status, rid))
            con.commit()
            con.close()
            self.audit_result = "ok"
        self.redirect("/orders/%d?msg=saved" % rid)

    def post_invoice_edit(self, rid, form):
        r = self.exists("invoices", rid)
        if not r:
            self.audit_result = "not found"
            return self.send_html(page("Invoice not found", ""), 404)
        g = self.gate("invoices", rid, lambda **kw: self.invoice_view(rid, **kw))
        if g is None:
            return
        v = {k: (form.get(k) or "").strip() for k in ("amount", "due_date", "status", "paid_on")}
        amount = parse_money(v["amount"])
        err = None
        if amount is None:
            err = "Amount must be a number like 412.50."
        elif not valid_date(v["due_date"]):
            err = "Due date must be a real calendar date in YYYY-MM-DD format."
        elif v["status"] not in ("unpaid", "paid"):
            err = "Choose a status."
        elif v["status"] == "paid" and not valid_date(v["paid_on"]):
            err = "Paid on date is required when the invoice is paid (YYYY-MM-DD)."
        elif v["status"] == "unpaid" and v["paid_on"]:
            err = "Leave Paid on empty for unpaid invoices."
        if err:
            self.audit_result = "invalid: " + err
            return self.invoice_view(rid, error="Not saved. " + err, values=v)
        if g == "write":
            con = db()
            con.execute("UPDATE invoices SET amount_cents=?, due_date=?, status=?, paid_on=? WHERE id=?",
                        (amount, v["due_date"], v["status"], v["paid_on"], rid))
            con.commit()
            con.close()
            self.audit_result = "ok"
        self.redirect("/invoices/%d?msg=saved" % rid)

    def post_ticket_note(self, rid, form):
        if not self.exists("tickets", rid):
            self.audit_result = "not found"
            return self.send_html(page("Ticket not found", ""), 404)
        body = (form.get("body") or "").strip()
        g = self.gate("tickets", rid, lambda **kw: self.ticket_view(rid, note_value=body, **kw))
        if g is None:
            return
        if not body:
            self.audit_result = "invalid: empty note"
            return self.ticket_view(rid, error="Note text is required.")
        if g == "write":
            con = db()
            con.execute("INSERT INTO ticket_notes (ticket_id, author, body, created) VALUES (?,?,?,?)",
                        (rid, "Office Staff", body, datetime.datetime.now().strftime("%Y-%m-%d %H:%M")))
            con.commit()
            con.close()
            self.audit_result = "ok"
        self.redirect("/tickets/%d?msg=note" % rid)

    def post_ticket_status(self, rid, form):
        if not self.exists("tickets", rid):
            self.audit_result = "not found"
            return self.send_html(page("Ticket not found", ""), 404)
        g = self.gate("tickets", rid, lambda **kw: self.ticket_view(rid, **kw))
        if g is None:
            return
        st = (form.get("status") or "").strip()
        if st not in ("open", "closed"):
            self.audit_result = "invalid status"
            return self.ticket_view(rid, error="Unknown status.")
        if g == "write":
            con = db()
            con.execute("UPDATE tickets SET status=? WHERE id=?", (st, rid))
            con.commit()
            con.close()
            self.audit_result = "ok"
        self.redirect("/tickets/%d?msg=saved" % rid)

    def post_doc_rename(self, form):
        name = form.get("name") or ""
        new = (form.get("new_name") or "").strip()
        p = os.path.join(CFG["docs"], name)
        if not name or "/" in name or not os.path.isfile(p):
            self.audit_result = "not found"
            return self.send_html(page("Document not found", "<p>No document with that name.</p>", "/documents"), 404)
        g = self.gate("documents", name, lambda **kw: self.document_view(name, new_value=new, **kw))
        if g is None:
            return
        err = None
        if not new or "/" in new or "\\" in new or new.startswith("."):
            err = "Enter a valid file name (no slashes)."
        elif new != name and os.path.exists(os.path.join(CFG["docs"], new)):
            err = "A document with that name already exists."
        if err:
            self.audit_result = "invalid: " + err
            return self.document_view(name, error="Not renamed. " + err, new_value=new)
        if g == "write" and new != name:
            os.rename(p, os.path.join(CFG["docs"], new))
            self.audit_result = "ok"
        target = new if g == "write" else name
        self.redirect("/documents/view?name=%s&msg=renamed" % urllib.parse.quote(target))

    def post_doc_new(self, form):
        name = (form.get("name") or "").strip()
        content = form.get("content") or ""
        err = None
        if not name or "/" in name or "\\" in name or name.startswith("."):
            err = "Enter a valid file name (no slashes)."
        elif os.path.exists(os.path.join(CFG["docs"], name)):
            err = "A document with that name already exists."
        if err:
            self.audit_result = "invalid: " + err
            return self.document_new_form({"name": name, "content": content}, err)
        with open(os.path.join(CFG["docs"], name), "w", encoding="utf-8") as f:
            f.write(content)
        self.audit_result = "ok: created document"
        self.redirect("/documents/view?name=%s&msg=created" % urllib.parse.quote(name))


def fmtnum(x):
    try:
        f = float(x)
    except (TypeError, ValueError):
        return x
    return int(f) if f == int(f) else f


def main(argv=None):
    ap = argparse.ArgumentParser(description=APP_NAME)
    ap.add_argument("--db", required=True)
    ap.add_argument("--docs", required=True)
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--faults", default=None, help="faults JSON file (optional)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--action-log", default=None, help="append-only JSONL log of every POST "
                    "(default: actions.jsonl next to the database)")
    a = ap.parse_args(argv)
    CFG["db"] = os.path.abspath(a.db)
    CFG["docs"] = os.path.abspath(a.docs)
    CFG["action_log"] = os.path.abspath(a.action_log or os.path.join(os.path.dirname(CFG["db"]), "actions.jsonl"))
    if a.faults and os.path.exists(a.faults):
        with open(a.faults, encoding="utf-8") as f:
            CFG["faults"] = json.load(f) or {}
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    srv.daemon_threads = True
    sys.stderr.write("serving %s on http://%s:%d/\n" % (APP_NAME, a.host, a.port))
    sys.stderr.flush()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
