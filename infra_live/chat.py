#!/usr/bin/env python3
"""对话：模型可以查、可以提议，但不能执行。

这个模块只负责"工具循环"本身，不知道云、不知道文件——
`describe` 和 `propose` 由调用方注入，所以测试里可以换成假的，不花钱。

安全边界很硬：
- 只有两个工具，一个只读（describe_target），一个只产提案（propose_change）
- **没有 apply 工具**。模型想改云，唯一的出路是让人类 merge 一个 PR
"""

from __future__ import annotations

import json
from typing import Callable

from . import llm, telemetry, tracing

MAX_ROUNDS = 4

SYSTEM = """你是一个云防火墙运维助手。

你能做两件事：
1. 用 describe_target 读取这个安全组的期望状态、云端现状、差异和巡检结论
2. 用 propose_change 提出一条规则变更

你不能做的事：执行任何变更。你只能提议，真正的执行要人类 review 并 merge PR。

规则：
- 用户描述不清（"那个跑 Redis 的机器"）、或者你没把握时，先调 describe_target 看现状
- 看完仍然有歧义，就直接反问，不要猜
- 变更一律通过 propose_change 提出，不要自己写 YAML
- 不要声称你执行了变更，也不要答应"马上帮你改"
- describe_target 返回里有两个风险：change_risk 是"这次变更"的风险，audit 是"现状"的风险。两者不同，不要当成矛盾
- 回答用中文，短句
"""

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "describe_target",
            "description": "读取这个安全组的期望状态、云端现状、差异、变更风险（change_risk）和现状巡检（audit）。无参数。",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_change",
            "description": "提出一条规则变更。只产出提案，不执行。",
            "parameters": {
                "type": "object",
                "properties": {
                    "op": {
                        "type": "string",
                        "enum": ["set", "remove"],
                        "description": "set=这个端口组应该是这样；remove=这个端口组不要了",
                    },
                    "rule": {
                        "type": "object",
                        "description": "op=set 时必填",
                        "properties": {
                            "direction": {"type": "string", "enum": ["ingress", "egress"]},
                            "protocol": {
                                "type": "string",
                                "enum": ["tcp", "udp", "icmp", "icmpv6", "gre", "all"],
                            },
                            "ports": {"type": "string", "description": "如 443/443、8000/9000、any"},
                            "peer": {"type": "string", "description": "单个 CIDR"},
                            "action": {"type": "string", "enum": ["accept", "drop"]},
                            "note": {"type": "string"},
                        },
                        "required": ["ports", "peer"],
                    },
                    "direction": {"type": "string", "enum": ["ingress", "egress"]},
                    "protocol": {
                        "type": "string",
                        "enum": ["tcp", "udp", "icmp", "icmpv6", "gre", "all"],
                    },
                    "ports": {"type": "string", "description": "op=remove 时必填"},
                },
                "required": ["op"],
            },
        },
    },
]


def run(
    messages: list[dict],
    *,
    describe: Callable[[], dict],
    propose: Callable[[dict], dict],
) -> dict:
    """跑一轮对话，最多来回 MAX_ROUNDS 次工具调用。"""
    conversation: list[dict] = [{"role": "system", "content": SYSTEM}]
    conversation += [dict(message) for message in messages]

    used: list[str] = []
    proposal: dict | None = None

    for _ in range(MAX_ROUNDS):
        body = llm.complete(conversation, tools=TOOLS)
        message = body["choices"][0]["message"]
        conversation.append(message)

        calls = message.get("tool_calls") or []
        if not calls:
            return {
                "reply": message.get("content") or "",
                "tool_calls": used,
                "proposal": proposal,
            }

        for call in calls:
            name = call["function"]["name"]
            arguments = json.loads(call["function"].get("arguments") or "{}")
            used.append(name)
            with telemetry.span(
                f"tool.{name}", kind="tool", input=arguments
            ) as local, tracing.tool(f"tool.{name}", input=arguments) as span:
                try:
                    if name == "describe_target":
                        result = describe()
                    elif name == "propose_change":
                        result = propose(arguments)
                        proposal = result
                    else:
                        raise ValueError(f"没有这个工具：{name}")
                    content = json.dumps(result, ensure_ascii=False)
                    local.set(output=result)
                    span.update(output=result)
                except ValueError as exc:
                    # 交给模型自己纠正，不要在这里中断对话
                    content = json.dumps({"error": str(exc)}, ensure_ascii=False)
                    local.set(output={"error": str(exc)}, level="WARNING")
                    span.update(output={"error": str(exc)}, level="WARNING")
            conversation.append(
                {"role": "tool", "tool_call_id": call["id"], "content": content}
            )

    return {
        "reply": "（这次没能在限定轮数内得出结论，请把问题说得更具体一点）",
        "tool_calls": used,
        "proposal": proposal,
    }
