#!/usr/bin/env python3
"""把关键行为固定下来。不依赖 pytest。

    python tests.py

每条测试只回答一个问题：这个行为以后会不会被我改坏。
"""

import contextlib
import importlib.util
import json
import os
import inspect
import io
import tempfile
from pathlib import Path

import yaml

from datetime import datetime, timezone

from infra_live import apply, audit, chat, github_pr, intent, live, llm, model, plan, propose, reader, reconcile, telemetry, tickets


def write_spec(tmp_path: Path, rules: list[dict] | None = None) -> str:
    """写一份自包含的期望状态。

    测试不能依赖仓库里 envs/ 的内容——否则任何一次正常的提案 PR 都会把
    测试跑红（第一次 AI 开 PR 时就发生了：断言"已执行 2 条变更"，而提案
    让文件多了一处差异）。
    """
    rules = rules or [
        {"direction": "ingress", "protocol": "tcp", "ports": "22/22",
         "peer": "198.51.100.7/32", "action": "accept"},
        {"direction": "ingress", "protocol": "tcp", "ports": "443/443",
         "peer": "203.0.113.0/24", "action": "accept"},
        {"direction": "ingress", "protocol": "tcp", "ports": "80/80",
         "peer": "0.0.0.0/0", "action": "accept"},
    ]
    path = tmp_path / "spec.yaml"
    path.write_text(
        model.dump(model.parse_ruleset({"name": "test-sg", "rules": rules})), encoding="utf-8"
    )
    return str(path)


class Skip(Exception):
    """依赖没装就跳过，而不是假装通过。"""


def _need_service():
    for module in ("fastapi", "httpx"):
        if importlib.util.find_spec(module) is None:
            raise Skip(f"未安装 {module}（pip install -e '.[service,test]'）")


def ruleset(*rules):
    return model.parse_ruleset({"name": "web-sg", "rules": list(rules)})


def rule(ports, peer, action="accept", direction="ingress", protocol="tcp"):
    return {
        "direction": direction,
        "protocol": protocol,
        "ports": ports,
        "peer": peer,
        "action": action,
    }


def kinds(changes):
    return [change["kind"] for change in changes]


def level(changes):
    return plan.judge(changes)[0]


# 1. 收窄：两条规则各算一处修改，而不是删两条加两条
def test_narrowing_is_two_modifies_and_low():
    desired = ruleset(rule("22", "198.51.100.7"), rule("443", "203.0.113.0/24"))
    actual = ruleset(rule("22", "0.0.0.0/0"), rule("443", "0.0.0.0/0"))
    changes = model.diff(desired, actual)
    assert kinds(changes) == ["modify", "modify"]
    assert level(changes) == "低"


# 2. 在最前面插一条，后面的规则不该跟着"变"
def test_insert_does_not_touch_the_rest():
    desired = ruleset(rule("8080", "10.0.0.0/8"), rule("80", "0.0.0.0/0"))
    actual = ruleset(rule("80", "0.0.0.0/0"))
    changes = model.diff(desired, actual)
    assert kinds(changes) == ["add"]
    assert level(changes) == "中"


# 3. 调换先后是变更，但不是新增、也不是删除
def test_swap_is_one_reorder():
    desired = ruleset(rule("80", "0.0.0.0/0"), rule("443", "0.0.0.0/0"))
    actual = ruleset(rule("443", "0.0.0.0/0"), rule("80", "0.0.0.0/0"))
    assert kinds(model.diff(desired, actual)) == ["reorder"]


# 4. 只改动作也算修改，方向不同风险不同
def test_action_change_is_modify():
    tighter = model.diff(
        ruleset(rule("22", "10.0.0.0/8", "drop")),
        ruleset(rule("22", "10.0.0.0/8", "accept")),
    )
    assert kinds(tighter) == ["modify"]
    assert level(tighter) == "低"

    looser = model.diff(
        ruleset(rule("22", "10.0.0.0/8", "accept")),
        ruleset(rule("22", "10.0.0.0/8", "drop")),
    )
    assert kinds(looser) == ["modify"]
    assert level(looser) == "高"


# 5. 改完之后仍然对全网开放管理端口 → 禁止合并
def test_widening_back_to_world_on_ssh_is_blocked():
    changes = model.diff(
        ruleset(rule("22", "0.0.0.0/0")),
        ruleset(rule("22", "198.51.100.7/32")),
    )
    assert level(changes) == "禁止合并"


# 6. 全端口的各种写法等价，不能报假变更
def test_all_port_spellings_are_equal():
    assert model.diff(
        ruleset(rule("-1/-1", "10.0.0.0/8")), ruleset(rule("any", "10.0.0.0/8"))
    ) == []
    assert model.diff(
        ruleset(rule("1/65535", "10.0.0.0/8")), ruleset(rule("any", "10.0.0.0/8"))
    ) == []


# 7. 写错了要报错，不能猜
def test_bad_input_raises():
    for payload in (
        {"name": "x", "rules": [rule("22", "0.0.0.0/0"), rule("22", "0.0.0.0/0")]},
        {"name": "x", "rules": [{"ports": "22", "peer": "0.0.0.0/0", "nic": "x"}]},
        {"name": "x", "rules": [rule("70000", "0.0.0.0/0")]},
        {"name": "x"},
    ):
        try:
            model.parse_ruleset(payload)
        except ValueError:
            continue
        raise AssertionError(f"应该报错：{payload}")


# 8. 提案：同一个端口组只留一条，不会新旧并存
def test_propose_set_replaces_whole_port_group():
    base = ruleset(rule("443", "0.0.0.0/0"), rule("80", "0.0.0.0/0"))
    parsed = intent.parse(
        {"op": "set", "rule": rule("443/443", "203.0.113.0/24")}
    )
    updated = propose.apply_intent(base, parsed)
    peers = {(r["direction"], r["protocol"], r["ports"]): r["peer"] for r in updated["rules"]}
    assert len(updated["rules"]) == 2
    assert peers[("ingress", "tcp", "443/443")] == "203.0.113.0/24"


# 9. 提案：删除按端口组来，不用给网段
def test_propose_remove_by_port_group():
    base = ruleset(rule("443", "0.0.0.0/0"), rule("80", "0.0.0.0/0"))
    parsed = intent.parse(
        {"op": "remove", "direction": "ingress", "protocol": "tcp", "ports": "80"}
    )
    updated = propose.apply_intent(base, parsed)
    assert [r["ports"] for r in updated["rules"]] == ["443/443"]


