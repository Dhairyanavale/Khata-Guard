import csv
import io
import json
import re
import uuid
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.audit import append_audit, get_audit_log, verify_audit_chain
from app.rules_gate import (
    get_budget_cap,
    get_conn,
    get_weekly_spent,
    init_db,
    list_invoices,
    list_pos,
    list_suppliers,
    process_and_save_invoice,
    set_budget_cap,
)

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"
UPLOAD_DIR = BASE_DIR / "data" / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

init_db()

app = FastAPI(title="KhataGuard RP-1 (Sandbox)", version="1.1.0")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

class InvoiceIn(BaseModel):
    invoice_id: str
    po_id: Optional[str] = None
    supplier_id: Optional[str] = None
    amount: float
    bank_account: Optional[str] = None
    due_date: Optional[str] = None

class BudgetIn(BaseModel):
    weekly_budget_cap: float

class DecisionNoteIn(BaseModel):
    note: Optional[str] = None

@app.get("/")
def serve_ui():
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="UI not found")
    return FileResponse(str(index_path))

@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "mode": "SANDBOX_NO_LIVE_MONEY",
        "budget_cap": get_budget_cap(),
        "weekly_spent": get_weekly_spent(),
        "audit_chain": verify_audit_chain(),
    }

@app.get("/api/dashboard")
def dashboard():
    return {
        "mode": "SANDBOX_NO_LIVE_MONEY",
        "budget_cap": get_budget_cap(),
        "weekly_spent": get_weekly_spent(),
        "suppliers": list_suppliers(),
        "purchase_orders": list_pos(),
        "invoices": list_invoices(),
        "audit_chain": verify_audit_chain(),
    }

@app.post("/api/budget")
def update_budget(data: BudgetIn):
    if data.weekly_budget_cap < 0:
        raise HTTPException(status_code=400, detail="Weekly budget cap cannot be negative")
    cap = set_budget_cap(data.weekly_budget_cap)
    append_audit("UPDATE_BUDGET", {"weekly_budget_cap": cap}, actor="owner")
    return {"weekly_budget_cap": cap}

@app.post("/api/invoices")
def create_invoice(inv: InvoiceIn):
    result = process_and_save_invoice(
        invoice_id=inv.invoice_id,
        po_id=inv.po_id,
        supplier_id=inv.supplier_id,
        amount=inv.amount,
        bank_account=inv.bank_account,
        due_date=inv.due_date,
        source="manual",
        verified=True,
    )
    append_audit("PROCESS_INVOICE", result)
    return result

