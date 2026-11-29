#!/usr/bin/env python3
"""Langfuse：把一次对话变成一条能回看的 trace。

三条原则：

1. **没配就完全静默。** 没有 `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY`
   时所有函数都是 no-op，离线、测试、CI 都不受影响。
2. **上报是旁路。** 追踪自己炸了不能拖垮业务，所有调用都吞掉异常。
3. **不自己造轮子。** 用 Langfuse 官方 SDK 的 observation 树，不手搓 OTLP。

自托管的话把 `LANGFUSE_HOST` 指到自己的实例（默认是云版）。
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Any

PUBLIC_KEY = "LANGFUSE_PUBLIC_KEY"
SECRET_KEY = "LANGFUSE_SECRET_KEY"
HOST = "LANGFUSE_HOST"

_last_url: str | None = None
_client_instance: Any = None
_client_failed = False


def configured() -> bool:
    return bool(os.environ.get(PUBLIC_KEY) and os.environ.get(SECRET_KEY))


def _client() -> Any:
    global _client_instance, _client_failed
    if _client_instance is not None or _client_failed:
        return _client_instance
    try:
        from langfuse import Langfuse

        _client_instance = Langfuse(
            public_key=os.environ[PUBLIC_KEY],
            secret_key=os.environ[SECRET_KEY],
            host=os.environ.get(HOST) or "https://cloud.langfuse.com",
        )
    except Exception:
        _client_failed = True
    return _client_instance


class _Null:
    def update(self, **_: Any) -> None:
        pass


class _Live:
    def __init__(self, span: Any) -> None:
        self._span = span

    def update(self, **kwargs: Any) -> None:
        try:
            self._span.update(**{k: v for k, v in kwargs.items() if v is not None})
        except Exception:
            pass


@contextmanager
def _observation(**kwargs: Any):
    """建一个 observation 并把它设为当前 span；任何异常都退化成 no-op。"""
    if not configured():
        yield _Null()
        return

    client = _client()
    if client is None:
        yield _Null()
        return

    try:
        manager = client.start_as_current_observation(**kwargs)
        span = manager.__enter__()
    except Exception:
        yield _Null()
        return

    try:
        yield _Live(span)
    finally:
        try:
            manager.__exit__(None, None, None)
        except Exception:
            pass


def trace(name: str, **kwargs: Any):
    return _observation(name=name, as_type="span", **kwargs)


def generation(name: str, **kwargs: Any):
    return _observation(name=name, as_type="generation", **kwargs)


def tool(name: str, **kwargs: Any):
    return _observation(name=name, as_type="tool", **kwargs)


def current_trace_url() -> str | None:
    """当前 trace 在 Langfuse UI 里的地址（没配置时是 None）。"""
    global _last_url
    client = _client()
    if client is None:
        return _last_url
    try:
        _last_url = client.get_trace_url()
    except Exception:
        pass
    return _last_url


def flush() -> None:
    client = _client()
    if client is None:
        return
    try:
        client.flush()
    except Exception:
        pass