# 10. 读不全时必须拒绝出结论，而不是给一个漏掉的 diff
def test_unreadable_snapshot_returns_3(tmp_path):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = plan.main(["plan.py", write_spec(tmp_path), "demos/web-sg-unsupported.json"])
    assert code == plan.EXIT_UNREADABLE
    assert "读取不完整" in out.getvalue()
    assert "source_group_id=sg-bp1appservers" in out.getvalue()


# 11. 显式忽略之后才继续，并且结果里一直带着警告
def test_unreadable_can_be_ignored_explicitly(tmp_path):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = plan.main([
            "plan.py", write_spec(tmp_path), "demos/web-sg-unsupported.json",
            "--ignore-unrepresentable",
        ])
    assert code == 0
    assert "已忽略 1 条无法表达的规则" in out.getvalue()


# 12. 正常的快照没有 unsupported，reader 返回空列表
def test_fixture_reader_reports_nothing_unreadable():
    observed = reader.read_fixture("current.json")
    assert observed["unsupported"] == []
    assert len(observed["rules"]) == 3


# 10. 提案：模型多给字段 / 编造 op，一律拒绝
def test_propose_rejects_unknown_shape():
    for bad in (
        {"op": "set", "rule": rule("443", "0.0.0.0/0"), "risk": "low"},
        {"op": "delete", "rule": rule("443", "0.0.0.0/0")},
        {"op": "remove", "direction": "ingress"},
    ):
        try:
            intent.parse(bad)
        except ValueError:
            continue
        raise AssertionError(f"应该拒绝：{bad}")


# 13. apply：执行一次收敛，再跑一次什么都不做（幂等）
def test_apply_converges_then_is_idempotent(tmp_path):
    cloud = tmp_path / "cloud.json"
    cloud.write_text(Path("current.json").read_text(encoding="utf-8"), encoding="utf-8")
    audit = tmp_path / "audit.jsonl"
    base = ["apply.py", "--spec", write_spec(tmp_path), "--cloud", str(cloud), "--audit", str(audit)]

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = apply.main(base)
    assert code == 0
    assert "已执行 2 条变更" in out.getvalue()

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = apply.main(base)
    assert code == 0
    assert "已收敛" in out.getvalue()
    assert len(audit.read_text(encoding="utf-8").splitlines()) == 2


# 14. apply：中途失败会把已改的部分落盘，重跑能接着收敛
def test_apply_partial_failure_then_converges(tmp_path):
    cloud = tmp_path / "cloud.json"
    cloud.write_text(Path("current.json").read_text(encoding="utf-8"), encoding="utf-8")
    audit = tmp_path / "audit.jsonl"
    base = ["apply.py", "--spec", write_spec(tmp_path), "--cloud", str(cloud), "--audit", str(audit)]

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = apply.main(base + ["--fail-after", "1"])
    assert code == apply.EXIT_APPLY_FAILED
    assert "已执行 1/2 条" in out.getvalue()

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = apply.main(base)
    assert code == 0
    assert "已执行 1 条变更" in out.getvalue()


# 15. apply：blocked 就算被 merge 进来也不执行，云端一个字节都不动
def test_apply_refuses_blocked_and_touches_nothing(tmp_path):
    cloud = tmp_path / "cloud.json"
    cloud.write_text(Path("current.json").read_text(encoding="utf-8"), encoding="utf-8")
    before = cloud.read_text(encoding="utf-8")

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = apply.main([
            "apply.py", "--spec", "demos/web-sg-redis.yaml",
            "--cloud", str(cloud), "--audit", str(tmp_path / "audit.jsonl"),
        ])
    assert code == 2
    assert "拒绝执行" in out.getvalue()
    assert cloud.read_text(encoding="utf-8") == before


# 16. apply：读不全时同样拒绝，不动云端
def test_apply_refuses_unreadable_cloud(tmp_path):
    cloud = tmp_path / "cloud.json"
    cloud.write_text(Path("demos/web-sg-unsupported.json").read_text(encoding="utf-8"), encoding="utf-8")

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = apply.main([
            "apply.py", "--spec", write_spec(tmp_path),
            "--cloud", str(cloud), "--audit", str(tmp_path / "audit.jsonl"),
        ])
    assert code == 3
    assert "读取不完整" in out.getvalue()


# 17. apply：动手前发现云端被别人改过 → 中止，且一个字节都不写
def test_apply_aborts_when_cloud_changed_under_it(tmp_path):
    cloud = tmp_path / "cloud.json"
    cloud.write_text(Path("current.json").read_text(encoding="utf-8"), encoding="utf-8")
    before = cloud.read_text(encoding="utf-8")

    original = apply.reader.read_fixture
    calls = {"n": 0}

    def fake(path):
        calls["n"] += 1
        result = original(path)
        if calls["n"] == 2:      # 第二次读 = 动手前的确认，模拟别人刚改过
            rules = [dict(r) for r in result["rules"]]
            rules[0]["peer"] = "10.0.0.0/8"
            return {**result, "rules": rules}
        return result

    apply.reader.read_fixture = fake
    try:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = apply.main([
                "apply.py", "--spec", write_spec(tmp_path),
                "--cloud", str(cloud), "--audit", str(tmp_path / "audit.jsonl"),
            ])
    finally:
        apply.reader.read_fixture = original

    assert code == apply.EXIT_STATE_CHANGED
    assert "被改过" in out.getvalue()
    assert cloud.read_text(encoding="utf-8") == before


# 18. 意图的 JSON Schema 能导出（给支持结构化输出的模型用）
def test_intent_schema_is_exportable():
    schema = intent.schema()
    assert "oneOf" in schema
    assert schema["discriminator"]["propertyName"] == "op"


# 19. 形状对但语义不对：枚举、端口，都要在归一化那层被拦
def test_intent_rejects_semantic_errors():
    for bad in (
        {"op": "set", "rule": rule("443", "1.2.3.4", action="allow")},
        {"op": "set", "rule": rule("70000", "1.2.3.4")},
        {"op": "set", "rule": rule("443", "not-a-cidr")},
    ):
        try:
            intent.parse(bad)
        except ValueError:
            continue
        raise AssertionError(f"应该拒绝：{bad}")


