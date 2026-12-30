"""Hash-chained audit ledger: every entry commits to the one before it.

Tampering with a payload, re-ordering entries or deleting a row breaks the chain
and is reported by :func:`verify_ledger` together with the first broken sequence.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3

from .util import utcnow

GENESIS = "0" * 64


def compute_hash(prev_hash: str, seq: int, kind: str, payload_json: str, created_at: str) -> str:
    material = f"{prev_hash}|{seq}|{kind}|{payload_json}|{created_at}".encode("utf-8")
    return hashlib.sha256(material).hexdigest()


def append_ledger(conn: sqlite3.Connection, run_id: str, kind: str, payload: dict) -> dict:
    last = conn.execute(
        "SELECT seq, hash FROM ledger WHERE run_id = ? ORDER BY seq DESC LIMIT 1", (run_id,)
    ).fetchone()
    seq = (last["seq"] + 1) if last else 1
    prev_hash = last["hash"] if last else GENESIS
    payload_json = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    created_at = utcnow()
    digest = compute_hash(prev_hash, seq, kind, payload_json, created_at)
    conn.execute(
        "INSERT INTO ledger (run_id, seq, kind, payload, created_at, prev_hash, hash) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (run_id, seq, kind, payload_json, created_at, prev_hash, digest),
    )
    return {
        "run_id": run_id, "seq": seq, "kind": kind, "payload": json.loads(payload_json),
        "created_at": created_at, "prev_hash": prev_hash, "hash": digest,
    }


def list_ledger(conn: sqlite3.Connection, run_id: str, after: int = 0) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM ledger WHERE run_id = ? AND seq > ? ORDER BY seq", (run_id, after)
    ).fetchall()
    return [
        {
            "run_id": row["run_id"], "seq": row["seq"], "kind": row["kind"],
            "payload": json.loads(row["payload"]), "created_at": row["created_at"],
            "prev_hash": row["prev_hash"], "hash": row["hash"],
        }
        for row in rows
    ]


def verify_ledger(conn: sqlite3.Connection, run_id: str) -> dict:
    rows = conn.execute("SELECT * FROM ledger WHERE run_id = ? ORDER BY seq", (run_id,)).fetchall()
    prev_hash = GENESIS
    expected_seq = 1
    for row in rows:
        if row["seq"] != expected_seq or row["prev_hash"] != prev_hash:
            return {"valid": False, "entries": len(rows), "broken_at": row["seq"]}
        recomputed = compute_hash(row["prev_hash"], row["seq"], row["kind"], row["payload"], row["created_at"])
        if recomputed != row["hash"]:
            return {"valid": False, "entries": len(rows), "broken_at": row["seq"]}
        prev_hash = row["hash"]
        expected_seq += 1
    return {"valid": True, "entries": len(rows), "broken_at": None}
