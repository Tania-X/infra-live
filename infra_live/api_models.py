#!/usr/bin/env python3
"""和前端之间的契约：请求与响应的形状。

这些模型不是为了"更严谨"，是为了让 `/openapi.json` 有内容——
前端可以据此生成 TypeScript 类型，不用对着 JSON 猜。

约定：
- 字段一律 snake_case（和 Python 一致），前端自己做 camelCase 转换
- `changes` 是以 `kind` 为判别键的联合类型
- 错误一律是 `{"error": {"code", "message", "details"}}`
"""

from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field

Direction = Literal["ingress", "egress"]
Protocol = Literal["tcp", "udp", "icmp", "icmpv6", "gre", "all"]
Action = Literal["accept", "drop"]
Level = Literal["低", "中", "高", "禁止合并"]


class RuleOut(BaseModel):
    direction: Direction
    protocol: Protocol
    ports: str = Field(examples=["443/443", "any"])
    peer: str = Field(examples=["203.0.113.0/24"])
    action: Action
    note: str = ""


class AddChange(BaseModel):
    kind: Literal["add"]
    rule: RuleOut
    position: int


class RemoveChange(BaseModel):
    kind: Literal["remove"]
    rule: RuleOut
    position: int


class ModifyChange(BaseModel):
    kind: Literal["modify"]
    before: RuleOut
    after: RuleOut


class ReorderChange(BaseModel):
    kind: Literal["reorder"]
    before: list[RuleOut]
    after: list[RuleOut]


ChangeOut = Annotated[
    Union[AddChange, RemoveChange, ModifyChange, ReorderChange],
    Field(discriminator="kind"),
]


class RiskOut(BaseModel):
    level: Level
    findings: list[str]


class AuditFindingOut(BaseModel):
    level: Level
    reason: str


class HealthOut(BaseModel):
    status: str


class TargetSummary(BaseModel):
    provider: str
    region: str
    name: str
    path: str


class TargetDetail(BaseModel):
    target: str = Field(examples=["aliyun/cn-hangzhou/web-sg"])
    source: Literal["snapshot", "live"]
    desired: list[RuleOut]
    observed: list[RuleOut]
    changes: list[ChangeOut]
    risk: RiskOut
    audit: list[AuditFindingOut]


class ProposalOut(BaseModel):
    ticket_id: str | None = Field(default=None, description="提案的身份证")
    noop: bool = Field(default=False, description="提案和 Git 现有内容一致，不会产生文件变更")
    intent: dict = Field(description="已过 schema 校验的意图")
    yaml: str = Field(description="这份提案会写入的完整 YAML")
    diff: str = Field(description="统一 diff：当前文件 → 提案文件")
    changes: list[ChangeOut]
    risk: RiskOut
    pr: str | None = Field(default=None, description="open_pr=true 时返回 PR 链接")
    pr_error: str | None = Field(default=None, description="开 PR 失败时的原因")


class ProposalResponse(ProposalOut):
    target: str
    ticket_id: str | None = Field(default=None, description="提案的身份证")


class ChatMessageIn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000)


class ChatRequest(BaseModel):
    target: str = Field(examples=["aliyun/cn-hangzhou/web-sg"])
    messages: list[ChatMessageIn] = Field(min_length=1, max_length=20)
    open_pr: bool = Field(default=False, description="模型给出提案后，直接开 PR")


class ChatOut(BaseModel):
    reply: str
    tool_calls: list[str] = Field(description="这次用到的工具名，按顺序")
    proposal: ProposalOut | None = None
    trace_id: str | None = Field(default=None, description="本地 trace id，可在 /traces 里看")
    trace_url: str | None = Field(default=None, description="配了 Langfuse 时给出 trace 链接")


class ErrorBody(BaseModel):
    class Error(BaseModel):
        code: int
        message: str
        details: dict | list | None = None

    error: Error


class ProposalRequest(BaseModel):
    model_config = ConfigDict(json_schema_extra={
        "examples": [{"target": "aliyun/cn-hangzhou/web-sg", "text": "把 443 收窄到公司网段", "open_pr": False}]
    })

    target: str = Field(examples=["aliyun/cn-hangzhou/web-sg"])
    text: str = Field(min_length=1, max_length=500)
    open_pr: bool = Field(default=False, description="是否直接开 PR（写 Git，不碰云）")


class ReconcileEvent(BaseModel):
    at: str
    target: str
    spec: str | None = None
    policy: str | None = None
    decision: str
    drift: dict[str, int] | None = None
    risk: str | None = None
    result: str | None = None
    applied: int | None = None


class GovernanceTarget(BaseModel):
    target: str
    drift: dict[str, int]
    risk: Level
    converged: bool
    last: ReconcileEvent | None = None


class Governance(BaseModel):
    targets: list[GovernanceTarget]
    recent: list[ReconcileEvent]


class SpanOut(BaseModel):
    id: int
    name: str
    type: str = Field(description="generation / tool / span")
    model: str | None = None
    input: object | None = None
    output: object | None = None
    usage: dict | None = None
    level: str | None = None
    latency_ms: int
    at: str


class TraceSummary(BaseModel):
    id: str
    at: str
    target: str | None = None
    input_preview: str | None = None
    reply_preview: str | None = None
    tools: list[str]
    risk: str | None = None
    has_proposal: bool
    latency_ms: int
    error: str | None = None


class TraceDetail(TraceSummary):
    spans: list[SpanOut]


class TicketSummary(BaseModel):
    id: str
    noop: bool = Field(default=False, description="这份提案不会改动文件")
    at: str
    target: str | None = None
    utterance: str | None = None
    risk: str | None = None
    status: Literal["draft", "pr_open", "merged", "applied", "closed"]
    pr: str | None = None
    repo: str | None = None
    trace_id: str | None = None


class TicketDetail(TicketSummary):
    intent: dict | None = None
    yaml: str | None = None
    diff: str | None = None
    changes: list[ChangeOut] = []
    investigation: dict | None = None
    result: dict | None = None
    merged_sha: str | None = None
    merged_by: str | None = None
    merged_at: str | None = None
