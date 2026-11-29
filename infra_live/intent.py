#!/usr/bin/env python3
"""意图（Intent）—— 模型唯一被允许产出的东西。

这里只做一件事：**把"模型说了什么"约束成一个固定的形状**。

    形状由 Pydantic 定义 → 导出 JSON Schema → 可以喂给支持结构化输出的模型
    值仍然交给 model.parse_rule / parse_ports 归一化 → 规范形只有一处定义

两层各管一段，别混：
    Pydantic 管形状：字段名、枚举、多余字段、类型
    model 管语义：端口区间、CIDR 掩码、协议与端口是否匹配
"""

from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from . import model

Direction = Literal["ingress", "egress"]
Protocol = Literal["tcp", "udp", "icmp", "icmpv6", "gre", "all"]
Action = Literal["accept", "drop"]


class RulePayload(BaseModel):
    """一条规则的形状。多一个字段就拒绝。"""

    model_config = ConfigDict(extra="forbid")

    direction: Direction = "ingress"
    protocol: Protocol = "tcp"
    ports: str = Field(min_length=1, max_length=16)
    peer: str = Field(min_length=1, max_length=64)
    action: Action = "accept"
    note: str = Field(default="", max_length=64)


class SetIntent(BaseModel):
    """这个端口的规则应该是这样（有则替换，无则新增）。"""

    model_config = ConfigDict(extra="forbid")

    op: Literal["set"]
    rule: RulePayload


class RemoveIntent(BaseModel):
    """这个端口的规则不要了。按端口组删，不需要给网段。"""

    model_config = ConfigDict(extra="forbid")

    op: Literal["remove"]
    direction: Direction = "ingress"
    protocol: Protocol = "tcp"
    ports: str = Field(min_length=1, max_length=16)


Intent = Annotated[Union[SetIntent, RemoveIntent], Field(discriminator="op")]

_adapter: TypeAdapter = TypeAdapter(Intent)


def schema() -> dict:
    """给模型用的 JSON Schema。支持结构化输出的 API 可以直接吃这个。"""
    return _adapter.json_schema()


def parse(raw: object) -> dict:
    """校验形状，再把值归一化。形状不对就报错，不猜。"""
    if not isinstance(raw, dict):
        raise ValueError("意图必须是一个 JSON 对象")

    try:
        parsed = _adapter.validate_python(raw)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"]) or "(根)"
        raise ValueError(f"意图不合规：{where} —— {first['msg']}") from None

    if isinstance(parsed, SetIntent):
        return {"op": "set", "rule": model.parse_rule(parsed.rule.model_dump())}

    return {
        "op": "remove",
        "direction": parsed.direction,
        "protocol": parsed.protocol,
        "ports": model.parse_ports(parsed.ports),
    }