# 20. 阿里云返回的是大写 TCP / Accept，映射必须归一化
class _FakePermission:
    """假装是 SDK 的 permission 对象：属性和 to_map() 都有。"""

    def __init__(self, **fields):
        self.__dict__.update(fields)

    def to_map(self):
        return dict(self.__dict__)


def test_aliyun_permission_normalises_case():
    perm = _FakePermission(
        ip_protocol="TCP", policy="Accept", port_range="22/22",
        priority=1, source_cidr_ip="0.0.0.0/0", description="ssh",
    )
    mapped = reader._map_permission(perm, "ingress")
    rule = mapped["rule"]
    assert rule["protocol"] == "tcp"
    assert rule["action"] == "accept"
    assert rule["peer"] == "0.0.0.0/0"
    assert rule["note"] == "ssh"


# 21. 引用另一个安全组的规则：进 unsupported，绝不被兜底成 0.0.0.0/0
def test_aliyun_group_reference_is_unsupported():
    perm = _FakePermission(
        ip_protocol="TCP", policy="Accept", port_range="5432/5432",
        priority=1, source_group_id="sg-bp1appservers",
    )
    mapped = reader._map_permission(perm, "ingress")
    assert "raw" in mapped
    assert "安全组引用" in mapped["reason"]


# 22. 目录即目标：路径解析
def test_target_from_path():
    assert reader.target_from_path("envs/aliyun/cn-hangzhou/web-sg.yaml") == (
        "aliyun", "cn-hangzhou", "web-sg",
    )
    assert reader.target_from_path("/tmp/x/envs/aliyun/cn-hangzhou/web-sg.yaml") == (
        "aliyun", "cn-hangzhou", "web-sg",
    )
    try:
        reader.target_from_path("current.json")
    except ValueError:
        pass
    else:
        raise AssertionError("路径不合约定时应该报错")


# 22b. audit 的 --live 接受路径和简写两种目标写法
def test_audit_live_target_forms():
    assert audit.parse_live_target("aliyun/cn-hangzhou/video2sop") == (
        "aliyun", "cn-hangzhou", "video2sop",
    )
    assert audit.parse_live_target("envs/aliyun/cn-hangzhou/web-sg.yaml") == (
        "aliyun", "cn-hangzhou", "web-sg",
    )


# 23. audit：判的是存量，不是变更——现状里就有 22 对全网
def test_audit_flags_existing_state():
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = audit.main(["audit.py", "--current", "current.json"])
    text = out.getvalue()
    assert code == 2
    assert "22/22 对全网" in text
    assert "严重" in text


# 24. 不带端口的协议不该按"管理端口"判
def test_portless_protocol_not_judged_by_managed_ports():
    level, reason = plan.judge_rule(
        {"direction": "ingress", "protocol": "icmp", "ports": "any",
         "peer": "0.0.0.0/0", "action": "accept", "note": ""},
        existing=True,
    )
    assert level == "中"
    assert "icmp" in reason


# 25. 服务：健康检查
def test_service_health():
    _need_service()
    from fastapi.testclient import TestClient
    from infra_live.service import app

    assert TestClient(app).get("/health").json() == {"status": "ok"}


# 26. 服务：从目录树里发现目标
def test_service_lists_targets():
    _need_service()
    from fastapi.testclient import TestClient
    from infra_live.service import app

    targets = TestClient(app).get("/targets").json()
    assert any(t["name"] == "web-sg" and t["provider"] == "aliyun" for t in targets)


# 27. 服务：详情同时给出 diff、风险和巡检结论
def test_service_target_detail():
    _need_service()
    from fastapi.testclient import TestClient
    from infra_live.service import app

    body = TestClient(app).get("/targets/aliyun/cn-hangzhou/web-sg").json()
    assert body["source"] == "snapshot"
    assert isinstance(body["changes"], list)
    assert body["risk"]["level"] in {"低", "中", "高", "禁止合并"}
    # 巡检读的是 current.json，和 envs/ 下的期望文件无关，所以这条是稳定的
    assert any(item["level"] == "禁止合并" for item in body["audit"])


# 28. 服务：不存在的目标返回 404
def test_service_unknown_target():
    _need_service()
    from fastapi.testclient import TestClient
    from infra_live.service import app

    assert TestClient(app).get("/targets/aliyun/cn-hangzhou/nope").status_code == 404


# 29. 服务：提案不调真模型（替换 build），只产出 YAML 和风险
def test_service_proposal_without_model(tmp_path):
    _need_service()
    from fastapi.testclient import TestClient
    from infra_live import service

    original = propose.build

    def fake_build(text, ruleset):
        parsed = intent.parse(
            {"op": "set", "rule": {"ports": "443/443", "peer": "203.0.113.0/24"}}
        )
        return parsed, propose.apply_intent(ruleset, parsed)

    propose.build = fake_build
    try:
        response = TestClient(service.app).post(
            "/proposals",
            json={"target": "aliyun/cn-hangzhou/web-sg", "text": "把 443 收窄"},
        )
    finally:
        propose.build = original

    assert response.status_code == 200
    body = response.json()
    assert "443/443" in body["yaml"]
    assert "peer: 203.0.113.0/24" in body["diff"]
    assert body["risk"]["level"] in {"低", "中", "高", "禁止合并"}
    assert body.get("pr") is None


# 30. 对话：模型不调工具就直接回答
def test_chat_plain_reply():
    from fastapi.testclient import TestClient
    from infra_live.service import app

    original = llm.complete
    llm.complete = lambda messages, **kw: {
        "choices": [{"message": {"role": "assistant", "content": "你好"}}]
    }
    try:
        body = TestClient(app).post(
            "/chat",
            json={"target": "aliyun/cn-hangzhou/web-sg", "messages": [{"role": "user", "content": "hi"}]},
        ).json()
    finally:
        llm.complete = original

    assert body["reply"] == "你好"
    assert body["tool_calls"] == []
    assert body["proposal"] is None


