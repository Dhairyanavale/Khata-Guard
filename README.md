# KhataGuard RP-1: A Human-First, Offline Supplier Payment Safety Gate

> **Sandbox Notice (`SANDBOX_NO_LIVE_MONEY`):** KhataGuard RP-1 is a local-first verification and safety-gating workspace. It **never** initiates live UPI, NEFT, RTGS, or IMPS transfers, nor does it store live banking credentials. Every approval in this build is an `APPROVED_SANDBOX` decision meant to protect shop owners before they ever touch a real payment rail.

## How it fits together

```mermaid
flowchart LR
  S[Scanner folder / upload] --> O[Tesseract OCR<br/>eng + hin + mar]
  O --> N[Clean-up and confidence<br/>ocr_norm.py]
  N --> G{Rule gate<br/>rules.py}
  P[(policy.json)] --> G
  M[(Suppliers, orders,<br/>goods receipts)] --> G
  G -->|clean| PAID[PAID: sandbox payment]
  G -->|doubt| HELD[HELD for owner]
  G -->|repeat or no order| BLOCKED[BLOCKED]
  HELD -->|edit, re-check| G
  HELD -->|approve| PAID
  PAID <--> B[Mock bank calslbacks]
  PAID --> L[(SQLite + hash-chained ledger)]
```

Each bill moves `RECEIVED → OCR_PARSED → RECONCILED → HELD / BLOCKED / PAID` (or `REJECTED`). `states.py` refuses any other move.

## Table of Contents

