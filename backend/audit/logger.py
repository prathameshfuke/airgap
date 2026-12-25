"""Tamper-evident audit trail: each entry is HMAC-chained to the one before it."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from backend import settings

GENESIS = "0" * 64
_lock = threading.Lock()


def _key() -> bytes:
    try:
        fd = os.open(settings.AUDIT_KEY, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(32))
    except FileExistsError:
        pass
    return settings.AUDIT_KEY.read_bytes()


def _db() -> sqlite3.Connection:
    con = sqlite3.connect(settings.AUDIT_DB, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("CREATE TABLE IF NOT EXISTS log(seq INTEGER PRIMARY KEY, ts TEXT, run_id TEXT, kind TEXT, payload TEXT, prev TEXT, hash TEXT)")
    return con


def _digest(seq: int, ts: str, run_id: str, kind: str, payload: str, prev: str) -> str:
    return hmac.new(_key(), json.dumps([seq, ts, run_id, kind, payload, prev]).encode(), hashlib.sha256).hexdigest()


def record(kind: str, payload: dict, run_id: str = "") -> str:
    # ponytail: one process-wide lock. The workbench is a single process; use BEGIN IMMEDIATE if that changes.
    with _lock:
        con = _db()
        with con:
            last = con.execute("SELECT seq, hash FROM log ORDER BY seq DESC LIMIT 1").fetchone()
            seq, prev = (last["seq"] + 1, last["hash"]) if last else (1, GENESIS)
            ts = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
            body = json.dumps(payload, ensure_ascii=False, default=str)
            digest = _digest(seq, ts, run_id, kind, body, prev)
            con.execute("INSERT INTO log VALUES(?,?,?,?,?,?,?)", (seq, ts, run_id, kind, body, prev, digest))
        con.close()
        return digest


def tail(limit: int = 200) -> list[dict]:
    con = _db()
    rows = [dict(r) | {"payload": json.loads(r["payload"])}
            for r in con.execute("SELECT * FROM log ORDER BY seq DESC LIMIT ?", (limit,))]
    con.close()
    return rows


def finished_runs(limit: int = 5) -> list[list[dict]]:
    """Events of the latest finished runs, oldest first, as they were streamed."""
    con = _db()
    ids = [r["run_id"] for r in con.execute("SELECT run_id FROM log WHERE kind='done' ORDER BY seq DESC LIMIT ?", (limit,))]
    runs = [[{"type": r["kind"], **json.loads(r["payload"])} for r in
             con.execute("SELECT kind, payload FROM log WHERE run_id=? ORDER BY seq", (i,))] for i in reversed(ids)]
    con.close()
    return runs


def verify() -> dict:
    """Recompute the whole chain. Removing entries from the end is only detectable by comparing
    `head` with a copy noted elsewhere, which is why the UI shows it."""
    con = _db()
    prev, expected, bad = GENESIS, 1, None
    for r in con.execute("SELECT * FROM log ORDER BY seq"):
        digest = _digest(r["seq"], r["ts"], r["run_id"], r["kind"], r["payload"], r["prev"])
        if r["seq"] != expected or r["prev"] != prev or not hmac.compare_digest(digest, r["hash"]):
            bad = r["seq"]
            break
        prev, expected = r["hash"], expected + 1
    con.close()
    return {"intact": bad is None, "entries": expected - 1, "first_bad_entry": bad, "head": prev}


def sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else hashlib.sha256(f.read()).hexdigest()
