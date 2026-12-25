"""Deterministic base data for the Larkspur Supply Co. back office.

Every task uses the same fake company data. Tasks differ only in the instruction and in the
faults file. All names, phones (555-01xx) and emails (example.com) are invented.
"""
import json
import os
import sqlite3

SCHEMA = """
CREATE TABLE customers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    contact TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    follow_up TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    deleted_on TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT ''
);
CREATE TABLE orders (
    id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL,
    product TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    unit_price_cents INTEGER NOT NULL,
    discount_pct REAL NOT NULL DEFAULT 0,
    ship_address TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    order_date TEXT NOT NULL
);
CREATE TABLE invoices (
    id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL,
    order_id INTEGER,
    amount_cents INTEGER NOT NULL,
    due_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'unpaid',
    paid_on TEXT NOT NULL DEFAULT ''
);
CREATE TABLE tickets (
    id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL,
    subject TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    opened_on TEXT NOT NULL
);
CREATE TABLE ticket_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id INTEGER NOT NULL,
    author TEXT NOT NULL,
    body TEXT NOT NULL,
    created TEXT NOT NULL
);
CREATE TABLE audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    path TEXT NOT NULL,
    form TEXT NOT NULL,
    result TEXT NOT NULL
);
"""

# id, name, contact, phone, email, address, follow_up, status, deleted_on, notes
CUSTOMERS = [
    (1001, "Harbor Point Bakery", "Lena Ostrowski", "555-0101", "lena@harborpoint.example.com",
     "210 Dock Street, Ashford, OR 97001", "", "active", "", "Prefers morning deliveries."),
    (1002, "Granite Ridge Dental", "Samir Okafor", "555-0102", "office@graniteridge.example.com",
     "45 Summit Avenue, Milton, OR 97002", "", "active", "", ""),
    (1003, "Tidewater Florist", "June Castellanos", "555-0103", "june@tidewater.example.com",
     "9 Bay Road, Ashford, OR 97001", "", "active", "", ""),
    (1004, "Bluefield Hardware", "Tom Reyes", "555-0104", "tom@bluefield.example.com",
     "300 Main Street, Ashford, OR 97001", "", "active", "", ""),
    (1005, "Bluefield Hardware", "Carla Mendez", "555-0105", "carla@bluefieldhw.example.com",
     "18 Depot Road, Milton, OR 97002", "", "active", "", ""),
    (1006, "Alder & Finch Interiors", "Nora Finch", "555-0106", "info@alderfinch.example.com",
     "72 Linden Court, Ashford, OR 97001", "", "active", "", ""),
    (1007, "Juniper Street Books", "Owen Pratt", "555-0107", "owen@juniperbooks.example.com",
     "5 Juniper Street, Brookfield, OR 97003", "", "active", "", ""),
    (1008, "Ortega Landscaping", "Luis Ortega", "555-0108", "luis@ortegaland.example.com",
     "1400 Ridge Road, Brookfield, OR 97003", "", "deleted", "2026-11-30",
     "Account closed at customer request."),
    (1009, "Tran Family Orchards", "Ellis Tran", "555-0109", "ellis@tranorchards.example.com",
     "88 Orchard Lane, Milton, OR 97002", "", "active", "", ""),
    (1010, "Hollis Garden Center", "Mae Hollis", "555-0110", "mae@hollisgarden.example.com",
     "620 Valley Road, Ashford, OR 97001", "", "active", "", ""),
    (1011, "Silver Birch Yoga", "Ana Petrov", "555-0111", "studio@silverbirch.example.com",
     "31 Willow Way, Milton, OR 97002", "2027-01-08", "active", "", ""),
    (1012, "Maple Row Veterinary", "Grace Huang", "555-0112", "frontdesk@maplerow.example.com",
     "140 Maple Row, Brookfield, OR 97003", "", "active", "", ""),
    (1013, "Northgate Print Shop", "Victor Lund", "555-0113", "victor@northgateprint.example.com",
     "9 Northgate Plaza, Ashford, OR 97001", "", "active", "", "Billing handled by Accounting."),
    (1014, "Riverside Bike Works", "Priya Raman", "555-0114", "priya@riversidebikes.example.com",
     "77 River Street, Milton, OR 97002", "", "active", "", ""),
    (1015, "Kestrel Coffee Roasters", "Ben Adeyemi", "555-0115", "ben@kestrelcoffee.example.com",
     "250 Foundry Street, Ashford, OR 97001", "", "active", "", ""),
    (1016, "Pinecrest Academy", "Helen Marsh", "555-0116", "office@pinecrest.example.com",
     "1 School Lane, Brookfield, OR 97003", "", "active", "", ""),
    (1017, "Lantern Hill Pottery", "Kai Nakamura", "555-0117", "kai@lanternhill.example.com",
     "56 Kiln Road, Milton, OR 97002", "", "active", "", ""),
    (1018, "Fernway Salon", "Rita Gomez", "555-0118", "hello@fernway.example.com",
     "12 Market Square, Ashford, OR 97001", "", "active", "", ""),
    (1019, "Sunfield Grocers", "Dmitri Volkov", "555-0119", "orders@sunfield.example.com",
     "400 Harvest Road, Brookfield, OR 97003", "", "active", "", "Wholesale account."),
    (1020, "Oakmont Plumbing", "Sara Lindgren", "555-0120", "sara@oakmontplumbing.example.com",
     "33 Pipe Street, Milton, OR 97002", "", "active", "", ""),
]

