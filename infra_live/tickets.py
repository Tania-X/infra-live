#!/usr/bin/env python3
"""提案（ticket）：一次变更请求的身份证。

为什么需要它：界面上点一下、Git 上一个 PR、CI 里一次执行、台账里一条记录——
这四件事需要一个共同的主键才能串起来。这个主键就是 ticket id。

    p-20261129-001
      ^日期      ^当日序号

状态机（固定，别再加分支）：

    draft ──开 PR──► pr_open ──merge──► merged ──apply──► applied
       └────────────────────────────────────► closed（人关掉 PR）

存 SQLite（`.audit/proposals.db`），和 trace 库一样，一个文件。
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_DB = ".audit/proposals.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS proposals (
    id TEXT PRIMARY KEY,
    at TEXT NOT NULL,
    target TEXT,
    utterance TEXT,
    intent_json TEXT,
    yaml TEXT,
    diff TEXT,
    changes_json TEXT,
    risk TEXT,
    status TEXT NOT NULL DEFAULT 'draft',
    pr_url TEXT,
    branch TEXT,
    trace_id TEXT,
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_proposals_at ON proposals(at DESC);
"""


def _db_path() -> Path:
    return Path(os.environ.get("INFRA_LIVE_PROPOSALS", DEFAULT_DB))


def _connect() -> sqlite3.Connection:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    return conn


def _json(value: Any) -> str | None:
    return None if value is None else json.dumps(value, ensure_ascii=False)


def _row_to_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "at": row["at"],
        "target": row["target"],
        "utterance": row["utterance"],
        "intent": json.loads(row["intent_json"]) if row["intent_json"] else None,
        "yaml": row["yaml"],
        "diff": row["diff"],
        "noop": not bool(row["diff"]),
        "changes": json.loads(row["changes_json"] or "[]"),
        "risk": row["risk"],
        "status": row["status"],
        "pr": row["pr_url"],
        "branch": row["branch"],
        "trace_id": row["trace_id"],
    }


def next_id(conn: sqlite3.Connection) -> str:
    """当日序号：p-YYYYMMDD-NNN。序号在事务里取，避免并发拿到同一个。"""
    day = datetime.now().strftime("%Y%m%d")
    prefix = f"p-{day}-"
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM proposals WHERE id LIKE ?", (prefix + "%",)
    ).fetchone()
    return f"{prefix}{row['n'] + 1:03d}"


def create(
    *,
    target: str,
    utterance: str,
    intent: dict,
    yaml: str,
    diff: str,
    changes: list[dict],
    risk: str,
    trace_id: str | None = None,
) -> dict:
    now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    with _connect() as conn:
        conn.row_factory = sqlite3.Row
        ticket_id = next_id(conn)
        conn.execute(
            "INSERT INTO proposals (id, at, target, utterance, intent_json, yaml, diff,"
            " changes_json, risk, status, trace_id, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                ticket_id,
                now,
                target,
                utterance,
                _json(intent),
                yaml,
                diff,
                _json(changes),
                risk,
                "draft",
                trace_id,
                now,
            ),
        )
        row = conn.execute("SELECT * FROM proposals WHERE id = ?", (ticket_id,)).fetchone()
    return _row_to_dict(row)


def get(ticket_id: str) -> dict | None:
    with _connect() as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM proposals WHERE id = ?", (ticket_id,)).fetchone()
    return _row_to_dict(row) if row else None


def list_all(limit: int = 50) -> list[dict]:
    with _connect() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM proposals ORDER BY at DESC, id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [_row_to_dict(row) for row in rows]


def attach_pr(ticket_id: str, pr_url: str, branch: str) -> None:
    now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    with _connect() as conn:
        conn.execute(
            "UPDATE proposals SET status = 'pr_open', pr_url = ?, branch = ?, updated_at = ?"
            " WHERE id = ?",
            (pr_url, branch, now, ticket_id),
        )


def set_status(ticket_id: str, status: str) -> None:
    now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    with _connect() as conn:
        conn.execute(
            "UPDATE proposals SET status = ?, updated_at = ? WHERE id = ?",
            (status, now, ticket_id),
        )
