#!/usr/bin/env python3
"""HTTP 服务：查询 + 提案。

**这个服务里没有 apply，也不应该有。**

执行权在 CI：merge 之后才跑 apply，且只有那条路径持有写凭证。
如果服务也能执行，"审批"就从 merge 变成了点按钮，GitOps 就失效了。
所以这里只做两件事：

    GET  /targets                     有哪些目标（从 envs/ 目录树里看出来）
    GET  /targets/{p}/{r}/{n}         这个目标现在差多少、安不安全
    POST /proposals                   一句话 → 意图 → 新 YAML（可选开 PR）

启动：
    pip install -e ".[service]"
    uvicorn infra_live.service:app --reload
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import chat, intent, llm, model, plan, propose, reader

app = FastAPI(
    title="infra-live",
    version="0.2.0",
    description="用 Git 管理云资源：AI 只提议，Git 审批，CI 执行。本服务不执行。",
)

CURRENT = Path("current.json")


def _split_target(target: str) -> tuple[str, str, str]:
    parts = target.split("/")
    if len(parts) != 3:
        raise HTTPException(400, "target 应该是 provider/region/name")
    return parts[0], parts[1], parts[2]


def _normalise_tool_args(arguments: dict) -> dict:
    """模型给的工具参数可能带多余字段，这里只留意图需要的部分。"""
    if arguments.get("op") == "set":
        rule = arguments.get("rule") or {}
        return {"op": "set", "rule": {k: v for k, v in rule.items() if v is not None}}
    keep = ("direction", "protocol", "ports")
    return {"op": "remove", **{k: arguments[k] for k in keep if arguments.get(k)}}


def _spec_path(provider: str, region: str, name: str) -> Path:
    return Path("envs") / provider / region / f"{name}.yaml"


def _load_spec(provider: str, region: str, name: str) -> dict:
    path = _spec_path(provider, region, name)
    if not path.exists():
        raise HTTPException(404, f"没有这个目标：{path}")
    return model.parse_ruleset(yaml.safe_load(path.read_text(encoding="utf-8")))


def _observe(provider: str, region: str, name: str, live: bool) -> dict:
    if not live:
        return reader.read_fixture(CURRENT)
    if provider != "aliyun":
        raise HTTPException(400, f"live 读取还不支持 provider={provider}")
    try:
        return reader.read_aliyun(name, region)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(502, f"读不到云端现状：{exc}") from None


def _changes(changes: list[dict]) -> list[dict]:
    """把 diff 结果原样返回；里面的规则本身就是普通 dict，可以直接序列化。"""
    return changes


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/targets")
def targets() -> list[dict]:
    result = []
    for path in sorted(Path("envs").rglob("*.yaml")):
        provider, region, name = reader.target_from_path(path)
        result.append({
            "provider": provider,
            "region": region,
            "name": name,
            "path": str(path),
        })
    return result


@app.get("/targets/{provider}/{region}/{name}")
def target(provider: str, region: str, name: str, live: bool = False) -> dict:
    spec = _load_spec(provider, region, name)
    observed = _observe(provider, region, name, live)

    if observed["unsupported"]:
        raise HTTPException(
            409,
            {
                "message": "读取不完整，不能给结论",
                "unsupported": observed["unsupported"],
            },
        )

    changes = model.diff(spec, observed)
    level, findings = plan.judge(changes)
    audit = [plan.judge_rule(rule, existing=True) for rule in observed["rules"]]

    return {
        "target": f"{provider}/{region}/{name}",
        "source": "live" if live else "snapshot",
        "desired": spec["rules"],
        "observed": observed["rules"],
        "changes": _changes(changes),
        "risk": {"level": level, "findings": findings},
        "audit": [{"level": lv, "reason": why} for lv, why in audit],
    }


class ProposalRequest(BaseModel):
    target: str = Field(description="provider/region/name", examples=["aliyun/cn-hangzhou/web-sg"])
    text: str = Field(min_length=1, max_length=500, description="一句话变更")
    open_pr: bool = Field(default=False, description="是否直接开 PR（写 Git，不碰云）")


@app.post("/proposals")
def create_proposal(request: ProposalRequest) -> dict:
    provider, region, name = _split_target(request.target)

    spec = _load_spec(provider, region, name)
    try:
        parsed, updated = propose.build(request.text, spec)
    except ValueError as exc:
        raise HTTPException(422, f"意图不合规：{exc}") from None

    observed = _observe(provider, region, name, live=False)
    changes = model.diff(updated, observed)
    level, findings = plan.judge(changes)

    result = {
        "target": request.target,
        "intent": parsed,
        "yaml": model.dump(updated),
        "changes": _changes(changes),
        "risk": {"level": level, "findings": findings},
    }

    if request.open_pr:
        try:
            result["pr"] = propose.create_pull_request(
                spec_path=str(_spec_path(provider, region, name)),
                content=result["yaml"],
                utterance=request.text,
                parsed_intent=parsed,
                level=level,
            )
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from None

    return result


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000)


class ChatRequest(BaseModel):
    target: str = Field(examples=["aliyun/cn-hangzhou/web-sg"])
    messages: list[ChatMessage] = Field(min_length=1, max_length=20)


@app.post("/chat")
def chat_endpoint(request: ChatRequest) -> dict:
    provider, region, name = _split_target(request.target)
    spec = _load_spec(provider, region, name)
    observed = _observe(provider, region, name, live=False)

    def describe() -> dict:
        if observed["unsupported"]:
            return {
                "target": request.target,
                "unsupported": observed["unsupported"],
                "note": "读取不完整，不要据此下结论",
            }
        changes = model.diff(spec, observed)
        level, findings = plan.judge(changes)
        audit = [plan.judge_rule(rule, existing=True) for rule in observed["rules"]]
        return {
            "target": request.target,
            "desired": spec["rules"],
            "observed": observed["rules"],
            "changes": changes,
            "risk": {"level": level, "findings": findings},
            "audit": [{"level": lv, "reason": why} for lv, why in audit],
        }

    def apply_proposal(arguments: dict) -> dict:
        parsed = intent.parse(_normalise_tool_args(arguments))
        updated = propose.apply_intent(spec, parsed)
        changes = model.diff(updated, observed)
        level, findings = plan.judge(changes)
        return {
            "intent": parsed,
            "yaml": model.dump(updated),
            "changes": changes,
            "risk": {"level": level, "findings": findings},
        }

    try:
        return chat.run(
            [message.model_dump() for message in request.messages],
            describe=describe,
            propose=apply_proposal,
        )
    except llm.MissingKey as exc:
        raise HTTPException(503, str(exc)) from None
