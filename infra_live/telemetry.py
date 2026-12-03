#!/usr/bin/env python3
"""追踪：一次对话 = 一棵 span 树，落 SQLite，页面上直接看。

为什么不用 Langfuse 自托管：它背后是 ClickHouse + MinIO + Redis + Postgres，
一套下来几个 G 内存，对"演示可观测性"这件事过重了。这里只保留真正有用的
那部分——**trace / span / 用量 / 耗时**——存储用 SQLite，一个文件。

Langfuse 仍然保留为可选导出（`tracing.py`），配了就把同一棵树也发一份过去。

结构：

    trace  一次对话   目标、输入、回复、工具序列、风险、总耗时
      └ span          子步骤：llm.complete（generation）、tool.xxx（tool）

默认存在 `.audit/traces.db`，不进 Git。
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_DB = ".audit/traces.db"
# 演示够用的上限；写入时顺带清理更早的 trace，避免库无限增长
MAX_TRACES = 500

_current_trace: ContextVar[str | None] = ContextVar("current_trace", default=None)

SCHEMA = """
CREATE TABLE IF NOT EXISTS traces (
    id TEXT PRIMARY KEY,
    at TEXT NOT NULL,
    target TEXT,
    input_preview TEXT,
    reply_preview TEXT,
    tools TEXT,
    risk TEXT,
    has_proposal INTEGER DEFAULT 0,
    latency_ms INTEGER DEFAULT 0,
    error TEXT
);
CREATE TABLE IF NOT EXISTS spans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trace_id TEXT NOT NULL,
    name TEXT NOT NULL,
    type TEXT NOT NULL,
    model TEXT,
    input_json TEXT,
    output_json TEXT,
    usage_json TEXT,
    level TEXT,
    latency_ms INTEGER DEFAULT 0,
    at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_spans_trace ON spans(trace_id);
"""


def _db_path() -> Path:
    return Path(os.environ.get("INFRA_LIVE_TRACES", DEFAULT_DB))


def _connect() -> sqlite3.Connection:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    return conn


def _json(value: Any) -> str | None:
    if value is None:
        return None
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return json.dumps(str(value), ensure_ascii=False)


def _prune(conn: sqlite3.Connection) -> None:
    conn.execute(
        "DELETE FROM traces WHERE id NOT IN"
        " (SELECT id FROM traces ORDER BY at DESC LIMIT ?)",
        (MAX_TRACES,),
    )
    conn.execute("DELETE FROM spans WHERE trace_id NOT IN (SELECT id FROM traces)")


def _clip(text: str | None, limit: int = 300) -> str | None:
    if not text:
        return text
    return text if len(text) <= limit else text[:limit] + "…"


class _TraceHandle:
    def __init__(self, trace_id: str) -> None:
        self.id = trace_id
        self.reply: str | None = None
        self.tools: list[str] = []
        self.risk: str | None = None
        self.has_proposal = False
        self.error: str | None = None


class _SpanHandle:
    def __init__(self) -> None:
        self.output: Any = None
        self.usage: dict | None = None
        self.level: str | None = None

    def set(self, *, output: Any = None, usage: dict | None = None, level: str | None = None) -> None:
        if output is not None:
            self.output = output
        if usage:
            self.usage = usage
        if level:
            self.level = level


@contextmanager
def trace(target: str, messages: list[dict]):
    """开一条 trace。任何异常都照常抛出，但 trace 会带着 error 落库。"""
    trace_id = uuid.uuid4().hex[:16]
    started = time.perf_counter()
    handle = _TraceHandle(trace_id)
    token = _current_trace.set(trace_id)
    error: str | None = None
    try:
        yield handle
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        handle.error = error
        raise
    finally:
        _current_trace.reset(token)
        last_user = next(
            (m["content"] for m in reversed(messages) if m.get("role") == "user"), ""
        )
        try:
            with _connect() as conn:
                conn.execute(
                    "INSERT INTO traces (id, at, target, input_preview, reply_preview, tools,"
                    " risk, has_proposal, latency_ms, error) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (
                        trace_id,
                        datetime.now(timezone.utc).isoformat(timespec="microseconds"),
                        target,
                        _clip(last_user),
                        _clip(handle.reply),
                        json.dumps(handle.tools, ensure_ascii=False),
                        handle.risk,
                        1 if handle.has_proposal else 0,
                        int((time.perf_counter() - started) * 1000),
                        error,
                    ),
                )
                _prune(conn)
        except sqlite3.Error:
            pass


@contextmanager
def span(name: str, *, kind: str = "span", model: str | None = None, input: Any = None):
    """记一个子步骤。没有当前 trace 时是 no-op（比如 CLI 里调模型）。"""
    trace_id = _current_trace.get()
    if not trace_id:
        yield _SpanHandle()
        return

    started = time.perf_counter()
    handle = _SpanHandle()
    try:
        yield handle
    finally:
        try:
            with _connect() as conn:
                conn.execute(
                    "INSERT INTO spans (trace_id, name, type, model, input_json, output_json,"
                    " usage_json, level, latency_ms, at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (
                        trace_id,
                        name,
                        kind,
                        model,
                        _json(input),
                        _json(handle.output),
                        _json(handle.usage),
                        handle.level,
                        int((time.perf_counter() - started) * 1000),
                        datetime.now(timezone.utc).isoformat(timespec="microseconds"),
                    ),
                )
        except sqlite3.Error:
            pass


def recent_traces(limit: int = 20) -> list[dict]:
    try:
        with _connect() as conn:
            rows = conn.execute(
                "SELECT id, at, target, input_preview, reply_preview, tools, risk,"
                " has_proposal, latency_ms, error FROM traces ORDER BY at DESC LIMIT ?",
                (limit,),
            ).fetchall()
    except sqlite3.Error:
        return []
    return [
        {
            "id": row[0],
            "at": row[1],
            "target": row[2],
            "input_preview": row[3],
            "reply_preview": row[4],
            "tools": json.loads(row[5] or "[]"),
            "risk": row[6],
            "has_proposal": bool(row[7]),
            "latency_ms": row[8],
            "error": row[9],
        }
        for row in rows
    ]


def get_trace(trace_id: str) -> dict | None:
    try:
        with _connect() as conn:
            row = conn.execute(
                "SELECT id, at, target, input_preview, reply_preview, tools, risk,"
                " has_proposal, latency_ms, error FROM traces WHERE id = ?",
                (trace_id,),
            ).fetchone()
            spans = conn.execute(
                "SELECT id, name, type, model, input_json, output_json, usage_json,"
                " level, latency_ms, at FROM spans WHERE trace_id = ? ORDER BY id",
                (trace_id,),
            ).fetchall()
    except sqlite3.Error:
        return None
    if not row:
        return None
    return {
        "id": row[0],
        "at": row[1],
        "target": row[2],
        "input_preview": row[3],
        "reply_preview": row[4],
        "tools": json.loads(row[5] or "[]"),
        "risk": row[6],
        "has_proposal": bool(row[7]),
        "latency_ms": row[8],
        "error": row[9],
        "spans": [
            {
                "id": span[0],
                "name": span[1],
                "type": span[2],
                "model": span[3],
                "input": json.loads(span[4]) if span[4] else None,
                "output": json.loads(span[5]) if span[5] else None,
                "usage": json.loads(span[6]) if span[6] else None,
                "level": span[7],
                "latency_ms": span[8],
                "at": span[9],
            }
            for span in spans
        ],
    }