def _set_invoice_status(invoice_id: str, new_status: str, action: str, note: Optional[str]) -> dict:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT invoice_id, status, reason, amount FROM invoices WHERE invoice_id = ?",
            (invoice_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Invoice {invoice_id} not found")
        reason = f"{action.title()} by owner" + (f": {note}" if note else "")
        conn.execute(
            "UPDATE invoices SET status = ?, reason = ? WHERE invoice_id = ?",
            (new_status, reason, invoice_id),
        )
        conn.commit()
    payload = {
        "invoice_id": invoice_id,
        "previous_status": row["status"],
        "status": new_status,
        "amount": row["amount"],
        "note": note or "",
    }
    entry = append_audit(f"OWNER_{action.upper()}", payload, actor="owner")
    return {"invoice_id": invoice_id, "status": new_status, "reason": reason, "audit_entry": entry}

@app.post("/api/invoices/{invoice_id}/approve")
def approve_invoice(invoice_id: str, body: Optional[DecisionNoteIn] = None):
    return _set_invoice_status(invoice_id, "APPROVED_SANDBOX", "approve", body.note if body else None)

@app.post("/api/invoices/{invoice_id}/reject")
def reject_invoice(invoice_id: str, body: Optional[DecisionNoteIn] = None):
    return _set_invoice_status(invoice_id, "REJECTED", "reject", body.note if body else None)

def _extract_scan_draft(file_bytes: bytes, filename: str, lang_hint: str) -> dict:
    ocr_text = ""
    confidence = 0.0
    try:
        import pytesseract
        from PIL import Image

        img = Image.open(io.BytesIO(file_bytes))
        tess_lang = "eng+hin+mar" if lang_hint in ("auto", "", None) else lang_hint
        ocr_text = pytesseract.image_to_string(img, lang=tess_lang).strip()
        confidence = 0.72 if len(ocr_text) >= 15 else 0.25
    except Exception:
        confidence = 0.0

    amt_match = re.search(
        r"(?:₹|rs\.?|inr|\$)?\s*([0-9]{1,3}(?:,[0-9]{3})*(?:\.[0-9]{1,2})?)",
        ocr_text,
        re.I,
    )
    amount = float(amt_match.group(1).replace(",", "")) if amt_match else 0.0
    inv_match = re.search(r"\b(INV[-A-Z0-9]+)\b", ocr_text, re.I)
    inv_id = inv_match.group(1).upper() if inv_match else f"SCAN-{uuid.uuid4().hex[:6].upper()}"

    return {
        "invoice_id": inv_id,
        "amount": amount,
        "raw_text": ocr_text or f"[Uploaded scan: {filename} — manual review required]",
        "ocr_confidence": confidence,
    }

@app.post("/api/invoices/upload")
async def upload_invoice(
    file: UploadFile = File(...),
    lang_hint: str = Form("auto"),
    po_id: Optional[str] = Form(None),
    supplier_id: Optional[str] = Form(None),
):
    content = await file.read()
    safe_name = f"{uuid.uuid4().hex[:8]}_{Path(file.filename or 'scan.png').name}"
    (UPLOAD_DIR / safe_name).write_bytes(content)

    draft = _extract_scan_draft(content, safe_name, lang_hint)
    result = process_and_save_invoice(
        invoice_id=draft["invoice_id"],
        po_id=po_id or None,
        supplier_id=supplier_id or None,
        amount=draft["amount"],
        source="ocr_upload",
        raw_text=draft["raw_text"],
        ocr_confidence=draft["ocr_confidence"],
        verified=False,
    )
    append_audit("UPLOAD_INVOICE_SCAN", {"filename": safe_name, **result})
    return result

@app.get("/api/audit")
def audit_entries(limit: int = 100):
    return {
        "chain_status": verify_audit_chain(),
        "entries": get_audit_log(limit=limit),
    }

def build_audit_csv(rows) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "id", "ts", "action", "actor",
        "status", "invoice_id", "amount", "reason",
        "prev_hash", "entry_hash", "payload_json",
    ])
    for r in rows:
        row_dict = dict(r) if not isinstance(r, dict) else r
        raw_payload = row_dict.get("payload_json") or "{}"
        try:
            payload = json.loads(raw_payload)
        except Exception:
            payload = {}
        writer.writerow([
            row_dict.get("id", ""),
            row_dict.get("ts", ""),
            row_dict.get("action", ""),
            row_dict.get("actor", ""),
            payload.get("status", ""),
            payload.get("invoice_id", ""),
            payload.get("amount", ""),
            payload.get("reason", ""),
            row_dict.get("prev_hash", ""),
            row_dict.get("entry_hash", ""),
            raw_payload,
        ])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")

@app.get("/api/audit/export.csv")
def export_audit_csv():
    entries = get_audit_log(limit=500)
    fieldnames = ["id", "ts", "action", "actor", "prev_hash", "entry_hash", "payload_json"]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for e in entries:
        writer.writerow({k: e.get(k, "") for k in fieldnames})
    return Response(
        content=("\ufeff" + buf.getvalue()).encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=khataguard_audit.csv"},
    )

@app.post("/api/replay-rp1")
def replay_rp1_scenarios():
    scenarios = [
        {
            "invoice_id": "RP1-OK-001",
            "po_id": "PO-101",
            "supplier_id": "SUP-001",
            "amount": 12500.0,
            "bank_account": "123456789012",
            "due_date": "2027-01-15",
        },
        {
            "invoice_id": "RP1-OK-001",
            "po_id": "PO-101",
            "supplier_id": "SUP-001",
            "amount": 12500.0,
            "bank_account": "123456789012",
            "due_date": "2027-01-15",
        },
        {
            "invoice_id": "RP1-EXPIRED-002",
            "po_id": "PO-102",
            "supplier_id": "SUP-002",
            "amount": 8000.0,
            "bank_account": "987654321098",
            "due_date": "2025-01-01",
        },
        {
            "invoice_id": "RP1-BANKLOCK-003",
            "po_id": "PO-102",
            "supplier_id": "SUP-002",
            "amount": 8000.0,
            "bank_account": "000000000000",
            "due_date": "2027-01-15",
        },
        {
            "invoice_id": "RP1-BUDGET-004",
            "po_id": "PO-103",
            "supplier_id": "SUP-001",
            "amount": 45000.0,
            "bank_account": "123456789012",
            "due_date": "2027-01-15",
        },
    ]
    results = []
    for s in scenarios:
        res = process_and_save_invoice(**s, source="rp1_replay", verified=True)
        append_audit("RP1_SCENARIO_REPLAY", res)
        results.append(res)
    return {"count": len(results), "results": results}
