from pathlib import Path
from fastapi.testclient import TestClient
import pytest

import app.main as main_mod
import app.rules_gate as rules_gate_mod

# Think of this as setting the table before each test
@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # A scratch folder just for this test, so we can make a mess safely
    db_path = tmp_path / "khataguard_test.db"
    uploads_dir = tmp_path / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)

    # Tell the app, "use these pretend locations, not the real ones."
    # Once the test is over, everything gets switched back.
    monkeypatch.setattr(rules_gate_mod, "DB_PATH", db_path, raising=False)
    monkeypatch.setattr(main_mod, "UPLOADS_DIR", uploads_dir, raising=False)

    # If the database needs setting up, do that first
    if hasattr(rules_gate_mod, "init_db"):
        rules_gate_mod.init_db()

    # Here's your client, go test! We'll tidy up when you're done.
    with TestClient(main_mod.app) as test_client:
        yield test_client

# First things first: is anyone home?
def test_health(client: TestClient):
    r = client.get("/api/health")
    assert r.status_code == 200          
    data = r.json()
    assert data["status"] == "ok"        
    # Most important: we're only playing with pretend money
    assert data["mode"] == "SANDBOX_NO_LIVE_MONEY"

# Can someone sneak a payment through by sending it twice? Let's find out.
def test_replay_rp1_first_and_repeat_runs(client: TestClient):
    # Round one: run the batch
    first = client.post("/api/replay-rp1")
    assert first.status_code == 200
    first_data = first.json()
    assert first_data["count"] == 5      # we should hear back about all five

    # Only one should make it past the gate, the other four get turned away
    first_statuses = [x["status"] for x in first_data["results"]]
    assert first_statuses.count("APPROVED_SANDBOX") == 1
    assert first_statuses.count("BLOCKED") == 4

    # Round two: same batch again.
    second = client.post("/api/replay-rp1")
    assert second.status_code == 200
    second_data = second.json()
    second_statuses = [x["status"] for x in second_data["results"]]

    # This time all five get a "no", even the one that passed before
    assert second_statuses == ["BLOCKED"] * 5