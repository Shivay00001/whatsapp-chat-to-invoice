"""SQLite storage with a Postgres-compatible schema (Supabase-ready).

Tables:
  customers(id, wa_id UNIQUE, name, phone, address, created_at)
  invoices(id, number UNIQUE, customer_id, wa_id, currency, subtotal, tax,
           total, status, raw_text, created_at, sent_at)
  line_items(id, invoice_id, description, qty, unit_price, amount)
  messages(id, wa_message_id UNIQUE, wa_id, direction, body, created_at)
  sync_log(id, invoice_id, target, status, detail, created_at)
"""
from __future__ import annotations

import os
import sqlite3
import threading
from datetime import datetime, timezone

_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "whatsapp_invoice.db")
_lock = threading.Lock()


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(_DB_PATH, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  wa_id TEXT UNIQUE NOT NULL,
  name TEXT DEFAULT '',
  phone TEXT DEFAULT '',
  address TEXT DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS invoices (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  number TEXT UNIQUE NOT NULL,
  customer_id INTEGER REFERENCES customers(id),
  wa_id TEXT NOT NULL,
  currency TEXT DEFAULT 'INR',
  subtotal REAL DEFAULT 0,
  tax REAL DEFAULT 0,
  total REAL DEFAULT 0,
  status TEXT DEFAULT 'draft',
  raw_text TEXT DEFAULT '',
  created_at TEXT NOT NULL,
  sent_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS line_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  invoice_id INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
  description TEXT NOT NULL,
  qty REAL DEFAULT 1,
  unit_price REAL DEFAULT 0,
  amount REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  wa_message_id TEXT UNIQUE,
  wa_id TEXT NOT NULL,
  direction TEXT NOT NULL,
  body TEXT DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sync_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  invoice_id INTEGER REFERENCES invoices(id),
  target TEXT NOT NULL,
  status TEXT NOT NULL,
  detail TEXT DEFAULT '',
  created_at TEXT NOT NULL
);
"""


def init_db() -> None:
    with _lock, _conn() as c:
        c.executescript(SCHEMA)


def _row_to_dict(r):
    return dict(r) if r else None


# ---------- customers ----------

def get_or_create_customer(wa_id: str, name: str = "", phone: str = "") -> dict:
    with _lock, _conn() as c:
        row = c.execute("SELECT * FROM customers WHERE wa_id = ?",
                        (wa_id,)).fetchone()
        if row:
            if name and not row["name"]:
                c.execute("UPDATE customers SET name = ? WHERE id = ?",
                          (name, row["id"]))
                row = c.execute("SELECT * FROM customers WHERE id = ?",
                                (row["id"],)).fetchone()
            return _row_to_dict(row)
        cur = c.execute(
            "INSERT INTO customers (wa_id, name, phone, created_at) VALUES (?,?,?,?)",
            (wa_id, name or "", phone or wa_id, now_iso()))
        row = c.execute("SELECT * FROM customers WHERE id = ?",
                        (cur.lastrowid,)).fetchone()
        return _row_to_dict(row)


def list_customers() -> list:
    with _lock, _conn() as c:
        rows = c.execute("SELECT * FROM customers ORDER BY id DESC").fetchall()
        return [_row_to_dict(r) for r in rows]


# ---------- invoices ----------

def _next_number() -> str:
    # MAX(id)+1, not COUNT(*)+1: stays unique even after rows are deleted.
    with _lock, _conn() as c:
        n = c.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM invoices").fetchone()[0]
        return f"INV-{n:05d}"


def create_invoice(customer_id: int, wa_id: str, items: list,
                   currency: str = "INR", raw_text: str = "") -> dict:
    number = _next_number()
    subtotal = round(sum(i["qty"] * i["unit_price"] for i in items), 2)
    total = subtotal  # tax kept at 0 for simplicity; configurable later
    with _lock, _conn() as c:
        cur = c.execute(
            """INSERT INTO invoices
               (number, customer_id, wa_id, currency, subtotal, tax, total,
                status, raw_text, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (number, customer_id, wa_id, currency, subtotal, 0.0, total,
             "draft", raw_text, now_iso()))
        inv_id = cur.lastrowid
        for i in items:
            c.execute(
                """INSERT INTO line_items
                   (invoice_id, description, qty, unit_price, amount)
                   VALUES (?,?,?,?,?)""",
                (inv_id, i["description"], i["qty"], i["unit_price"],
                 round(i["qty"] * i["unit_price"], 2)))
    return get_invoice(inv_id)


def get_invoice(inv_id: int) -> dict | None:
    with _lock, _conn() as c:
        inv = c.execute("SELECT * FROM invoices WHERE id = ?",
                        (inv_id,)).fetchone()
        if not inv:
            return None
        items = c.execute(
            "SELECT * FROM line_items WHERE invoice_id = ? ORDER BY id",
            (inv_id,)).fetchall()
        cust = c.execute("SELECT * FROM customers WHERE id = ?",
                         (inv["customer_id"],)).fetchone()
        d = _row_to_dict(inv)
        d["items"] = [_row_to_dict(i) for i in items]
        d["customer"] = _row_to_dict(cust)
        return d


def list_invoices(status: str | None = None) -> list:
    with _lock, _conn() as c:
        if status:
            rows = c.execute(
                "SELECT * FROM invoices WHERE status = ? ORDER BY id DESC",
                (status,)).fetchall()
        else:
            rows = c.execute(
                "SELECT * FROM invoices ORDER BY id DESC").fetchall()
        out = []
        for r in rows:
            d = _row_to_dict(r)
            cust = c.execute("SELECT name FROM customers WHERE id = ?",
                             (r["customer_id"],)).fetchone()
            d["customer_name"] = cust["name"] if cust else ""
            out.append(d)
        return out


def set_invoice_status(inv_id: int, status: str) -> None:
    with _lock, _conn() as c:
        if status == "sent":
            c.execute("UPDATE invoices SET status = ?, sent_at = ? WHERE id = ?",
                      (status, now_iso(), inv_id))
        else:
            c.execute("UPDATE invoices SET status = ? WHERE id = ?",
                      (status, inv_id))


# ---------- messages ----------

def log_message(wa_message_id: str | None, wa_id: str, direction: str,
                body: str) -> None:
    with _lock, _conn() as c:
        try:
            c.execute(
                "INSERT INTO messages (wa_message_id, wa_id, direction, body, created_at)"
                " VALUES (?,?,?,?,?)",
                (wa_message_id, wa_id, direction, body, now_iso()))
        except sqlite3.IntegrityError:
            pass  # duplicate delivery


def message_seen(wa_message_id: str) -> bool:
    with _lock, _conn() as c:
        return c.execute(
            "SELECT 1 FROM messages WHERE wa_message_id = ?",
            (wa_message_id,)).fetchone() is not None


# ---------- sync log ----------

def log_sync(invoice_id: int, target: str, status: str, detail: str = "") -> None:
    with _lock, _conn() as c:
        c.execute(
            "INSERT INTO sync_log (invoice_id, target, status, detail, created_at)"
            " VALUES (?,?,?,?,?)",
            (invoice_id, target, status, detail, now_iso()))


def get_sync_log(invoice_id: int) -> list:
    with _lock, _conn() as c:
        rows = c.execute(
            "SELECT * FROM sync_log WHERE invoice_id = ? ORDER BY id",
            (invoice_id,)).fetchall()
        return [_row_to_dict(r) for r in rows]


# ---------- dashboard ----------

def dashboard_stats() -> dict:
    with _lock, _conn() as c:
        total = c.execute(
            "SELECT COUNT(*), COALESCE(SUM(total),0) FROM invoices").fetchone()
        sent = c.execute(
            "SELECT COUNT(*), COALESCE(SUM(total),0) FROM invoices WHERE status='sent'"
        ).fetchone()
        drafts = c.execute(
            "SELECT COUNT(*) FROM invoices WHERE status='draft'").fetchone()[0]
        approved = c.execute(
            "SELECT COUNT(*) FROM invoices WHERE status='approved'").fetchone()[0]
        custs = c.execute("SELECT COUNT(*) FROM customers").fetchone()[0]
        return {
            "invoices_total": total[0],
            "revenue_total": round(total[1], 2),
            "invoices_sent": sent[0],
            "revenue_sent": round(sent[1], 2),
            "drafts_pending": drafts,
            "approved_pending": approved,
            "customers": custs,
        }