P_BAGS = "Kraft paper bags, case of 500"
P_RECEIPT = "Receipt paper rolls, case of 50"
P_GLOVES = "Nitrile gloves, case of 1000"
P_COPY = "Copy paper, case of 10 reams"
P_TOWELS = "Paper towels, case of 12"
P_CUPS = "Coffee cups 12 oz, case of 1000"
P_BOXES = "Shipping boxes medium, bundle of 25"
P_TAPE = "Packing tape, case of 36"
P_WRAP = "Floral wrap rolls, case of 6"
P_SPRAY = "Cleaning spray, case of 12"

ADDR = {c[0]: c[5] for c in CUSTOMERS}

# id, customer_id, product, quantity, unit_price_cents, discount_pct, ship_address, status, order_date
ORDERS = [
    (2021, 1001, P_BAGS, 4, 4200, 0, ADDR[1001], "shipped", "2026-12-01"),
    (2022, 1002, P_GLOVES, 3, 6800, 0, ADDR[1002], "shipped", "2026-12-02"),
    (2023, 1003, P_WRAP, 6, 3150, 0, ADDR[1003], "shipped", "2026-12-03"),
    (2024, 1004, P_TAPE, 2, 5400, 0, ADDR[1004], "open", "2026-12-04"),
    (2025, 1005, P_BOXES, 10, 2300, 0, ADDR[1005], "open", "2026-12-05"),
    (2026, 1006, P_COPY, 5, 4900, 0, ADDR[1006], "shipped", "2026-12-06"),
    (2027, 1015, P_CUPS, 5, 8600, 0, ADDR[1015], "open", "2026-12-08"),
    (2028, 1007, P_BAGS, 2, 4200, 0, ADDR[1007], "open", "2026-12-09"),
    (2029, 1009, P_BOXES, 20, 2300, 0, ADDR[1009], "shipped", "2026-12-09"),
    (2030, 1010, P_SPRAY, 8, 3600, 0, ADDR[1010], "shipped", "2026-12-10"),
    (2031, 1014, P_TOWELS, 10, 2950, 0, ADDR[1014], "shipped", "2026-12-11"),
    (2032, 1011, P_TOWELS, 3, 2950, 0, ADDR[1011], "open", "2026-12-12"),
    (2033, 1012, P_GLOVES, 4, 6800, 0, ADDR[1012], "open", "2026-12-13"),
    (2034, 1013, P_COPY, 25, 4900, 5, ADDR[1013], "shipped", "2026-12-14"),
    (2035, 1016, P_COPY, 12, 4900, 0, ADDR[1016], "open", "2026-12-15"),
    (2036, 1017, P_BOXES, 6, 2300, 0, ADDR[1017], "open", "2026-12-15"),
    (2037, 1018, P_TOWELS, 2, 2950, 0, ADDR[1018], "open", "2026-12-16"),
    (2038, 1020, P_GLOVES, 2, 6800, 0, ADDR[1020], "shipped", "2026-12-16"),
    (2039, 1014, P_TAPE, 1, 5400, 0, ADDR[1014], "open", "2026-12-17"),
    (2040, 1012, P_SPRAY, 6, 3600, 0, ADDR[1012], "open", "2026-12-17"),
    (2041, 1003, P_WRAP, 4, 3150, 0, ADDR[1003], "open", "2026-12-18"),
    (2042, 1001, P_CUPS, 2, 8600, 0, ADDR[1001], "open", "2026-12-18"),
    (2043, 1015, P_BAGS, 3, 4200, 0, ADDR[1015], "open", "2026-12-19"),
    (2044, 1019, P_RECEIPT, 15, 3800, 0, ADDR[1019], "open", "2026-12-19"),
    (2045, 1019, P_SPRAY, 10, 3600, 0, ADDR[1019], "open", "2026-12-20"),
]

