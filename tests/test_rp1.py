from pathlib import Path
from fastapi.testclient import TestClient
import pytest

import app.main as main_mod
import app.rules_gate as rules_gate_mod

@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "khataguard_test.db"
    uploads_dir = tmp_path / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(rules_gate_mod, "DB_PATH", db_path, raising=False)
    monkeypatch.setattr(main_mod, "UPLOADS_DIR", uploads_dir, raising=False)

    if hasattr(rules_gate_mod, "init_db"):
        rules_gate_mod.init_db()

    with TestClient(main_mod.app) as test_client:
        yield test_client

def test_health(client: TestClient):
    r = client.get("/api/health")
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "ok"
    assert data["mode"] == "SANDBOX_NO_LIVE_MONEY"

def test_replay_rp1_first_and_repeat_runs(client: TestClient):
    first = client.post("/api/replay-rp1")
    assert first.status_code == 200
    first_data = first.json()
    assert first_data["count"] == 5
    first_statuses = [x["status"] for x in first_data["results"]]
    assert first_statuses.count("APPROVED_SANDBOX") == 1
    assert first_statuses.count("BLOCKED") == 4

    second = client.post("/api/replay-rp1")
    assert second.status_code == 200
    second_data = second.json()
    second_statuses = [x["status"] for x in second_data["results"]]
    assert second_statuses == ["BLOCKED"] * 5