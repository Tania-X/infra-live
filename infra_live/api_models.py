#!/usr/bin/env python3
"""和前端之间的契约：请求与响应的形状。

这些模型不是为了"更严谨"，是为了让 `/openapi.json` 有内容——
前端可以据此生成 TypeScript 类型，不用对着 JSON 猜。

约定：

- 字段一律 snake_case（和 Python 一致），前端自己做 camelCase 转换
- `changes` 是以 `kind` 为判别键的联合类型
- 错误一律是 `{"error": {"code", "message", "details"}}`
- **响应模型 `extra="forbid"`**：handler 多返回了字段会直接 500，而不是静默丢弃。
  之前 `pr` / `ticket_id` / `repo` 三次被响应模型吃掉，都是因为默认行为是"丢"。
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field

Direction = Literal["ingress", "egress"]
Protocol = Literal["tcp", "udp", "icmp", "icmpv6", "gre", "all"]
Action = Literal["accept", "drop"]
Level = Literal["低", "中", "高", "禁止合并"]
TicketStatus = Literal["draft", "pr_open", "merged", "applied", "closed"]


class StrictModel(BaseModel):
    """响应模型：多出来的字段是错误，不是噪音。"""

    model_config = ConfigDict(extra="forbid")


class RuleOut(StrictModel):
    direction: Direction = Field(description="ingress=入方向，egress=出方向")
    protocol: Protocol
    ports: str = Field(examples=["443/443", "any"], description="单端口或区间；ICMP 为 any")
    peer: str = Field(examples=["203.0.113.0/24"], description="对端：入方向是来源，出方向是目的")
    action: Action
    note: str = ""


class AddChange(StrictModel):
    kind: Literal["add"]
    rule: RuleOut
    position: int


class RemoveChange(StrictModel):
    kind: Literal["remove"]
    rule: RuleOut
    position: int


class ModifyChange(StrictModel):
    kind: Literal["modify"]
    before: RuleOut
    after: RuleOut


class ReorderChange(StrictModel):
    kind: Literal["reorder"]
    before: list[RuleOut]
    after: list[RuleOut]


ChangeOut = Annotated[
    Union[AddChange, RemoveChange, ModifyChange, ReorderChange],
    Field(discriminator="kind"),
]


class RiskOut(StrictModel):
    level: Level
    findings: list[str] = Field(description="每条风险一句话，可能为空（无风险）")


class AuditFindingOut(StrictModel):
    level: Level
    reason: str


class HealthOut(StrictModel):
    status: str


class TargetSummary(StrictModel):
    provider: str
    region: str
    name: str
    path: str = Field(description="期望状态文件路径")


class TargetDetail(StrictModel):
    target: str = Field(examples=["aliyun/cn-hangzhou/web-sg"])
    source: Literal["snapshot", "live"] = Field(description="snapshot=本地快照；live=刚读的云端")
    snapshot_at: str | None = Field(default=None, description="快照文件时间（UTC），source=snapshot 时有值")
    desired: list[RuleOut] = Field(description="Git 里的期望状态")
    observed: list[RuleOut] = Field(description="云端现状")
    changes: list[ChangeOut] = Field(description="期望 vs 现状的差异")
    risk: RiskOut = Field(description="这些差异的风险")
    audit: list[AuditFindingOut] = Field(description="现状本身的风险（和差异无关）")


class ProposalOut(StrictModel):
    ticket_id: str | None = Field(default=None, description="提案的身份证，形如 p-20261130-001")
    noop: bool = Field(default=False, description="提案和 Git 现有内容一致，不会产生文件变更")
    intent: dict[str, Any] = Field(description="模型输出的意图，已过 schema 校验")
    yaml: str = Field(description="这份提案会写入的完整 YAML")
    diff: str = Field(description="统一 diff：当前文件 → 提案文件")
    changes: list[ChangeOut] = Field(description="提案 vs 云端的差异")
    risk: RiskOut
    pr: str | None = Field(default=None, description="open_pr=true 时返回 PR 链接")
    pr_error: str | None = Field(default=None, description="开 PR 失败时的原因")


class ProposalResponse(ProposalOut):
    target: str


class ChatMessageIn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000)


class ChatRequest(BaseModel):
    target: str = Field(examples=["aliyun/cn-hangzhou/web-sg"])
    messages: list[ChatMessageIn] = Field(min_length=1, max_length=20)
    open_pr: bool = Field(default=False, description="模型给出提案后，直接开 PR")


class ChatOut(StrictModel):
    reply: str
    tool_calls: list[str] = Field(description="这次用到的工具名，按顺序")
    proposal: ProposalOut | None = None
    trace_id: str | None = Field(default=None, description="本地 trace id，可在 /traces 里看")
    trace_url: str | None = Field(default=None, description="配了 Langfuse 时给出 trace 链接")


class ErrorBody(BaseModel):
    class Error(BaseModel):
        code: int
        message: str
        details: Any | None = None

    error: Error


class ProposalRequest(BaseModel):
    model_config = ConfigDict(json_schema_extra={
        "examples": [{"target": "aliyun/cn-hangzhou/web-sg", "text": "把 443 收窄到公司网段", "open_pr": False}]
    })

    target: str = Field(examples=["aliyun/cn-hangzhou/web-sg"])
    text: str = Field(min_length=1, max_length=500)
    open_pr: bool = Field(default=False, description="是否直接开 PR（写 Git，不碰云）")


class ReconcileEvent(StrictModel):
    at: str
    event: str | None = Field(default=None, description="总是 reconcile")
    target: str | None = None
    cloud: str | None = Field(default=None, description="这次读的数据源")
    spec: str | None = None
    policy: str | None = None
    decision: str = Field(description="converged / report / heal / refused-* / throttled")
    drift: dict[str, int] | None = None
    risk: str | None = None
    result: str | None = None
    applied: int | None = None
    duration_ms: int | None = None


class GovernanceTarget(StrictModel):
    target: str
    drift: dict[str, int] = Field(description="add/remove/modify/reorder 各几处")
    risk: Level
    converged: bool
    last: ReconcileEvent | None = Field(default=None, description="台账里这个目标最近一次对账")


class Governance(StrictModel):
    targets: list[GovernanceTarget]
    recent: list[ReconcileEvent]


class SpanOut(StrictModel):
    id: int
    name: str
    type: str = Field(description="generation / tool / span")
    model: str | None = None
    input: Any | None = Field(default=None, description="任意 JSON：模型输入或工具入参")
    output: Any | None = Field(default=None, description="任意 JSON：模型输出或工具返回")
    usage: dict[str, int] | None = Field(default=None, description="token 用量，只有 generation 有")
    level: str | None = None
    latency_ms: int
    at: str


class TraceSummary(StrictModel):
    id: str
    at: str
    target: str | None = None
    input_preview: str | None = Field(default=None, description="用户那句话，截断到 300 字")
    reply_preview: str | None = None
    tools: list[str]
    risk: str | None = None
    has_proposal: bool
    latency_ms: int
    error: str | None = None


class TraceDetail(TraceSummary):
    spans: list[SpanOut]


class TicketSummary(StrictModel):
    id: str
    noop: bool = Field(default=False, description="这份提案不会改动文件")
    at: str
    target: str | None = None
    utterance: str | None = Field(default=None, description="用户原话")
    risk: str | None = None
    status: TicketStatus
    pr: str | None = None
    repo: str | None = Field(default=None, description="PR 在哪个仓库")
    branch: str | None = None
    trace_id: str | None = None


class TicketDetail(TicketSummary):
    intent: dict[str, Any] | None = None
    yaml: str | None = None
    diff: str | None = None
    changes: list[ChangeOut] = []
    investigation: dict[str, Any] | None = Field(default=None, description="生成提案时看到的现状摘要")
    result: dict[str, Any] | None = Field(default=None, description="apply 的回执")
    merged_sha: str | None = None
    merged_by: str | None = None
    merged_at: str | None = None
