#!/usr/bin/env python3
"""HTTP 服务：查询、对话、提案。

**这个服务里没有 apply，也不应该有。**

执行权在 CI：merge 之后才跑 apply，且只有那条路径持有写凭证。
如果服务也能执行，"审批"就从 merge 变成了点按钮，GitOps 就失效了。

接口契约见 `infra_live/api_models.py`，人类可读版在 `docs/api.md`。
启动：
    infra-live serve
    # 或 uvicorn infra_live.service:app --reload
"""

from __future__ import annotations

import difflib
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml
from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import chat, github_pr, intent, llm, model, obs, plan, propose, reader, telemetry, tickets, tracing
from .api_models import (
    Governance,
    SpanOut,
    TraceDetail,
    TraceSummary,
    ReconcileEvent,
    ChatOut,
    ChatRequest,
    HealthOut,
    ProposalOut,
    ProposalRequest,
    ProposalResponse,
    TargetDetail,
    TargetSummary,
    TicketDetail,
    TicketSummary,
)

app = FastAPI(
    title="infra-live",
    version="0.5.0",
    description="用 Git 管理云资源：AI 只提议，Git 审批，CI 执行。本服务不执行。",
)

# 数据和界面未必在同一个目录：INFRA_LIVE_ROOT 指向"被管理的仓库"，
# 公开仓继续放代码和界面。默认当前目录，行为不变。
ROOT = Path(os.environ.get("INFRA_LIVE_ROOT", "."))
CURRENT = ROOT / "current.json"
LEDGER = ROOT / ".audit" / "reconcile.jsonl"

# 所有错误都长一个样：{"error": {"code", "message", "details"}}
ERROR_RESPONSES = {
    400: {"model": dict, "description": "请求不合法"},
    404: {"model": dict, "description": "目标不存在"},
    409: {"model": dict, "description": "读取不完整，不能给结论"},
    422: {"model": dict, "description": "意图不合规"},
    502: {"model": dict, "description": "云端读取失败"},
    503: {"model": dict, "description": "缺少模型或 GitHub 凭证"},
}


@app.exception_handler(HTTPException)
async def _http_error(_: Request, exc: HTTPException) -> JSONResponse:
    detail = exc.detail
    if isinstance(detail, dict):
        message = str(detail.get("message", "请求失败"))
        details = {k: v for k, v in detail.items() if k != "message"} or None
    else:
        message, details = str(detail), None
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"code": exc.status_code, "message": message, "details": details}},
    )


@app.exception_handler(RequestValidationError)
async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": 422,
                "message": "请求格式不对",
                "details": jsonable_encoder(exc.errors()),
            }
        },
    )


def _split_target(target: str) -> tuple[str, str, str]:
    parts = target.split("/")
    if len(parts) != 3:
        raise HTTPException(400, "target 应该是 provider/region/name")
    return parts[0], parts[1], parts[2]


def _spec_path(provider: str, region: str, name: str) -> Path:
    return ROOT / "envs" / provider / region / f"{name}.yaml"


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


def _normalise_tool_args(arguments: dict) -> dict:
    """模型给的工具参数可能带多余字段，这里只留意图需要的部分。"""
    if arguments.get("op") == "set":
        rule = arguments.get("rule") or {}
        return {"op": "set", "rule": {k: v for k, v in rule.items() if v is not None}}
    keep = ("direction", "protocol", "ports")
    return {"op": "remove", **{k: arguments[k] for k in keep if arguments.get(k)}}


def _yaml_diff(before: str, after: str) -> str:
    return "\n".join(
        difflib.unified_diff(
            before.splitlines(), after.splitlines(), fromfile="当前", tofile="提案", lineterm=""
        )
    )


def _snapshot_at() -> str | None:
    """快照文件的时间。页面上要说清"这是几分钟前的数据"。"""
    try:
        return datetime.fromtimestamp(
            CURRENT.stat().st_mtime, tz=timezone.utc
        ).isoformat(timespec="seconds")
    except OSError:
        return None


