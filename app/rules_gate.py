import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "khataguard.db"
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn

def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS suppliers (
                supplier_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                bank_account TEXT NOT NULL,
                ifsc TEXT NOT NULL,
                locked INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS purchase_orders (
                po_id TEXT PRIMARY KEY,
                supplier_id TEXT NOT NULL,
                expected_amount REAL NOT NULL,
                status TEXT NOT NULL DEFAULT 'OPEN'
            );

            CREATE TABLE IF NOT EXISTS invoices (
                invoice_id TEXT PRIMARY KEY,
                po_id TEXT,
                supplier_id TEXT,
                amount REAL NOT NULL,
                bank_account TEXT,
                due_date TEXT,
                source TEXT NOT NULL DEFAULT 'manual',
                raw_text TEXT,
                ocr_confidence REAL DEFAULT 1.0,
                verified INTEGER NOT NULL DEFAULT 1,
                status TEXT NOT NULL,
                reason TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        conn.execute(
            "INSERT OR IGNORE INTO settings (key, value) VALUES ('weekly_budget_cap', '50000')"
        )
        conn.executemany(
            "INSERT OR IGNORE INTO suppliers (supplier_id, name, bank_account, ifsc, locked) VALUES (?, ?, ?, ?, ?)",
            [
                ("SUP-001", "Shree Ganesh Traders", "123456789012", "SBIN0001234", 1),
                ("SUP-002", "Mahalaxmi Wholesale", "987654321098", "HDFC0000987", 1),
            ],
        )
        conn.executemany(
            "INSERT OR IGNORE INTO purchase_orders (po_id, supplier_id, expected_amount, status) VALUES (?, ?, ?, ?)",
            [
                ("PO-101", "SUP-001", 12500.0, "OPEN"),
                ("PO-102", "SUP-002", 8000.0, "OPEN"),
                ("PO-103", "SUP-001", 45000.0, "OPEN"),
            ],
        )
        conn.commit()

def get_budget_cap() -> float:
    init_db()
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = 'weekly_budget_cap'").fetchone()
    return float(row["value"]) if row else 50000.0

def set_budget_cap(cap: float) -> float:
    init_db()
    with get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('weekly_budget_cap', ?)",
            (str(cap),),
        )
        conn.commit()
    return cap

def get_weekly_spent() -> float:
    init_db()
    week_ago = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(amount), 0) AS total FROM invoices WHERE status = 'APPROVED_SANDBOX' AND created_at >= ?",
            (week_ago,),
        ).fetchone()
    return float(row["total"]) if row else 0.0

def process_and_save_invoice(
    invoice_id: str,
    amount: float,
    po_id: Optional[str] = None,
    supplier_id: Optional[str] = None,
    bank_account: Optional[str] = None,
    due_date: Optional[str] = None,
    source: str = "manual",
    raw_text: str = "",
    ocr_confidence: float = 1.0,
    verified: bool = True,
) -> Dict[str, Any]:
    init_db()
    now = datetime.now(timezone.utc).isoformat()
    status = "APPROVED_SANDBOX"
    reasons: List[str] = []

    with get_conn() as conn:
        # Rule 1: Duplicate invoice check
        existing = conn.execute(
            "SELECT invoice_id FROM invoices WHERE invoice_id = ?", (invoice_id,)
        ).fetchone()
        if existing:
            return {
                "invoice_id": invoice_id,
                "status": "BLOCKED",
                "reason": "Duplicate invoice ID already processed.",
            }

        # Rule 2: OCR / Unverified scan check (never auto-pay raw OCR)
        if not verified or ocr_confidence < 0.65:
            status = "UNVERIFIED"
            reasons.append("OCR/photo scan quarantined until manually confirmed against PO & payee.")

        # Rule 3: Expiry / past due-date check
        if due_date:
            try:
                due_dt = datetime.strptime(due_date.strip(), "%Y-%m-%d").date()
                if due_dt < datetime.now(timezone.utc).date():
                    status = "BLOCKED"
                    reasons.append(f"Invoice expired/past due date ({due_date}).")
            except ValueError:
                reasons.append(f"Unrecognized due date format ({due_date}); use YYYY-MM-DD.")

        # Rule 4: 3-Way PO match
        if po_id:
            po = conn.execute(
                "SELECT * FROM purchase_orders WHERE po_id = ?", (po_id,)
            ).fetchone()
            if not po:
                status = "BLOCKED"
                reasons.append(f"PO {po_id} not found.")
            else:
                if abs(float(po["expected_amount"]) - float(amount)) > 0.01:
                    status = "BLOCKED"
                    reasons.append(
                        f"Amount mismatch: invoice ₹{amount:.2f} vs PO expected ₹{po['expected_amount']:.2f}."
                    )
                if supplier_id and po["supplier_id"] != supplier_id:
                    status = "BLOCKED"
                    reasons.append(f"Supplier mismatch against PO {po_id}.")
        elif verified:
            status = "BLOCKED"
            reasons.append("Missing PO reference for 3-way match.")

        # Rule 5: Sandbox beneficiary / payee bank account lock (no live bank API)
        if supplier_id:
            sup = conn.execute(
                "SELECT * FROM suppliers WHERE supplier_id = ?", (supplier_id,)
            ).fetchone()
            if not sup:
                status = "BLOCKED"
                reasons.append(f"Supplier {supplier_id} not in approved master list.")
            elif bank_account and sup["locked"] and bank_account != sup["bank_account"]:
                status = "BLOCKED"
                reasons.append("Payee bank account mismatch (sandbox beneficiary lock active).")

        # Rule 6: Weekly budget cap
        cap = get_budget_cap()
        spent = get_weekly_spent()
        if status == "APPROVED_SANDBOX" and (spent + amount) > cap:
            status = "BLOCKED"
            reasons.append(
                f"Weekly budget cap exceeded (₹{spent:.2f} + ₹{amount:.2f} > ₹{cap:.2f})."
            )

        reason_str = (
            "All checks passed (SANDBOX — no live money moved)."
            if not reasons
            else " | ".join(reasons)
        )
        conn.execute(
            """
            INSERT INTO invoices (
                invoice_id, po_id, supplier_id, amount, bank_account, due_date,
                source, raw_text, ocr_confidence, verified, status, reason, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                invoice_id,
                po_id,
                supplier_id,
                amount,
                bank_account,
                due_date,
                source,
                raw_text,
                ocr_confidence,
                1 if verified else 0,
                status,
                reason_str,
                now,
            ),
        )
        conn.commit()

    return {
        "invoice_id": invoice_id,
        "po_id": po_id,
        "supplier_id": supplier_id,
        "amount": amount,
        "due_date": due_date,
        "status": status,
        "reason": reason_str,
        "source": source,
        "ocr_confidence": ocr_confidence,
        "verified": verified,
        "created_at": now,
    }

def list_invoices() -> List[Dict[str, Any]]:
    init_db()
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM invoices ORDER BY created_at DESC").fetchall()
    return [dict(r) for r in rows]

def list_pos() -> List[Dict[str, Any]]:
    init_db()
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM purchase_orders ORDER BY po_id ASC").fetchall()
    return [dict(r) for r in rows]

def list_suppliers() -> List[Dict[str, Any]]:
    init_db()
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM suppliers ORDER BY supplier_id ASC").fetchall()
    return [dict(r) for r in rows]