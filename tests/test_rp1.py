import io
from pathlib import Path
from fastapi.testclient import TestClient
from PIL import Image
import pytest

import app.main as main_mod
import app.rules_gate as rules_gate_mod

# Makes a tiny 16x16 white PNG in memory so we can test uploads without saving a real file.
def _tiny_png_bytes() -> bytes:
    buf = io.BytesIO()  # empty memory buffer acting like a file
    Image.new("RGB", (16, 16), color="white").save(buf, format="PNG")
    return buf.getvalue()  # returns the raw PNG bytes

# Sets up a fresh test database and upload folder before every test so real data stays untouched.
@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "khataguard_test.db"
    uploads_dir = tmp_path / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)  # creates the temp uploads folder

    monkeypatch.setattr(rules_gate_mod, "DB_PATH", db_path, raising=False)  # redirects DB writes to temp DB
    monkeypatch.setattr(main_mod, "UPLOAD_DIR", uploads_dir, raising=False)

    if hasattr(rules_gate_mod, "init_db"):  # checks if init_db exists before calling it
        rules_gate_mod.init_db()

    with TestClient(main_mod.app) as test_client:
        yield test_client  # hands the client to the test function

# Checks that the server is alive and running in safe sandbox mode.
def test_health(client: TestClient):
    r = client.get("/api/health")  # calls the health endpoint
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "ok"  # confirms app status is ok
    assert data["mode"] == "SANDBOX_NO_LIVE_MONEY"

# Checks the RP-1 replay batch once, then again to prove duplicates get blocked.
def test_replay_rp1_first_and_repeat_runs(client: TestClient):
    first = client.post("/api/replay-rp1")
    assert first.status_code == 200
    first_data = first.json() 
    assert first_data["count"] == 5  # checks all 5 sample items were processed
    first_statuses = [x["status"] for x in first_data["results"]]
    assert first_statuses.count("APPROVED_SANDBOX") == 1  # checks 1 valid item was approved
    assert first_statuses.count("BLOCKED") == 4  # checks 4 risky/invalid items were blocked

    second = client.post("/api/replay-rp1")  # second replay with the same batch
    assert second.status_code == 200 
    second_data = second.json()
    second_statuses = [x["status"] for x in second_data["results"]]
    assert second_statuses == ["BLOCKED"] * 5  # proves repeat run blocks all 5 items

# Checks upload flagging, manual approval, and CSV audit export end to end.
def test_upload_quarantine_approve_and_csv_export(client: TestClient):
    files = {"file": ("bill.png", _tiny_png_bytes(), "image/png")}  # builds multipart upload payload
    up = client.post("/api/invoices/upload", files=files, data={"lang_hint": "auto", "po_id": "PO-101"})
    assert up.status_code == 200 
    up_data = up.json()
    assert up_data["status"] in {"UNVERIFIED", "BLOCKED"}  # confirms it was held/blocked, not auto-approved
    assert "Amount mismatch" in up_data["reason"]

    inv_id = up_data["invoice_id"]  # grabs the created invoice ID
    appr = client.post(f"/api/invoices/{inv_id}/approve", json={"note": "Verified by owner"})  # approves after review
    assert appr.status_code == 200
    assert appr.json()["status"] == "APPROVED_SANDBOX"  # confirms invoice moved to approved sandbox state

    csv_res = client.get("/api/audit/export.csv")  # downloads audit CSV export
    assert csv_res.status_code == 200  # checks export succeeded
    assert "text/csv" in csv_res.headers["content-type"] 
    assert "entry_hash" in csv_res.text