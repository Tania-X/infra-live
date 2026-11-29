#!/usr/bin/env python3
"""所有对大模型的调用都从这里出去。

为什么只留一个出口：换模型、加超时、加日志、做脱敏，只改这一个地方。
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

from . import telemetry, tracing

API = "https://api.deepseek.com/chat/completions"
DEFAULT_MODEL = "deepseek-chat"


class MissingKey(RuntimeError):
    """没有配置模型 key。调用方应该把它翻译成一句人话。"""


def complete(
    messages: list[dict],
    *,
    tools: list[dict] | None = None,
    response_format: dict | None = None,
    temperature: float = 0,
    timeout: int = 60,
) -> dict:
    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        raise MissingKey("缺少 DEEPSEEK_API_KEY（只放环境变量，不要写进文件）")

    payload: dict = {
        "model": os.environ.get("INFRA_LIVE_MODEL", DEFAULT_MODEL),
        "messages": messages,
        "temperature": temperature,
    }
    if tools:
        payload["tools"] = tools
    if response_format:
        payload["response_format"] = response_format

    request = urllib.request.Request(
        API,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
    )
    with telemetry.span(
        "llm.complete", kind="generation", model=payload["model"], input=messages
    ) as local, tracing.generation(
        "llm.complete", model=payload["model"], input=messages
    ) as span:
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = json.load(response)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")[:300]
            span.update(level="ERROR", status_message=f"HTTP {exc.code}")
            raise RuntimeError(f"模型调用失败（HTTP {exc.code}）：{detail}") from None

        message = body["choices"][0]["message"]
        usage = body.get("usage") or {}
        token_usage = {
            "input": usage.get("prompt_tokens") or 0,
            "output": usage.get("completion_tokens") or 0,
        }
        output = message.get("content") or message.get("tool_calls")
        local.set(output=output, usage=token_usage)
        span.update(output=output, usage_details=token_usage)
        return body
