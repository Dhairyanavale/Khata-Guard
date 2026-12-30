import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "khataguard.db"
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn

def init_audit_db() -> None:
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                action TEXT NOT NULL,
                actor TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                prev_hash TEXT NOT NULL,
                entry_hash TEXT NOT NULL
            )
            """
        )
        conn.commit()

def _compute_hash(ts: str, action: str, actor: str, payload_json: str, prev_hash: str) -> str:
    raw = f"{ts}|{action}|{actor}|{payload_json}|{prev_hash}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()

def append_audit(action: str, payload: Dict[str, Any], actor: str = "system") -> Dict[str, Any]:
    init_audit_db()
    ts = datetime.now(timezone.utc).isoformat()
    payload_json = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    with get_conn() as conn:
        row = conn.execute(
            "SELECT entry_hash FROM audit_log ORDER BY id DESC LIMIT 1"
        ).fetchone()
        prev_hash = row["entry_hash"] if row else "0" * 64
        entry_hash = _compute_hash(ts, action, actor, payload_json, prev_hash)
        cur = conn.execute(
            """
            INSERT INTO audit_log (ts, action, actor, payload_json, prev_hash, entry_hash)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (ts, action, actor, payload_json, prev_hash, entry_hash),
        )
        conn.commit()
        return {
            "id": cur.lastrowid,
            "ts": ts,
            "action": action,
            "actor": actor,
            "payload": payload,
            "prev_hash": prev_hash,
            "entry_hash": entry_hash,
        }

def get_audit_log(limit: int = 100) -> List[Dict[str, Any]]:
    init_audit_db()
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]

def verify_audit_chain() -> Dict[str, Any]:
    init_audit_db()
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM audit_log ORDER BY id ASC").fetchall()
    expected_prev = "0" * 64
    for r in rows:
        if r["prev_hash"] != expected_prev:
            return {"valid": False, "broken_at_id": r["id"], "total": len(rows)}
        recomputed = _compute_hash(
            r["ts"], r["action"], r["actor"], r["payload_json"], r["prev_hash"]
        )
        if recomputed != r["entry_hash"]:
            return {"valid": False, "broken_at_id": r["id"], "total": len(rows)}
        expected_prev = r["entry_hash"]
    return {"valid": True, "total": len(rows)}