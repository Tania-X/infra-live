#!/usr/bin/env python3
"""可观测性：只记结构化事件，不记内容（除非显式打开）。

为什么要单独一个模块：日志的"记什么、记到哪"是一个会反复调整的决定，
散落在各处调用点以后改不动。

默认写到 `.audit/events.jsonl`（不进 Git）。内容默认不落盘：
用户原话里可能有内网 IP、安全组 ID，一旦进日志，日志本身就成了敏感资产。

    INFRA_LIVE_LOG_CONTENT=1   # 显式开启内容记录（会截断到 200 字）
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

LOG_PATH = Path(os.environ.get("INFRA_LIVE_EVENTS", ".audit/events.jsonl"))
LOG_CONTENT = os.environ.get("INFRA_LIVE_LOG_CONTENT") == "1"
MAX_CONTENT = 200


def trace_id() -> str:
    return uuid.uuid4().hex[:12]


def _clip(text: str) -> str:
    return text if len(text) <= MAX_CONTENT else text[:MAX_CONTENT] + "…"


def event(name: str, /, **fields: object) -> None:
    """写一条事件。失败不抛异常——日志坏了不该拖垮业务。"""
    record = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "event": name,
        **fields,
    }
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass


def chat_fields(messages: list[dict], reply: str) -> dict:
    """只有显式开启时才返回内容。"""
    if not LOG_CONTENT:
        return {}
    return {
        "messages": [
            {"role": m["role"], "content": _clip(m["content"])} for m in messages
        ],
        "reply": _clip(reply),
    }