def _detail(spec: dict, observed: dict, target: str, source: str) -> dict:
    changes = model.diff(spec, observed)
    level, findings = plan.judge(changes)
    return {
        "target": target,
        "source": source,
        "snapshot_at": _snapshot_at() if source == "snapshot" else None,
        "desired": spec["rules"],
        "observed": observed["rules"],
        "changes": changes,
        "risk": {"level": level, "findings": findings},
        "audit": [
            {"level": lv, "reason": why}
            for lv, why in (plan.judge_rule(r, existing=True) for r in observed["rules"])
        ],
    }


@app.get("/health", response_model=HealthOut, tags=["系统"], summary="健康检查")
def health() -> dict:
    return {"status": "ok"}


@app.get("/targets", response_model=list[TargetSummary], tags=["资源"],
         summary="列出所有被管理的目标")
def targets() -> list[dict]:
    result = []
    for path in sorted((ROOT / "envs").rglob("*.yaml")):
        provider, region, name = reader.target_from_path(path)
        result.append(
            {"provider": provider, "region": region, "name": name, "path": str(path)}
        )
    return result


@app.get(
    "/targets/{provider}/{region}/{name}",
    response_model=TargetDetail,
    responses=ERROR_RESPONSES,
    tags=["资源"],
    summary="一个目标的期望、现状、差异和巡检结论",
)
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

    return _detail(spec, observed, f"{provider}/{region}/{name}", "live" if live else "snapshot")


@app.post("/proposals", response_model=ProposalResponse, responses=ERROR_RESPONSES,
          tags=["提案"], summary="一句话生成提案（写 Git，不碰云）")