# 31. 对话：先读现状再回答，工具调用留痕
def test_chat_calls_describe_first():
    from fastapi.testclient import TestClient
    from infra_live.service import app

    calls = []

    def fake(messages, **kw):
        if not calls:
            calls.append("describe")
            return {"choices": [{"message": {
                "role": "assistant", "content": None,
                "tool_calls": [{"id": "c1", "type": "function",
                                "function": {"name": "describe_target", "arguments": "{}"}}],
            }}]}
        # 第二次调用时，前面那条 tool 结果应该已经在对话里
        assert any(m.get("role") == "tool" for m in messages)
        return {"choices": [{"message": {"role": "assistant", "content": "看过了"}}]}

    original = llm.complete
    llm.complete = fake
    try:
        body = TestClient(app).post(
            "/chat",
            json={"target": "aliyun/cn-hangzhou/web-sg", "messages": [{"role": "user", "content": "现状？"}]},
        ).json()
    finally:
        llm.complete = original

    assert body["tool_calls"] == ["describe_target"]
    assert body["reply"] == "看过了"


# 32. 对话：模型提提案，走的是和 CLI 完全相同的校验与风险判定
def test_chat_proposal_is_validated():
    from fastapi.testclient import TestClient
    from infra_live.service import app

    def fake(messages, **kw):
        if messages[-1].get("role") != "tool":
            return {"choices": [{"message": {
                "role": "assistant", "content": None,
                "tool_calls": [{"id": "c1", "type": "function", "function": {
                    "name": "propose_change",
                    "arguments": '{"op":"set","rule":{"ports":"443/443","peer":"203.0.113.0/24"}}',
                }}],
            }}]}
        return {"choices": [{"message": {"role": "assistant", "content": "提案好了"}}]}

    original = llm.complete
    llm.complete = fake
    try:
        body = TestClient(app).post(
            "/chat",
            json={"target": "aliyun/cn-hangzhou/web-sg", "messages": [{"role": "user", "content": "收窄 443"}]},
        ).json()
    finally:
        llm.complete = original

    assert body["tool_calls"] == ["propose_change"]
    assert body["proposal"]["intent"]["rule"]["peer"] == "203.0.113.0/24"
    assert body["proposal"]["risk"]["level"] == "低"


# 33. 对话：模型给坏参数时，错误回给模型，不写进提案
def test_chat_rejects_bad_tool_arguments():
    from fastapi.testclient import TestClient
    from infra_live.service import app

    seen = []

    def fake(messages, **kw):
        if messages[-1].get("role") != "tool":
            return {"choices": [{"message": {
                "role": "assistant", "content": None,
                "tool_calls": [{"id": "c1", "type": "function", "function": {
                    "name": "propose_change",
                    "arguments": '{"op":"set","rule":{"ports":"70000","peer":"0.0.0.0/0"}}',
                }}],
            }}]}
        seen.append(messages[-1]["content"])
        return {"choices": [{"message": {"role": "assistant", "content": "端口不合法"}}]}

    original = llm.complete
    llm.complete = fake
    try:
        body = TestClient(app).post(
            "/chat",
            json={"target": "aliyun/cn-hangzhou/web-sg", "messages": [{"role": "user", "content": "开 70000"}]},
        ).json()
    finally:
        llm.complete = original

    assert body["proposal"] is None
    assert "error" in seen[0]


# 34. 契约：所有响应都有 schema，前端才能生成类型
def test_openapi_has_response_schemas():
    from infra_live.service import app

    schema = app.openapi()
    required_paths = {
        "/health", "/targets", "/targets/{provider}/{region}/{name}",
        "/proposals", "/proposals/{ticket_id}", "/proposals/{ticket_id}/pr",
        "/proposals/sync", "/chat", "/governance", "/traces", "/traces/{trace_id}",
    }
    assert required_paths <= set(schema["paths"])
    names = set(schema["components"]["schemas"])
    for required in (
        "TargetDetail", "ProposalResponse", "ChatOut", "RuleOut", "AddChange",
        "Governance", "TraceDetail", "SpanOut", "TicketDetail", "TicketSummary",
    ):
        assert required in names

    changes = schema["components"]["schemas"]["TargetDetail"]["properties"]["changes"]
    assert changes["items"]["discriminator"]["propertyName"] == "kind"


# 35. 契约：错误一律是 {"error": {"code", "message", "details"}}
def test_error_envelope_is_uniform():
    from fastapi.testclient import TestClient
    from infra_live.service import app

    client = TestClient(app)

    missing = client.get("/targets/aliyun/cn-hangzhou/nope")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == 404
    assert missing.json()["error"]["message"]

    invalid = client.post("/proposals", json={"target": "aliyun/cn-hangzhou/web-sg"})
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == 422
    assert invalid.json()["error"]["details"]


# 36. reconcile：默认只报告，退出码 1，台账留痕
def test_reconcile_notify_reports_without_touching(tmp_path):
    cloud = tmp_path / "cloud.json"
    cloud.write_text(Path("current.json").read_text(encoding="utf-8"), encoding="utf-8")
    before = cloud.read_text(encoding="utf-8")
    ledger = tmp_path / "ledger.jsonl"

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = reconcile.main([
            "reconcile", "--spec", write_spec(tmp_path), "--cloud", str(cloud),
            "--ledger", str(ledger),
        ])

    assert code == reconcile.EXIT_DRIFT
    assert "只报告" in out.getvalue()
    assert cloud.read_text(encoding="utf-8") == before
    entry = json.loads(ledger.read_text(encoding="utf-8").splitlines()[-1])
    assert entry["decision"] == "report"


# 37. reconcile：heal 把对象拉回 Git 的状态，并记账
def test_reconcile_heal_converges(tmp_path):
    cloud = tmp_path / "cloud.json"
    cloud.write_text(Path("current.json").read_text(encoding="utf-8"), encoding="utf-8")
    ledger = tmp_path / "ledger.jsonl"
    spec = write_spec(tmp_path)

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = reconcile.main([
            "reconcile", "--spec", spec, "--cloud", str(cloud),
            "--policy", "heal", "--ledger", str(ledger),
        ])

    assert code == reconcile.EXIT_CONVERGED
    assert "读回校验：无差异" in out.getvalue()
    assert model.diff(
        model.parse_ruleset(yaml.safe_load(Path(spec).read_text(encoding="utf-8"))),
        reader.read_fixture(cloud),
    ) == []
    entry = json.loads(ledger.read_text(encoding="utf-8").splitlines()[-1])
    assert entry["decision"] == "heal" and entry["result"] == "applied"