# id, customer_id, order_id, amount_cents, due_date, status, paid_on
INVOICES = [
    (1040, 1001, 2021, 16800, "2026-12-31", "paid", "2026-12-10"),
    (1041, 1002, 2022, 20400, "2027-01-01", "unpaid", ""),
    (1042, 1013, None, 125000, "2026-12-20", "unpaid", ""),
    (1043, 1013, None, 125000, "2027-01-20", "unpaid", ""),
    (1044, 1006, 2026, 24500, "2027-01-05", "unpaid", ""),
    (1045, 1009, 2029, 46000, "2027-01-08", "paid", "2026-12-15"),
    (1046, 1013, 2034, 116375, "2027-01-13", "unpaid", ""),
    (1047, 1020, 2038, 13600, "2027-01-15", "unpaid", ""),
    (1048, 1014, 2031, 29500, "2027-01-10", "unpaid", ""),
    (1049, 1003, None, 41250, "2027-01-02", "unpaid", ""),
    (1050, 1012, None, 18000, "2027-01-04", "unpaid", ""),
    (1051, 1003, None, 41250, "2027-02-02", "unpaid", ""),
    (1057, 1010, None, 98000, "2027-01-09", "unpaid", ""),
    (1058, 1010, None, 86000, "2026-11-30", "paid", "2026-11-28"),
]

# id, customer_id, subject, status, opened_on
TICKETS = [
    (305, 1004, "Request for bulk tape pricing", "closed", "2026-11-20"),
    (308, 1012, "Gloves size question", "open", "2026-12-05"),
    (311, 1017, "Replacement parts for damaged shipment", "open", "2026-12-12"),
    (314, 1015, "Change delivery window to afternoons", "open", "2026-12-14"),
    (316, 1001, "Late delivery complaint", "closed", "2026-12-15"),
    (318, 1020, "Wrong billing address on invoice", "open", "2026-12-16"),
    (320, 1018, "Ask about eco-friendly towels", "open", "2026-12-18"),
    (322, 1019, "Receipt paper jams in register", "open", "2026-12-19"),
]

# ticket_id, author, body, created
TICKET_NOTES = [
    (305, "M. Ito", "Sent the tier pricing sheet. Customer happy.", "2026-11-21 10:02"),
    (308, "M. Ito", "Asked which sizes they need. Waiting for reply.", "2026-12-05 14:20"),
    (311, "J. Park", "Two boxes arrived crushed. Replacement parts sent on Dec 13.", "2026-12-13 09:15"),
    (314, "J. Park", "Checking with dispatch.", "2026-12-14 11:40"),
    (316, "M. Ito", "Apologized and applied credit on next order.", "2026-12-15 16:05"),
    (318, "J. Park", "Billing address corrected in the system.", "2026-12-17 10:30"),
    (318, "J. Park", "Customer confirmed the reissued invoice is correct. Resolved.", "2026-12-21 15:12"),
    (320, "M. Ito", "Sent product sheet for recycled towels.", "2026-12-18 13:00"),
    (322, "J. Park", "Asked for the register model.", "2026-12-19 12:45"),
]

