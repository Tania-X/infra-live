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
    investigation_json TEXT,
    result_json TEXT,
    merged_sha TEXT,
    merged_by TEXT,
    merged_at TEXT,
    repo TEXT,
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_proposals_at ON proposals(at DESC);
"""


def _db_path() -> Path:
    return Path(os.environ.get("INFRA_LIVE_PROPOSALS", DEFAULT_DB))


# 已有的库不会因为 CREATE TABLE IF NOT EXISTS 就多出新列，得手动补
_EXTRA_COLUMNS = {
    "investigation_json": "TEXT",
    "result_json": "TEXT",
    "merged_sha": "TEXT",
    "merged_by": "TEXT",
    "merged_at": "TEXT",
    "repo": "TEXT",
}


def _connect() -> sqlite3.Connection:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    existing = {row[1] for row in conn.execute("PRAGMA table_info(proposals)")}
    for name, decl in _EXTRA_COLUMNS.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE proposals ADD COLUMN {name} {decl}")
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
        "investigation": json.loads(row["investigation_json"]) if row["investigation_json"] else None,
        "result": json.loads(row["result_json"]) if row["result_json"] else None,
        "merged_sha": row["merged_sha"],
        "merged_by": row["merged_by"],
        "merged_at": row["merged_at"],
        "repo": row["repo"],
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
    investigation: dict | None = None,
) -> dict:
    now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    # 没有文件变更的提案不会有 PR，直接关掉，不占「草稿」。
    # 记录仍然保留（noop 由 diff 是否为空推导），便于事后审计。
    status = "closed" if not diff else "draft"
    with _connect() as conn:
        conn.row_factory = sqlite3.Row
        ticket_id = next_id(conn)
        conn.execute(
            "INSERT INTO proposals (id, at, target, utterance, intent_json, yaml, diff,"
            " changes_json, risk, status, trace_id, investigation_json, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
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
                status,
                trace_id,
                _json(investigation),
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


def set_pr(ticket_id: str, pr_url: str, branch: str, repo: str | None) -> None:
    """只挂 PR 链接，不动状态——留给后面的回执决定状态。"""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with _connect() as conn:
        conn.execute(
            "UPDATE proposals SET pr_url = ?, branch = ?, repo = ?, updated_at = ?"
            " WHERE id = ?",
            (pr_url, branch, repo, now, ticket_id),
        )


def record_result(ticket_id: str, status: str | None, result: dict) -> None:
    """执行回执：apply 干了什么、成没成。status 为 None 表示只记结果、不改状态。"""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with _connect() as conn:
        if status is None:
            conn.execute(
                "UPDATE proposals SET result_json = ?, updated_at = ? WHERE id = ?",
                (_json(result), now, ticket_id),
            )
        else:
            conn.execute(
                "UPDATE proposals SET status = ?, result_json = ?, updated_at = ? WHERE id = ?",
                (status, _json(result), now, ticket_id),
            )


def record_merge(ticket_id: str, sha: str | None, by: str | None, at: str | None) -> None:
    """审批留痕：谁、什么时候、合入的哪个 commit。"""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with _connect() as conn:
        conn.execute(
            "UPDATE proposals SET status = 'merged', merged_sha = ?, merged_by = ?,"
            " merged_at = ?, updated_at = ? WHERE id = ?",
            (sha, by, at, now, ticket_id),
        )


def set_status(ticket_id: str, status: str) -> None:
    now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    with _connect() as conn:
        conn.execute(
            "UPDATE proposals SET status = ?, updated_at = ? WHERE id = ?",
            (status, now, ticket_id),
        )