# 38. reconcile：blocked 的漂移不自动修
def test_reconcile_refuses_to_heal_blocked(tmp_path):
    cloud = tmp_path / "cloud.json"
    cloud.write_text(Path("current.json").read_text(encoding="utf-8"), encoding="utf-8")
    before = cloud.read_text(encoding="utf-8")
    rules = [
        {"direction": "ingress", "protocol": "tcp", "ports": "6379/6379",
         "peer": "0.0.0.0/0", "action": "accept"},
    ]
    spec = write_spec(tmp_path, rules)

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = reconcile.main([
            "reconcile", "--spec", spec, "--cloud", str(cloud),
            "--policy", "heal", "--ledger", str(tmp_path / "ledger.jsonl"),
        ])

    assert code == reconcile.EXIT_BLOCKED
    assert "拒绝执行" in out.getvalue()
    assert cloud.read_text(encoding="utf-8") == before


# 39. reconcile：读不全不动手
def test_reconcile_refuses_unreadable(tmp_path):
    cloud = tmp_path / "cloud.json"
    cloud.write_text(Path("demos/web-sg-unsupported.json").read_text(encoding="utf-8"), encoding="utf-8")

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = reconcile.main([
            "reconcile", "--spec", write_spec(tmp_path), "--cloud", str(cloud),
            "--policy", "heal", "--ledger", str(tmp_path / "ledger.jsonl"),
        ])

    assert code == reconcile.EXIT_UNREADABLE
    assert "读取不完整" in out.getvalue()


# 40. reconcile：一小时内的自愈次数超上限，降级为只报告
def test_reconcile_throttles_repeated_heals(tmp_path):
    cloud = tmp_path / "cloud.json"
    cloud.write_text(Path("current.json").read_text(encoding="utf-8"), encoding="utf-8")
    before = cloud.read_text(encoding="utf-8")

    ledger = tmp_path / "ledger.jsonl"
    now = datetime.now(timezone.utc).isoformat()
    ledger.write_text(
        "".join(json.dumps({"at": now, "decision": "heal", "event": "reconcile"}) + "\n" for _ in range(6)),
        encoding="utf-8",
    )

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = reconcile.main([
            "reconcile", "--spec", write_spec(tmp_path), "--cloud", str(cloud),
            "--policy", "heal", "--max-per-hour", "6", "--ledger", str(ledger),
        ])

    assert code == reconcile.EXIT_DRIFT
    assert "上限" in out.getvalue()
    assert cloud.read_text(encoding="utf-8") == before


# 41. 契约：治理视图把"现在的漂移"和"台账里的最近一次"放在一起
def test_governance_endpoint():
    from fastapi.testclient import TestClient
    from infra_live.service import app

    body = TestClient(app).get("/governance").json()
    assert "targets" in body and "recent" in body
    assert body["targets"], "至少应该有一个目标"
    first = body["targets"][0]
    assert {"target", "drift", "risk", "converged", "last"} <= set(first)
    assert set(first["drift"]) == {"add", "remove", "modify", "reorder"}


# 42. 追踪：trace + span 落 SQLite，能按 trace 查回来
def test_telemetry_persists_trace_and_spans(tmp_path):
    import os

    old = os.environ.get("INFRA_LIVE_TRACES")
    os.environ["INFRA_LIVE_TRACES"] = str(tmp_path / "traces.db")
    try:
        with telemetry.trace("aliyun/x/y", [{"role": "user", "content": "hi"}]) as trace:
            trace.reply = "好的"
            trace.tools = ["describe_target"]
            trace.risk = "低"
            with telemetry.span(
                "llm.complete", kind="generation", model="fake", input={"q": "hi"}
            ) as span:
                span.set(output="好的", usage={"input": 5, "output": 2})

        rows = telemetry.recent_traces()
        assert rows and rows[0]["target"] == "aliyun/x/y"
        assert rows[0]["tools"] == ["describe_target"]

        detail = telemetry.get_trace(rows[0]["id"])
        assert detail is not None
        assert detail["reply_preview"] == "好的"
        assert detail["spans"][0]["name"] == "llm.complete"
        assert detail["spans"][0]["usage"] == {"input": 5, "output": 2}
        assert detail["spans"][0]["latency_ms"] >= 0
    finally:
        if old is None:
            os.environ.pop("INFRA_LIVE_TRACES", None)
        else:
            os.environ["INFRA_LIVE_TRACES"] = old


# 43. 追踪：一次 /chat 会留下一条 trace，并把 id 返回给前端
def test_chat_records_trace(tmp_path):
    import os

    from fastapi.testclient import TestClient
    from infra_live.service import app

    old = os.environ.get("INFRA_LIVE_TRACES")
    os.environ["INFRA_LIVE_TRACES"] = str(tmp_path / "traces.db")
    original = llm.complete
    llm.complete = lambda messages, **kwargs: {
        "choices": [{"message": {"role": "assistant", "content": "好的"}}]
    }
    try:
        body = TestClient(app).post(
            "/chat",
            json={
                "target": "aliyun/cn-hangzhou/web-sg",
                "messages": [{"role": "user", "content": "hi"}],
            },
        ).json()
        assert body["trace_id"]
        rows = telemetry.recent_traces()
        assert rows[0]["target"] == "aliyun/cn-hangzhou/web-sg"
        assert rows[0]["reply_preview"] == "好的"
    finally:
        llm.complete = original
        if old is None:
            os.environ.pop("INFRA_LIVE_TRACES", None)
        else:
            os.environ["INFRA_LIVE_TRACES"] = old


# 44. ticket：id 格式、落库、能按 id 查回来
def test_ticket_lifecycle(tmp_path):
    import os

    old = os.environ.get("INFRA_LIVE_PROPOSALS")
    os.environ["INFRA_LIVE_PROPOSALS"] = str(tmp_path / "p.db")
    try:
        ticket = tickets.create(
            target="aliyun/cn-hangzhou/web-sg",
            utterance="把 80 收窄",
            intent={"op": "set"},
            yaml="name: x\nrules: []\n",
            diff="--- 当前\n+++ 提案\n",
            changes=[],
            risk="低",
            trace_id="abc123",
        )
        assert ticket["id"].startswith("p-")
        assert ticket["status"] == "draft"

        again = tickets.create(
            target="aliyun/cn-hangzhou/web-sg",
            utterance="再来一个",
            intent={"op": "set"},
            yaml="name: x\nrules: []\n",
            diff="",
            changes=[],
            risk="中",
        )
        assert again["id"][-3:] == "002", "同一天应该顺延序号"

        assert tickets.get(ticket["id"])["utterance"] == "把 80 收窄"
        assert [t["id"] for t in tickets.list_all()] == [again["id"], ticket["id"]]
    finally:
        if old is None:
            os.environ.pop("INFRA_LIVE_PROPOSALS", None)
        else:
            os.environ["INFRA_LIVE_PROPOSALS"] = old