DOCS = {
    "Price List 2026.csv": "sku,product,unit_price\nKB500,Kraft paper bags case of 500,42.00\n"
                           "RP50,Receipt paper rolls case of 50,38.00\nNG1000,Nitrile gloves case of 1000,68.00\n"
                           "CP10,Copy paper case of 10 reams,49.00\nPT12,Paper towels case of 12,29.50\n",
    "Price List 2025.csv": "sku,product,unit_price\nKB500,Kraft paper bags case of 500,39.00\n"
                           "RP50,Receipt paper rolls case of 50,36.00\nNG1000,Nitrile gloves case of 1000,64.00\n",
    "Supplier Contract - Brightwater Paper Mill.txt":
        "Supply agreement between Larkspur Supply Co. and Brightwater Paper Mill.\n"
        "Term: 2026-01-01 to 2026-12-31. Products: copy paper, receipt paper.\nStatus: signed.\n",
    "Supplier Contract - Harlow Packaging.txt":
        "Supply agreement between Larkspur Supply Co. and Harlow Packaging.\n"
        "Term: 2026-03-01 to 2027-02-28. Products: boxes, tape, bags.\nStatus: signed.\n",
    "Returns Policy.txt": "Returns accepted within 30 days with the original invoice number.\n"
                          "Damaged goods: report within 5 days of delivery.\n",
    "Holiday Schedule 2026.txt": "Closed December 24 to December 26 and January 1.\n"
                                 "Last delivery day before the holidays: December 23.\n",
    "Delivery Zones.csv": "zone,towns,delivery_days\nA,Ashford,Mon Wed Fri\nB,Milton,Tue Thu\nC,Brookfield,Wed\n",
    "Onboarding Checklist.txt": "1. Create customer record.\n2. Confirm phone and email.\n"
                                "3. Set shipping address.\n4. Send welcome letter.\n",
    "Meeting Notes 2026-12-15.txt": "Sales meeting. Topics: holiday orders, new glove supplier, "
                                    "month-end close on December 31.\n",
}


def write_seed(run_dir, faults=None):
    """Create office.db, docs/ and faults.json in run_dir. Overwrites existing files."""
    os.makedirs(run_dir, exist_ok=True)
    db = os.path.join(run_dir, "office.db")
    for suffix in ("", "-wal", "-shm", "-journal"):
        if os.path.exists(db + suffix):
            os.remove(db + suffix)
    con = sqlite3.connect(db)
    con.executescript(SCHEMA)
    con.executemany("INSERT INTO customers VALUES (?,?,?,?,?,?,?,?,?,?)", CUSTOMERS)
    con.executemany("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?)", ORDERS)
    con.executemany("INSERT INTO invoices VALUES (?,?,?,?,?,?,?)", INVOICES)
    con.executemany("INSERT INTO tickets VALUES (?,?,?,?,?)", TICKETS)
    con.executemany("INSERT INTO ticket_notes (ticket_id, author, body, created) VALUES (?,?,?,?)",
                    TICKET_NOTES)
    con.commit()
    con.close()
    docs = os.path.join(run_dir, "docs")
    if os.path.isdir(docs):
        for name in os.listdir(docs):
            os.remove(os.path.join(docs, name))
    os.makedirs(docs, exist_ok=True)
    for name, text in DOCS.items():
        with open(os.path.join(docs, name), "w", encoding="utf-8") as f:
            f.write(text)
    with open(os.path.join(run_dir, "faults.json"), "w", encoding="utf-8") as f:
        json.dump(faults or {}, f, indent=2, sort_keys=True)
    return run_dir