def create_proposal(request: ProposalRequest) -> dict:
    provider, region, name = _split_target(request.target)
    spec = _load_spec(provider, region, name)

    try:
        parsed, updated = propose.build(request.text, spec)
    except llm.MissingKey as exc:
        raise HTTPException(503, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(422, f"意图不合规：{exc}") from None

    observed = _observe(provider, region, name, live=False)
    changes = model.diff(updated, observed)
    level, findings = plan.judge(changes)

    yaml_text = model.dump(updated)
    diff_text = _yaml_diff(model.dump(spec), yaml_text)
    investigation = _summarise(_detail(spec, observed, request.target, "snapshot"))
    ticket = tickets.create(
        target=request.target,
        utterance=request.text,
        intent=parsed,
        yaml=yaml_text,
        diff=diff_text,
        changes=changes,
        risk=level,
        investigation=investigation,
    )
    result = {
        "target": request.target,
        "ticket_id": ticket["id"],
        "noop": not diff_text,
        "intent": parsed,
        "yaml": yaml_text,
        "diff": diff_text,
        "changes": changes,
        "risk": {"level": level, "findings": findings},
    }

    if request.open_pr:
        result["pr"] = _open_pr(ticket)
    return result


@app.post("/chat", response_model=ChatOut, responses=ERROR_RESPONSES,
          tags=["对话"], summary="和运维助手对话（只有读现状、产提案两个工具）")
def chat_endpoint(request: ChatRequest) -> dict:
    provider, region, name = _split_target(request.target)
    spec = _load_spec(provider, region, name)
    observed = _observe(provider, region, name, live=False)

    captured: dict = {}

    def describe() -> dict:
        if observed["unsupported"]:
            captured["investigation"] = {"unsupported": observed["unsupported"]}
            return {
                "target": request.target,
                "unsupported": observed["unsupported"],
                "note": "读取不完整，不要据此下结论",
            }
        detail = _detail(spec, observed, request.target, "snapshot")
        captured["investigation"] = _summarise(detail)
        detail.pop("source")
        # 工具返回里有两个"风险"：change_risk 是这次变更的风险，audit 是现状的风险。
        # 都叫 risk 时模型会把它们当成矛盾（实际是两回事），所以这里改名并说明。
        detail["change_risk"] = detail.pop("risk")
        detail["note"] = (
            "change_risk 是这次变更的风险（changes 为空时通常为低/无发现）；"
            "audit 是现状本身的风险（比如管理端口对全网开放）。两者含义不同，不要互相印证。"
        )
        return detail

    def apply_proposal(arguments: dict) -> dict:
        parsed = intent.parse(_normalise_tool_args(arguments))
        updated = propose.apply_intent(spec, parsed)
        changes = model.diff(updated, observed)
        level, findings = plan.judge(changes)
        return {
            "intent": parsed,
            "yaml": model.dump(updated),
            "diff": _yaml_diff(model.dump(spec), model.dump(updated)),
            "changes": changes,
            "risk": {"level": level, "findings": findings},
        }

    started = time.perf_counter()
    trace = obs.trace_id()

    messages = [message.model_dump() for message in request.messages]

    with telemetry.trace(request.target, messages) as local, tracing.trace(
        "chat",
        input=messages,
        metadata={"target": request.target, "trace": trace},
    ) as span:
        try:
            result = chat.run(messages, describe=describe, propose=apply_proposal)
        except llm.MissingKey as exc:
            local.error = str(exc)
            span.update(level="ERROR", status_message=str(exc))
            raise HTTPException(503, str(exc)) from None

        proposal = result.get("proposal")
        local.reply = result["reply"]
        local.tools = result["tool_calls"]
        local.has_proposal = proposal is not None
        local.risk = proposal["risk"]["level"] if proposal else None
        span.update(output={"reply": result["reply"], "tools": result["tool_calls"]})
        result["trace_url"] = tracing.current_trace_url()
        result["trace_id"] = local.id

    tracing.flush()

    # 只有显式要求时才开 PR：提案本身是草稿，PR 才是正式提交
    proposal = result.get("proposal")
    if proposal:
        last_user = next(
            (m.content for m in reversed(request.messages) if m.role == "user"), "来自对话的提案"
        )
        ticket = tickets.create(
            target=request.target,
            utterance=last_user,
            intent=proposal["intent"],
            yaml=proposal["yaml"],
            diff=proposal["diff"],
            changes=proposal["changes"],
            risk=proposal["risk"]["level"],
            trace_id=local.id,
            investigation=captured.get("investigation"),
        )
        proposal["ticket_id"] = ticket["id"]
        proposal["noop"] = not proposal.get("diff")
        if request.open_pr:
            try:
                proposal["pr"] = _open_pr(ticket)
            except RuntimeError as exc:
                proposal["pr_error"] = str(exc)

    obs.event(
        "chat",
        trace=trace,
        target=request.target,
        tools=result["tool_calls"],
        turns=len(request.messages),
        input_chars=sum(len(m.content) for m in request.messages),
        has_proposal=proposal is not None,
        risk=proposal["risk"]["level"] if proposal else None,
        pr=proposal.get("pr") if proposal else None,
        latency_ms=int((time.perf_counter() - started) * 1000),
        **obs.chat_fields([m.model_dump() for m in request.messages], result["reply"]),
    )
    return result




@app.get("/traces", response_model=list[TraceSummary], tags=["观测"],
         summary="最近的对话 trace")
def traces(limit: int = 20) -> list[dict]:
    return telemetry.recent_traces(limit)


@app.get("/traces/{trace_id}", response_model=TraceDetail, responses=ERROR_RESPONSES,
         tags=["观测"], summary="单条 trace 的 span 树")
def trace_detail(trace_id: str) -> dict:
    record = telemetry.get_trace(trace_id)
    if not record:
        raise HTTPException(404, "没有这条 trace")
    return record


def _summarise(detail: dict) -> dict:
    """把一次调查压成能存进 ticket 的小块：看到了什么、差在哪、什么风险。"""
    drift = {
        kind: sum(1 for change in detail["changes"] if change["kind"] == kind)
        for kind in ("add", "remove", "modify", "reorder")
    }
    return {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "audit": detail["audit"],
        "drift": drift,
        "risk": detail["risk"]["level"],
        "observed": len(detail["observed"]),
        "desired": len(detail["desired"]),
    }


def _open_pr(ticket: dict) -> str:
    """给一张 ticket 开 PR。已经有 PR 就复用它——一张 ticket 只对应一个 PR。"""
    if ticket.get("pr"):
        return ticket["pr"]
    if not ticket.get("diff"):
        raise HTTPException(409, "这份提案没有文件变更，不需要开 PR")

    parts = (ticket["target"] or "").split("/")
    if len(parts) != 3:
        raise HTTPException(400, f"ticket 的 target 不合法：{ticket['target']!r}")
    provider, region, name = parts
    try:
        url = propose.create_pull_request(
            spec_path=str(_spec_path(provider, region, name)),
            content=ticket["yaml"],
            utterance=ticket["utterance"] or "来自界面的提案",
            parsed_intent=ticket["intent"] or {},
            level=ticket["risk"] or "中",
            ticket_id=ticket["id"],
        )
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from None
    tickets.attach_pr(
        ticket["id"],
        url,
        f"proposal/{ticket['id']}",
        os.environ.get("GITHUB_REPO", "Tania-X/infra-live"),
    )
    return url


_TICKET_SUMMARY_FIELDS = (
    "id", "noop", "at", "target", "utterance", "risk", "status", "pr", "repo", "branch", "trace_id",
)


def _ticket_summary(ticket: dict) -> dict:
    """列表只返回摘要字段。多余字段会被响应模型拒绝，这里显式挑。"""
    return {key: ticket.get(key) for key in _TICKET_SUMMARY_FIELDS}


@app.get("/proposals", response_model=list[TicketSummary], tags=["提案"],
         summary="提案历史")
def list_proposals(limit: int = 50) -> list[dict]:
    return [_ticket_summary(ticket) for ticket in tickets.list_all(limit)]


@app.get("/proposals/{ticket_id}", response_model=TicketDetail, responses=ERROR_RESPONSES,
         tags=["提案"], summary="单张 ticket 的完整链路")
def get_proposal(ticket_id: str) -> dict:
    ticket = tickets.get(ticket_id)
    if not ticket:
        raise HTTPException(404, f"没有这张 ticket：{ticket_id}")
    return ticket


@app.post("/proposals/{ticket_id}/pr", response_model=TicketDetail, responses=ERROR_RESPONSES,
          tags=["提案"], summary="给草稿开 PR（已开过则复用）")
def open_pr(ticket_id: str) -> dict:
    ticket = tickets.get(ticket_id)
    if not ticket:
        raise HTTPException(404, f"没有这张 ticket：{ticket_id}")
    if ticket["status"] not in ("draft", "pr_open"):
        raise HTTPException(409, f"状态是 {ticket['status']}，不能再开 PR")
    _open_pr(ticket)
    return tickets.get(ticket_id)


def _sync_public_prs(limit: int = 50) -> None:
    """本仓库的 PR：merged / closed。"""
    token = os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("GITHUB_REPO", "Tania-X/infra-live")
    if not token:
        return
    for ticket in tickets.list_all(limit):
        if ticket["status"] != "pr_open" or not ticket["pr"]:
            continue
        try:
            number = int(ticket["pr"].rstrip("/").split("/")[-1])
            state = github_pr.get_pull_state(repo, number, token)
        except Exception:
            continue
        if state["merged"]:
            tickets.record_merge(
                ticket["id"],
                state.get("merge_commit_sha"),
                state.get("merged_by"),
                state.get("merged_at"),
            )
        else:
            tickets.set_status(ticket["id"], "closed")


def _sync_deploy_receipts(limit: int = 30) -> int:
    """部署仓的 PR 评论里找 apply 回执。

    回执是部署 workflow 写的，带隐藏标记；只认机器人发的，
    人在评论里写同样的标记不会被采信。
    """
    token = os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("INFRA_LIVE_DEPLOY_REPO", "Tania-X/infra-live-deploy")
    if not token:
        return 0

    updated = 0
    for pull in github_pr.list_closed_pulls(repo, token, limit):
        if not pull.get("merged_at"):
            continue
        ticket_id = github_pr.ticket_from_body(pull.get("body"))
        if not ticket_id:
            continue
        ticket = tickets.get(ticket_id)
        if not ticket:
            continue
        # 已生效但仍缺合入信息时也要补：早先的 ticket 没有这些字段
        if ticket["status"] == "applied" and ticket["merged_by"]:
            continue
        try:
            comments = github_pr.list_comments(repo, pull["number"], token)
        except Exception:
            continue
        receipt = github_pr.parse_receipt(comments)
        if not receipt:
            continue

        if not ticket["pr"]:
            tickets.set_pr(
                ticket_id,
                pull["html_url"],
                (pull.get("head") or {}).get("ref", ""),
                repo,
            )
        # 列表接口不带 merged_by / merge_commit_sha，得单独取一次
        detail = pull
        if pull.get("merged_by") is None:
            try:
                detail = github_pr.get_pull(repo, pull["number"], token)
            except Exception:
                detail = pull
        tickets.record_merge(
            ticket_id,
            detail.get("merge_commit_sha"),
            (detail.get("merged_by") or {}).get("login"),
            detail.get("merged_at"),
        )
        # already-converged 也是"生效了"，只是这次没有实际改动
        status = (
            "applied"
            if receipt.get("result") in ("applied", "already-converged")
            else ticket["status"]
        )
        tickets.record_result(ticket_id, status, receipt)
        updated += 1
    return updated


def start_poller(interval: float = 30.0) -> None:
    """后台收信：定时把 PR 状态和部署回执拉回来。"""
    import threading
    import time as _time

    def loop() -> None:
        while True:
            try:
                _sync_public_prs(50)
                _sync_deploy_receipts()
            except Exception:
                pass
            _time.sleep(interval)

    threading.Thread(target=loop, daemon=True, name="receipt-poller").start()


@app.post("/proposals/sync", response_model=list[TicketSummary], tags=["提案"],
          summary="手动同步 PR 状态与部署回执")
def sync_proposals(limit: int = 50) -> list[dict]:
    """手动同步：本仓库 PR 状态 + 部署仓回执。"""
    _sync_public_prs(limit)
    _sync_deploy_receipts()
    return [_ticket_summary(ticket) for ticket in tickets.list_all(limit)]


def _ledger_events(limit: int = 200) -> list[dict]:
    if not LEDGER.exists():
        return []
    events = []
    for line in LEDGER.read_text(encoding="utf-8").splitlines()[-limit:]:
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    return events


@app.get("/governance", response_model=Governance, tags=["治理"],
         summary="漂移概览与最近的对账记录")
def governance() -> dict:
    """治理视图：每个目标现在漂没漂，以及台账里最近发生了什么。"""
    events = _ledger_events()
    latest_by_spec: dict[str, dict] = {}
    for event in events:
        if event.get("spec"):
            latest_by_spec[event["spec"]] = event

    targets = []
    for path in sorted((ROOT / "envs").rglob("*.yaml")):
        provider, region, name = reader.target_from_path(path)
        spec = model.parse_ruleset(yaml.safe_load(path.read_text(encoding="utf-8")))
        observed = reader.read_fixture(CURRENT)
        if observed["unsupported"]:
            continue
        changes = model.diff(spec, observed)
        level, _ = plan.judge(changes)
        drift = {
            kind: sum(1 for change in changes if change["kind"] == kind)
            for kind in ("add", "remove", "modify", "reorder")
        }
        targets.append(
            {
                "target": f"{provider}/{region}/{name}",
                "drift": drift,
                "risk": level,
                "converged": not changes,
                "last": latest_by_spec.get(str(path)),
            }
        )

    return {"targets": targets, "recent": list(reversed(events))[:10]}

# 前端打包产物存在就直接托管：`infra-live serve` 一条命令就是完整应用。
# 没有 dist 也不影响 API 和 /docs（比如只跑测试时）。
WEB_DIST = Path(__file__).resolve().parent.parent / "web" / "dist"
if WEB_DIST.exists():
    app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")