# 45. ticket：没配 GITHUB_TOKEN 时开 PR 明确失败，不会静默
def test_ticket_open_pr_without_token(tmp_path):
    import os

    from fastapi.testclient import TestClient
    from infra_live.service import app

    old = os.environ.get("INFRA_LIVE_PROPOSALS")
    os.environ["INFRA_LIVE_PROPOSALS"] = str(tmp_path / "p.db")
    try:
        ticket = tickets.create(
            target="aliyun/cn-hangzhou/web-sg",
            utterance="收窄 443",
            intent={"op": "set"},
            yaml="name: x\nrules: []\n",
            diff="--- 当前\n+++ 提案\n",
            changes=[],
            risk="低",
        )
        response = TestClient(app).post(f"/proposals/{ticket['id']}/pr")
        assert response.status_code == 503
        assert "GITHUB_TOKEN" in response.json()["error"]["message"]
        assert tickets.get(ticket["id"])["status"] == "draft"
    finally:
        if old is None:
            os.environ.pop("INFRA_LIVE_PROPOSALS", None)
        else:
            os.environ["INFRA_LIVE_PROPOSALS"] = old


# 46. 调查留证：生成提案时看到的现状能存回来
def test_ticket_keeps_investigation(tmp_path):
    import os

    old = os.environ.get("INFRA_LIVE_PROPOSALS")
    os.environ["INFRA_LIVE_PROPOSALS"] = str(tmp_path / "p.db")
    try:
        ticket = tickets.create(
            target="aliyun/cn-hangzhou/web-sg",
            utterance="收窄 22",
            intent={"op": "set"},
            yaml="name: x\nrules: []\n",
            diff="--- 当前\n+++ 提案\n",
            changes=[],
            risk="低",
            investigation={"audit": ["[高] 22/22 对全网开放"], "observed": 3, "desired": 3},
        )
        stored = tickets.get(ticket["id"])["investigation"]
        assert stored["audit"] == ["[高] 22/22 对全网开放"]
        assert stored["observed"] == 3
    finally:
        if old is None:
            os.environ.pop("INFRA_LIVE_PROPOSALS", None)
        else:
            os.environ["INFRA_LIVE_PROPOSALS"] = old


# 47. 发布回执：apply --ticket 成功后 ticket 变 applied 并记下结果
def test_apply_writes_receipt_to_ticket(tmp_path):
    import os

    old = os.environ.get("INFRA_LIVE_PROPOSALS")
    os.environ["INFRA_LIVE_PROPOSALS"] = str(tmp_path / "p.db")
    try:
        cloud = tmp_path / "cloud.json"
        cloud.write_text(Path("current.json").read_text(encoding="utf-8"), encoding="utf-8")
        ticket = tickets.create(
            target="aliyun/cn-hangzhou/web-sg",
            utterance="收窄 22 和 443",
            intent={"op": "set"},
            yaml="name: x\nrules: []\n",
            diff="--- 当前\n+++ 提案\n",
            changes=[],
            risk="低",
        )

        code = apply.main([
            "apply", "--spec", write_spec(tmp_path), "--cloud", str(cloud),
            "--audit", str(tmp_path / "audit.jsonl"), "--ticket", ticket["id"],
        ])

        assert code == 0
        after = tickets.get(ticket["id"])
        assert after["status"] == "applied"
        assert after["result"]["result"] == "applied"
        assert after["result"]["applied"] == 2
    finally:
        if old is None:
            os.environ.pop("INFRA_LIVE_PROPOSALS", None)
        else:
            os.environ["INFRA_LIVE_PROPOSALS"] = old


# 48. 审批留痕：合入人、commit、时间都记下来
def test_ticket_records_merge_info(tmp_path):
    import os

    old = os.environ.get("INFRA_LIVE_PROPOSALS")
    os.environ["INFRA_LIVE_PROPOSALS"] = str(tmp_path / "p.db")
    try:
        ticket = tickets.create(
            target="aliyun/cn-hangzhou/web-sg",
            utterance="x",
            intent={},
            yaml="",
            diff="--- a\n+++ b\n",
            changes=[],
            risk="低",
        )
        tickets.record_merge(ticket["id"], "abc123def", "Tania-X", "2026-11-30T00:00:00Z")
        stored = tickets.get(ticket["id"])
        assert stored["status"] == "merged"
        assert stored["merged_sha"] == "abc123def"
        assert stored["merged_by"] == "Tania-X"
        assert stored["merged_at"] == "2026-11-30T00:00:00Z"
    finally:
        if old is None:
            os.environ.pop("INFRA_LIVE_PROPOSALS", None)
        else:
            os.environ["INFRA_LIVE_PROPOSALS"] = old


# --- live writer 的假实现：不联网、不碰 SDK ---
class _FakeRequest:
    def __init__(self, **kwargs):
        self.kw = kwargs


class _FakeEcs:
    AuthorizeSecurityGroupRequest = _FakeRequest
    RevokeSecurityGroupRequest = _FakeRequest
    AuthorizeSecurityGroupEgressRequest = _FakeRequest
    RevokeSecurityGroupEgressRequest = _FakeRequest


class _FakeClient:
    def __init__(self):
        self.calls = []

    def authorize_security_group(self, request):
        self.calls.append(("ingress", "authorize", request.kw))

    def revoke_security_group(self, request):
        self.calls.append(("ingress", "revoke", request.kw))

    def authorize_security_group_egress(self, request):
        self.calls.append(("egress", "authorize", request.kw))

    def revoke_security_group_egress(self, request):
        self.calls.append(("egress", "revoke", request.kw))


def _live_spec(rules):
    return model.parse_ruleset({"name": "web-sg", "rules": rules})