1. [The Story Behind KhataGuard](#1-the-story-behind-khataguard)
2. [Architecture at a Glance (With Visual Diagrams)](#2-architecture-at-a-glance-with-visual-diagrams)
3. [Every File, Tool, and Dependency: What It Does, How It Works, and Why We Chose It](#3-every-file-tool-and-dependency-what-it-does-how-it-works-and-why-we-chose-it)
4. [The 6 Deterministic Gate Rules in Plain Language](#4-the-6-deterministic-gate-rules-in-plain-language)
5. [Quarantined OCR & Photo Intake (Hindi, Marathi, English)](#5-quarantined-ocr--photo-intake-hindi-marathi-english)
6. [Tamper-Evident Audit Logging (SHA-256 Hash Chain)](#6-tamper-evident-audit-logging-sha-256-hash-chain)
7. [Real-World Walkthroughs & API Payloads](#7-real-world-walkthroughs--api-payloads)
8. [Setting Up, Running Offline, and Testing on Windows](#8-setting-up-running-offline-and-testing-on-windows)
9. [Demo Script, Troubleshooting, and Guardrails](#9-demo-script-troubleshooting-and-guardrails)
10. [Field Scenarios: Who Benefits and How](#10-field-scenarios-who-benefits-and-how)
11. [Security, Privacy, and Failure-Mode Deep Dive](#11-security-privacy-and-failure-mode-deep-dive)
12. [Database Schema & Maintenance Playbook](#12-database-schema--maintenance-playbook)
13. [Contributors](#13-each-contributiors-works)
---

## 1. The Story Behind KhataGuard

If you spend ten minutes behind the counter of a busy kirana store, hardware shop, or wholesale depot in Maharashtra, you quickly realize that **payment mistakes rarely look like dramatic hacks**. They look like exhaustion at 9:30 PM:

* A delivery executive hands over a duplicate printout of an invoice that was already settled on Tuesday.
* A WhatsApp forward swaps two digits in a supplier's account number right before a rush-hour transfer.
* A bill from last season—already past its due date—gets mixed into the evening stack.
* Two helpers approve large orders on the same day, quietly blowing past the shop's weekly cash comfort zone.
* A crumpled Hindi or Marathi thermal receipt is photographed in dim light, misread by OCR as `₹45,000` instead of `₹4,500`, and almost paid on autopilot.

**KhataGuard RP-1** was built to sit between *intent* and *payment* like a calm, incorruptible second pair of eyes. Instead of asking a shopkeeper to learn enterprise ERP software or stay tethered to cloud APIs, KhataGuard runs locally on a laptop, checks every bill against six boring-but-vital rules, quarantines uncertain scans for human confirmation, and leaves an unbreakable audit trail.

### Why "Offline-First" Matters Here

Connectivity in back offices, godowns, and semi-urban markets is uneven. External CDNs break demos, cloud latency slows counter workflows, and third-party SaaS lock-in makes small businesses hesitant. By keeping the UI self-contained, the database in local SQLite WAL, and the rule engine deterministic, KhataGuard works identically on a plane, in a basement godown, or on a judge's table.

### Design Philosophy in Three Sentences

1. **Deterministic before probabilistic:** Language models and OCR can *draft* context, never *authorize* payouts.
2. **Quarantine by default:** Ambiguous or unverified inputs belong in a review tray, not a payment queue.
3. **Receipts over promises:** Every decision—approved, blocked, or quarantined—must be explainable and cryptographically linked.

---

## 2. Architecture at a Glance (With Visual Diagrams)

### System Topology

```text
+-------------------------------------------------------------------+
|                        Offline Browser UI                         |
|   static/index.html (Light Fintech UI + Keyboard/Numpad Calc)   |
|   Badge: SANDBOX - No Live Money Movement                         |
+---------------------------------+---------------------------------+
                                  | HTTP (127.0.0.1:8000)
                                  v
+-------------------------------------------------------------------+
|                    FastAPI Application Layer                      |
|                           app/main.py                             |
|  /api/health  /api/dashboard  /api/invoices  /api/invoices/upload |
|  /api/budget  /api/replay-rp1  /api/audit                         |
+-----------------+-------------------------------+---------------+
                  |                               |
                  v                               v
+---------------------------------+   +-----------------------------+
|   Deterministic Rules Gate      |   |  Hash-Chained Audit Engine  |
|        app/rules_gate.py        |   |         app/audit.py        |
|  - Duplicate check              |   |  - Canonical JSON hashing   |
|  - OCR quarantine               |   |  - prev_hash -> entry_hash  |
|  - Expiry / due-date check      |   |  - Live chain verification  |
|  - 3-way PO & supplier match    |   +--------------+--------------+
|  - Bank lock verification       |                  |
|  - Rolling 7-day budget cap     |                  |
+-----------------+---------------+                  |
                  |                                  |
                  v                                  v
+-------------------------------------------------------------------+
|                   Local Persistence (Single Source)               |
|  data/khataguard.db (SQLite WAL + SHM)   data/uploads/ (Scans)   |
+-------------------------------------------------------------------+
```

### Invoice Decision Lifecycle

```text
[Manual Entry] ----+
                   |
                   v
          (Duplicate ID?) --YES--> BLOCKED (Already processed)
                   |
                  NO
                   v
    (OCR Scan / Unverified?) --YES--> UNVERIFIED (Quarantined)
                   |
                  NO
                   v
      (Past Due Date / Bad PO?) --YES--> BLOCKED
                   |
                  NO
                   v
     (Bank Lock Mismatch?) --YES--> BLOCKED
                   |
                  NO
                   v
   (Weekly Cap Exceeded?) --YES--> BLOCKED
                   |
                  NO
                   v
           APPROVED_SANDBOX  --->  Append SHA-256 Audit Entry
```

### Scan Quarantine & Human Confirmation Flow

```text
[Phone Photo / PDF / Thermal Scan]
                 |
                 v
  Save raw artifact to data/uploads/
                 |
                 v
   Optional Tesseract (eng+hin+mar)
                 |
                 v
  Extract draft INV-ID & amount (best-effort)
                 |
                 v
  Persist with verified=False -> UNVERIFIED
                 |
                 v
  Shop owner checks PO, bank lock & total
                 |
                 v
  Manual verified submission -> 6-Rule Gate
```

---

## 3. Every File, Tool, and Dependency: What It Does, How It Works, and Why We Chose It

### Repository Map

| Path | Role | What It Does | Why It Exists (and Why Not an Alternative) |
| :--- | :--- | :--- | :--- |
| `app/main.py` | API & Orchestrator | Defines FastAPI routes, validates request models with Pydantic, saves uploaded scans to `data/uploads/`, runs optional OCR extraction, and appends audit events. | FastAPI gives automatic OpenAPI docs, crisp typing, and fast local performance without heavy Django/Flask boilerplate. |
| `app/rules_gate.py` | Policy Engine & DB | Initializes SQLite in WAL mode, seeds sample suppliers/POs/budget cap, enforces all 6 deterministic rules, and computes rolling 7-day spend. | Keeps financial gating deterministic and auditable—LLMs should never be the final authority on whether an invoice clears. |
| `app/audit.py` | Tamper-Evident Log | Computes SHA-256 hashes over chained audit records and verifies whether any historical row was altered or deleted. | Gives judges and auditors cryptographic integrity checks with zero external blockchain or ledger dependencies. |
| `static/index.html` | Offline Frontend | Single-file light-mode interface with tabs for Queue, OCR Intake, and Audit Log, plus a keyboard- and numpad-friendly calculator. | Zero CDN dependencies means no broken fonts/scripts offline; one file keeps the RP-1 bundle easy to inspect. |
| `tests/test_rp1.py` | Automated Tests | Verifies `/api/health` sandbox mode and runs the 5-case RP-1 replay with DB reset support for repeatable runs. | Proves both happy-path approval and negative-path blocking in under a second. |
| `requirements.txt` | Dependencies | Pins minimal runtime packages (`fastapi`, `uvicorn`, `python-multipart`, `pytest`, `httpx`) and keeps OCR libs optional. | Fast, reliable offline/low-bandwidth installs; avoids forcing heavy native OCR wheels during basic evaluation. |
| `run_offline.ps1` | Launcher Script | Automates virtual environment setup, dependency checks, bytecode compilation, and local Uvicorn startup on Windows. | Removes "works on my machine" friction during live demos. |
| `CHECKLIST_RP1.md` | Release Gate | Short pre-demo and post-edit verification checklist. | Forces a quick sanity pass before zipping or presenting. |

### Technology & Library Rationale

* **SQLite (WAL Mode):** Chosen over Postgres/MySQL because a shop laptop shouldn't need a background database service. Write-Ahead Logging (`PRAGMA journal_mode=WAL;`) improves concurrent read/write resilience during UI refreshes and API calls.
* **Pydantic (`BaseModel`):** Enforces predictable types (`amount: float`, `invoice_id: str`) at the API boundary so malformed payloads fail cleanly before touching rules.
* **Pillow + Tesseract (`pytesseract` — optional):** Used only when installed locally to extract draft text from Hindi/Marathi/English scans. Even when OCR succeeds, results are **still** quarantined as `UNVERIFIED` so a human confirms amounts and payees.
* **Vanilla HTML/CSS/JS + Calculator:** Shopkeepers often calculate totals, GST splits, or discounts right before entering an invoice. Having a numpad calculator copy directly into the Invoice Amount field cuts transcription typos.

---

## 4. The 6 Deterministic Gate Rules in Plain Language

Every invoice passed through `process_and_save_invoice()` is evaluated in a strict, explainable order:

1. **Duplicate Invoice Guard:** If `invoice_id` already exists in `invoices`, immediately return `BLOCKED`. Prevents accidental double-payments from re-sent PDFs or retries.
2. **OCR / Verification Quarantine:** If `verified` is false or `ocr_confidence < 0.65`, mark as `UNVERIFIED` and attach a quarantine note. Stops blind auto-approval of noisy scans.
3. **Due-Date / Expiry Check:** Parses `due_date` as `YYYY-MM-DD` and compares against UTC today. Past-due invoices are flagged `BLOCKED` (with a clear note if the date format itself is unrecognized).
4. **3-Way Purchase Order Match:** If `po_id` is provided, verifies the PO exists, checks `abs(expected_amount - amount) <= 0.01`, and ensures `supplier_id` matches the PO. Missing POs on verified manual entries are `BLOCKED`.
5. **Supplier Master & Beneficiary Lock:** Confirms `supplier_id` exists in `suppliers`. If `locked == 1` and `bank_account` differs from the locked account, blocks with a beneficiary-lock warning.
6. **Rolling 7-Day Budget Cap:** Sums `APPROVED_SANDBOX` invoices from the last 7 days. If `spent + amount > weekly_budget_cap` (and the invoice hasn't already failed), flips status to `BLOCKED`.

---

## 5. Quarantined OCR & Photo Intake (Hindi, Marathi, English)

Real-world Indian invoices are multilingual and messy. `_extract_scan_draft()` in `app/main.py` handles uploads through `/api/invoices/upload`:

1. Saves the uploaded file under `data/uploads/<short-uuid>_<filename>` so the original artifact is preserved for inspection.
2. Attempts local OCR via `pytesseract` + `Pillow` using `eng+hin+mar` (or a caller-supplied `lang_hint`).
3. Extracts candidate invoice numbers (`INV-...`) and currency figures using regex, falling back to `SCAN-<hex>` and `0.0` if unreadable or if OCR libraries aren't installed.
4. Persists the record with `verified=False` and `source="ocr_upload"`, ensuring it lands in **quarantine (`UNVERIFIED`)** rather than auto-paying.

> **Design Principle:** OCR is a *drafting aid*, never a *payment authority*.

---

## 6. Tamper-Evident Audit Logging (SHA-256 Hash Chain)

Every significant action—`UPDATE_BUDGET`, `PROCESS_INVOICE`, `UPLOAD_INVOICE_SCAN`, and `RP1_SCENARIO_REPLAY`—calls `append_audit()` in `app/audit.py`.

* Each entry records a timestamp, action type, structured payload, `prev_hash` (the previous entry's hash, or `"GENESIS"` for the first row), and `entry_hash`.
* Calling `GET /api/audit` (or inspecting `/api/health`) runs `verify_audit_chain()`, recomputing hashes sequentially. If someone edits an old amount or deletes a row directly in SQLite, the chain breaks and reports invalid.

---

## 7. Real-World Walkthroughs & API Payloads

### Health Check

```http
GET /api/health
```

```json
{
  "status": "ok",
  "mode": "SANDBOX_NO_LIVE_MONEY",
  "budget_cap": 50000.0,
  "weekly_spent": 12500.0,
  "audit_chain": { "valid": true, "checked": 6 }
}
```

### Submitting a Manual Invoice

```http
POST /api/invoices
Content-Type: application/json

{
  "invoice_id": "INV-2026-101",
  "po_id": "PO-101",
  "supplier_id": "SUP-001",
  "amount": 12500.0,
  "bank_account": "123456789012",
  "due_date": "2027-01-15"
}
```

### Seeded Master Data

* **Suppliers:** `SUP-001` (Shree Ganesh Traders, `123456789012`, `SBIN0001234`, locked) and `SUP-002` (Mahalaxmi Wholesale, `987654321098`, `HDFC0000987`, locked).
* **Purchase Orders:** `PO-101` (`SUP-001`, `₹12,500.00`), `PO-102` (`SUP-002`, `₹8,000.00`), `PO-103` (`SUP-001`, `₹45,000.00`).
* **Default Weekly Budget Cap:** `₹50,000.00`.

### 5-Case RP-1 Replay Matrix

| # | Invoice ID | PO | Supplier | Amount | Bank Account | Due Date | Expected Outcome |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | `RP1-OK-001` | `PO-101` | `SUP-001` | `12500.0` | `123456789012` | `2027-01-15` | `APPROVED_SANDBOX` |
| 2 | `RP1-OK-001` | `PO-101` | `SUP-001` | `12500.0` | `123456789012` | `2027-01-15` | `BLOCKED` (duplicate) |
| 3 | `RP1-EXPIRED-002` | `PO-102` | `SUP-002` | `8000.0` | `987654321098` | `2025-01-01` | `BLOCKED` (past due) |
| 4 | `RP1-BANKLOCK-003` | `PO-102` | `SUP-002` | `8000.0` | `000000000000` | `2027-01-15` | `BLOCKED` (bank lock) |
| 5 | `RP1-BUDGET-004` | `PO-103` | `SUP-001` | `45000.0` | `123456789012` | `2027-01-15` | `BLOCKED` (weekly cap) |

---

## 8. Setting Up, Running Offline, and Testing on Windows

### One-Command Launcher

```powershell
Unblock-File .\run_offline.ps1
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\run_offline.ps1
```

### Manual Virtual Environment Setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m py_compile app\audit.py app\rules_gate.py app\main.py
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

### Repeatable Test Run

Because duplicate blocking is intentional, reset the local SQLite WAL files before re-running the replay test (or wire a temp DB fixture in CI):

```powershell
Remove-Item .\data\khataguard.db* -ErrorAction SilentlyContinue
python -m pytest tests\test_rp1.py -v
```

### Optional OCR Enablement

1. Install Tesseract OCR with `eng`, `hin`, and `mar` traineddata.
2. Install `Pillow` and `pytesseract` inside `.venv`.

---

## 9. Demo Script, Troubleshooting, and Guardrails

### 30-Second Live Walkthrough

1. Open `http://127.0.0.1:8000` on **Invoice & PO Queue**.
2. Trigger the **5-Case RP-1 Replay** to highlight 1 `APPROVED_SANDBOX` and 4 `BLOCKED` outcomes.
3. Switch to **OCR / Photo Intake**, upload a bill photo, and show it quarantined as `UNVERIFIED`.
4. Open **Audit Log** and point out `VALID` SHA-256 chain verification.

### Common Gotchas

* **All 5 replay items come back `BLOCKED`:** You ran the replay against an existing database. Clear `data\khataguard.db*` and retry.
* **Port 8000 already in use:** Pass `--port 8001` to `uvicorn`.
* **Execution policy error on `.ps1`:** Use `-Scope Process -ExecutionPolicy Bypass` so your machine-wide policy stays untouched.

---

## 10. Field Scenarios: Who Benefits and How

* **Shop Owner (Primary Decision-Maker):** Gets a single calm screen before signing off on supplier payouts, with hard stops on duplicate IDs and drifted bank accounts.
* **Billing Clerk:** Uses the built-in calculator and PO matching to catch ₹10–₹500 rounding slips before they become disputes.
* **Godown / Receiving Staff:** Uploads photographed delivery challans or thermal slips directly into quarantine (`UNVERIFIED`) without accidentally authorizing payments.
* **Auditor / CA / Reviewer:** Exports or inspects the SHA-256 audit chain to verify that past approvals were not silently rewritten after the fact.

---

## 11. Security, Privacy, and Failure-Mode Deep Dive

* **Zero Network Egress Required:** No external fonts, analytics scripts, or payment SDKs are loaded by `static/index.html`.
* **Beneficiary Lock Blast Radius:** Prevents account-takeover-style edits on a supplier's payout coordinates unless explicitly updated in the master table.
* **Graceful OCR Degradation:** Missing Tesseract binaries or unreadable images never crash `/api/invoices/upload`; they degrade cleanly to `UNVERIFIED` with a manual-review note.
* **Known Limitations (Honest Scope):** This RP-1 sandbox does not implement multi-user RBAC, hardware HSM signing, or reconciliation with live bank statements.

---

## 12. Database Schema & Maintenance Playbook

KhataGuard keeps its state in `data/khataguard.db` using SQLite WAL mode:

* `settings` — Key/value configuration (including `weekly_budget_cap`).
* `suppliers` — Master supplier records, bank account numbers, IFSC codes, and `locked` flags.
* `purchase_orders` — Expected PO amounts, supplier bindings, and status (`OPEN`).
* `invoices` — Evaluated invoices, OCR metadata, quarantine flags, statuses, and decision reasons.

## 13. each contributiors works

1. **DhairyaNavale** :- Backend & Integration Lead ,main (integrates all),"app/main.py, app/rules_gate.py, app/audit.py, app/__init__.py, requirements.txt, DB resets/migrations",Direct force-pushes over teammates' unmerged branches
2. **Aditya Patil** :- Frontend Developer,feat/frontend (from dev),static/index.html (and any UI assets/styles you add later),"app/rules_gate.py, app/audit.py, tests/"
3. **Arnav Mhetre** :- Tester / QA,feat/tests (from dev),tests/test_rp1.py (and extra pytest cases/fixtures),"app/rules_gate.py, app/audit.py, static/index.html"
4. **Ayush Yadav** :- Ops & Docs feat/ops-docs (from dev),"README.md", run_offline.ps1, .gitignore, data/uploads/.gitkeep (plus offline demo notes/deck prep)","app/*.py, tests/test_rp1.py"

### Safe Backup & Reset Commands

```powershell
# Snapshot database + WAL artifacts before a risky demo
Copy-Item .\data\khataguard.db* .\data_backup\ -ErrorAction SilentlyContinue

# Clean reset for fresh RP-1 replay
Remove-Item .\data\khataguard.db* -ErrorAction SilentlyContinue
```

---