# 49. 规则 -> 阿里云请求字段：v4/v6、ingress/egress、icmp 都对
def test_live_authorize_fields():
    ipv4 = {"direction": "ingress", "protocol": "tcp", "ports": "8080/8080",
            "peer": "112.94.186.149/32", "action": "accept", "note": "演示"}
    fields = live.authorize_fields(ipv4, region="cn-hangzhou", sg_id="sg-1", priority=2)
    assert fields["source_cidr_ip"] == "112.94.186.149/32"
    assert fields["priority"] == "2"
    assert fields["policy"] == "Accept"
    assert fields["port_range"] == "8080/8080"

    icmp = {"direction": "ingress", "protocol": "icmp", "ports": "-1/-1",
            "peer": "10.0.0.0/8", "action": "drop"}
    assert live.authorize_fields(icmp, region="r", sg_id="s", priority=1)["port_range"] == "-1/-1"

    v6 = {"direction": "egress", "protocol": "tcp", "ports": "443/443",
          "peer": "2001:db8::/32", "action": "accept"}
    out = live.authorize_fields(v6, region="r", sg_id="s", priority=1)
    assert out["ipv_6dest_cidr_ip"] == "2001:db8::/32"
    assert "dest_cidr_ip" not in out


# 50. 删除只按身份字段定位，不传 policy
def test_live_revoke_fields():
    rule = {"direction": "ingress", "protocol": "tcp", "ports": "8080/8080",
            "peer": "112.94.186.149/32", "action": "accept", "note": "x"}
    fields = live.revoke_fields(rule, region="r", sg_id="s")
    assert fields["source_cidr_ip"] == "112.94.186.149/32"
    assert "policy" not in fields and "priority" not in fields


# 51. 执行顺序：先删后加
def test_live_steps_order():
    desired = _live_spec([
        {"direction": "ingress", "protocol": "tcp", "ports": "80/80",
         "peer": "0.0.0.0/0", "action": "accept"},
    ])
    changes = [
        {"kind": "add", "rule": desired["rules"][0]},
        {"kind": "remove", "rule": {"direction": "ingress", "protocol": "tcp",
                                    "ports": "22/22", "peer": "0.0.0.0/0",
                                    "action": "accept", "note": ""}},
    ]
    steps = live._plan_steps(changes, desired)
    assert [step[0] for step in steps] == ["revoke", "authorize"]
    assert steps[1][2] == 1, "新增规则按它在期望列表里的下标分配优先级"


# 52. 真写入路径：调 authorize、读回收敛、只写一次
def test_apply_live_adds_rule(tmp_path):
    observed = reader.read_fixture(Path("current.json"))
    spec = _live_spec(
        [dict(rule) for rule in observed["rules"]]
        + [{"direction": "ingress", "protocol": "tcp", "ports": "8080/8080",
            "peer": "112.94.186.149/32", "action": "accept", "note": "演示"}]
    )
    reads = {"n": 0}

    def fake_read(name, region):
        reads["n"] += 1
        # 第 1 次是初始读，第 2 次是写前确认，之后返回写后的状态
        return observed if reads["n"] <= 2 else spec

    monkeypatch = None  # 不用 pytest
    original = live.reader.read_aliyun
    live.reader.read_aliyun = fake_read
    client = _FakeClient()
    receipt = tmp_path / "receipt.json"
    try:
        code = live.apply_live(spec, name="web-sg", region="cn-hangzhou",
                               client=client, ecs=_FakeEcs, sg_id="sg-fake",
                               receipt_path=str(receipt))
    finally:
        live.reader.read_aliyun = original

    assert code == live.EXIT_OK
    assert len(client.calls) == 1
    written = json.loads(receipt.read_text(encoding="utf-8"))
    assert written["result"] == "applied" and written["applied"] == 1
    direction, action, fields = client.calls[0]
    assert (direction, action) == ("ingress", "authorize")
    assert fields["source_cidr_ip"] == "112.94.186.149/32"
    assert reads["n"] >= 2, "写完之后必须再读一次校验"


# 53. live：dry-run 不写
def test_apply_live_dry_run_writes_nothing(monkeypatch=None):
    observed = reader.read_fixture(Path("current.json"))
    spec = _live_spec(
        [dict(rule) for rule in observed["rules"]]
        + [{"direction": "ingress", "protocol": "tcp", "ports": "8080/8080",
            "peer": "112.94.186.149/32", "action": "accept"}]
    )
    original = live.reader.read_aliyun
    live.reader.read_aliyun = lambda name, region: observed
    client = _FakeClient()
    try:
        code = live.apply_live(spec, name="web-sg", region="cn-hangzhou",
                               dry_run=True, client=client, ecs=_FakeEcs, sg_id="sg-fake")
    finally:
        live.reader.read_aliyun = original

    assert code == live.EXIT_OK
    assert client.calls == []


# 54. live：顺序变更拒绝执行
def test_apply_live_refuses_reorder():
    observed = reader.read_fixture(Path("current.json"))
    reversed_rules = list(reversed([dict(rule) for rule in observed["rules"]]))
    spec = _live_spec(reversed_rules)
    original = live.reader.read_aliyun
    live.reader.read_aliyun = lambda name, region: observed
    client = _FakeClient()
    try:
        code = live.apply_live(spec, name="web-sg", region="cn-hangzhou",
                               client=client, ecs=_FakeEcs, sg_id="sg-fake")
    finally:
        live.reader.read_aliyun = original

    assert code == live.EXIT_REFUSED
    assert client.calls == []


# 55. 回执解析：只认机器人发的，人写的标记不算
def test_receipt_only_trusts_bot():
    marker = '<!-- infra-live:receipt {"ticket":"p-20261130-001","result":"applied"} -->'
    human = {"user": {"login": "Tania-X"}, "body": marker}
    bot = {"user": {"login": "github-actions[bot]"}, "body": "apply 成功\n" + marker}
    assert github_pr.parse_receipt([human]) is None
    assert github_pr.parse_receipt([human, bot])["result"] == "applied"


# 56. 从 PR 描述里读 ticket
def test_ticket_from_pr_body():
    assert github_pr.ticket_from_body("说明\n\nTicket: p-20261130-003") == "p-20261130-003"
    assert github_pr.ticket_from_body("没有 ticket") is None


# 57. set_pr 只挂链接，不改状态
def test_set_pr_keeps_status(tmp_path):
    import os

    old = os.environ.get("INFRA_LIVE_PROPOSALS")
    os.environ["INFRA_LIVE_PROPOSALS"] = str(tmp_path / "p.db")
    try:
        ticket = tickets.create(
            target="aliyun/cn-hangzhou/video2sop",
            utterance="开 8080",
            intent={},
            yaml="",
            diff="--- a\n+++ b\n",
            changes=[],
            risk="低",
        )
        tickets.set_pr(ticket["id"], "https://github.com/x/y/pull/1", "feat/x", "Tania-X/infra-live-deploy")
        stored = tickets.get(ticket["id"])
        assert stored["pr"].endswith("/pull/1")
        assert stored["repo"] == "Tania-X/infra-live-deploy"
        assert stored["status"] == "draft", "挂 PR 不等于合并"
    finally:
        if old is None:
            os.environ.pop("INFRA_LIVE_PROPOSALS", None)
        else:
            os.environ["INFRA_LIVE_PROPOSALS"] = old


# 58. 契约：每个端点都要有 tag / summary / 200 schema
def test_openapi_is_complete():
    from fastapi.testclient import TestClient
    from infra_live.service import app

    schema = TestClient(app).get("/openapi.json").json()
    assert schema["paths"], "至少要有一个端点"

    for path, operations in schema["paths"].items():
        for method, operation in operations.items():
            where = f"{method.upper()} {path}"
            assert operation.get("tags"), f"{where} 缺 tag"
            assert operation.get("summary"), f"{where} 缺 summary"
            ok = operation.get("responses", {}).get("200", {})
            assert "content" in ok, f"{where} 的 200 没有响应体定义"


# 59. 契约：列表只返回摘要字段（多余字段会被响应模型拒绝）
def test_proposals_list_is_summary_only():
    from fastapi.testclient import TestClient
    from infra_live.service import app

    tickets.create(
        target="aliyun/cn-hangzhou/video2sop",
        utterance="契约测试",
        intent={"op": "set"},
        yaml="name: x\nrules: []\n",
        diff="--- a\n+++ b\n",
        changes=[],
        risk="低",
    )
    response = TestClient(app).get("/proposals")
    assert response.status_code == 200
    first = response.json()[0]
    assert set(first) == {
        "id", "noop", "at", "target", "utterance", "risk",
        "status", "pr", "repo", "branch", "trace_id",
    }


# 60. 契约：仓库里的 openapi.json 必须和代码一致
def test_openapi_json_is_in_sync():
    from fastapi.testclient import TestClient
    from infra_live.service import app

    committed = json.loads(Path("openapi.json").read_text(encoding="utf-8"))
    assert committed == app.openapi(), "openapi.json 过期了：infra-live openapi > openapi.json"


# 61. 资源页：快照必须带时间，页面才知道数据新不新
def test_target_detail_has_snapshot_time():
    from datetime import datetime

    from fastapi.testclient import TestClient
    from infra_live.service import app

    body = TestClient(app).get("/targets/aliyun/cn-hangzhou/web-sg").json()
    assert body["source"] == "snapshot"
    assert body["snapshot_at"], "快照必须带 snapshot_at"
    datetime.fromisoformat(body["snapshot_at"])  # 必须是合法时间


# 62. 观测：只保留最近 MAX_TRACES 条，旧的自动清掉
def test_trace_retention(tmp_path):
    import os

    old = os.environ.get("INFRA_LIVE_TRACES")
    os.environ["INFRA_LIVE_TRACES"] = str(tmp_path / "t.db")
    original = telemetry.MAX_TRACES
    telemetry.MAX_TRACES = 5
    try:
        for index in range(7):
            with telemetry.trace("t", [{"role": "user", "content": f"q{index}"}]) as trace:
                trace.reply = "ok"
        rows = telemetry.recent_traces(limit=100)
        assert len(rows) == 5
        assert rows[0]["input_preview"] == "q6", "最新的应该排在最前"
    finally:
        telemetry.MAX_TRACES = original
        if old is None:
            os.environ.pop("INFRA_LIVE_TRACES", None)
        else:
            os.environ["INFRA_LIVE_TRACES"] = old


# 63. noop 提案创建时直接关闭，不占「草稿」
def test_noop_ticket_is_closed(tmp_path):
    import os

    old = os.environ.get("INFRA_LIVE_PROPOSALS")
    os.environ["INFRA_LIVE_PROPOSALS"] = str(tmp_path / "p.db")
    try:
        noop = tickets.create(
            target="aliyun/cn-hangzhou/video2sop",
            utterance="已经是这个状态了",
            intent={},
            yaml="name: x\nrules: []\n",
            diff="",
            changes=[],
            risk="低",
        )
        assert noop["status"] == "closed"
        assert noop["noop"] is True

        real = tickets.create(
            target="aliyun/cn-hangzhou/video2sop",
            utterance="真的改一条",
            intent={},
            yaml="name: x\nrules: []\n",
            diff="--- a\n+++ b\n",
            changes=[],
            risk="低",
        )
        assert real["status"] == "draft"
        assert real["noop"] is False
    finally:
        if old is None:
            os.environ.pop("INFRA_LIVE_PROPOSALS", None)
        else:
            os.environ["INFRA_LIVE_PROPOSALS"] = old


def main():
    # 测试不要写进本地的 .audit/traces.db：给整轮跑一个临时库
    os.environ.setdefault("INFRA_LIVE_TRACES", str(Path(tempfile.mkdtemp()) / "traces.db"))
    os.environ.setdefault("INFRA_LIVE_PROPOSALS", str(Path(tempfile.mkdtemp()) / "proposals.db"))

    tests = [value for name, value in sorted(globals().items())
             if name.startswith("test_")]
    for test in tests:
        try:
            if inspect.signature(test).parameters:      # 需要临时目录的测试
                with tempfile.TemporaryDirectory() as tmp:
                    test(Path(tmp))
            else:
                test()
        except Skip as exc:
            print(f"- {test.__name__} 跳过：{exc}")
            continue
        print(f"✓ {test.__name__}")
    print(f"\n{len(tests)} 个测试函数跑完")


if __name__ == "__main__":
    main()
