#!/usr/bin/env python3
"""把期望状态真正写到阿里云安全组上。

和假云端（`apply.py` 的 JSON）的区别只有一个：`write_cloud` 从"写文件"变成
"调 OpenAPI"。所以两条路径共用同样的顺序：

    读 → 算差异 → 判风险 → 写 → 读回校验 → 记回执

**不做的事**（做到一半比不做更危险）：

- 顺序变更（reorder）暂时拒绝：安全组的优先级是数字，我们按列表下标分配，
  顺序一变就要整体重排，容易写出"中间态"。先只支持增、删、改。
- 读不全就停：有 `unsupported` 规则时，算出的差异是错的，不能动手。
- 写之前再读一次：确认这期间没人改过，否则不写（乐观并发）。
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

from . import model, plan, reader, tickets

EXIT_OK = 0
EXIT_REFUSED = 2
EXIT_UNREADABLE = 3
EXIT_WRITE_FAILED = 4
EXIT_NOT_CONVERGED = 5
EXIT_STATE_CHANGED = 6

_PORTLESS = {"icmp", "icmpv6", "gre", "all"}


def _port_range(rule: dict) -> str:
    return "-1/-1" if rule["protocol"] in _PORTLESS else rule["ports"]


def _is_v6(peer: str) -> bool:
    return ":" in peer


def authorize_fields(rule: dict, *, region: str, sg_id: str, priority: int) -> dict:
    """一条规则 -> AuthorizeSecurityGroup* 的字段。不碰 SDK，方便测试。"""
    fields = {
        "region_id": region,
        "security_group_id": sg_id,
        "ip_protocol": rule["protocol"],
        "port_range": _port_range(rule),
        "policy": "Accept" if rule["action"] == "accept" else "Drop",
        "priority": str(priority),
        "description": (rule.get("note") or "")[:100],
    }
    peer_key = "source_cidr_ip" if rule["direction"] == "ingress" else "dest_cidr_ip"
    v6_key = "ipv_6source_cidr_ip" if rule["direction"] == "ingress" else "ipv_6dest_cidr_ip"
    fields[v6_key if _is_v6(rule["peer"]) else peer_key] = rule["peer"]
    return fields


def revoke_fields(rule: dict, *, region: str, sg_id: str) -> dict:
    """删除时只按身份字段定位，不传 policy/priority——它们不是定位条件。"""
    fields = {
        "region_id": region,
        "security_group_id": sg_id,
        "ip_protocol": rule["protocol"],
        "port_range": _port_range(rule),
    }
    peer_key = "source_cidr_ip" if rule["direction"] == "ingress" else "dest_cidr_ip"
    v6_key = "ipv_6source_cidr_ip" if rule["direction"] == "ingress" else "ipv_6dest_cidr_ip"
    fields[v6_key if _is_v6(rule["peer"]) else peer_key] = rule["peer"]
    return fields


def _call(client, ecs, direction: str, action: str, fields: dict) -> None:
    if direction == "ingress":
        method = (
            client.authorize_security_group
            if action == "authorize"
            else client.revoke_security_group
        )
        request = (
            ecs.AuthorizeSecurityGroupRequest
            if action == "authorize"
            else ecs.RevokeSecurityGroupRequest
        )
    else:
        method = (
            client.authorize_security_group_egress
            if action == "authorize"
            else client.revoke_security_group_egress
        )
        request = (
            ecs.AuthorizeSecurityGroupEgressRequest
            if action == "authorize"
            else ecs.RevokeSecurityGroupEgressRequest
        )
    method(request(**fields))


def _plan_steps(changes: list[dict], desired: dict) -> list[tuple[str, dict, int]]:
    """把变更排成执行顺序：先删、再改（删+加）、最后加。"""
    order = {model.identity(rule): index for index, rule in enumerate(desired["rules"])}
    steps: list[tuple[str, dict, int]] = []
    for change in changes:
        if change["kind"] == "remove":
            steps.append(("revoke", change["rule"], 0))
        elif change["kind"] == "modify":
            steps.append(("revoke", change["before"], 0))
            steps.append(("authorize", change["after"], order[model.identity(change["after"])] + 1))
        elif change["kind"] == "add":
            steps.append(("authorize", change["rule"], order[model.identity(change["rule"])] + 1))
    # 先把所有删除做完，再加/改——避免新规则和旧规则在同一个槽位上打架
    steps.sort(key=lambda step: 0 if step[0] == "revoke" else 1)
    return steps


def _receipt(
    ticket_id: str | None,
    status: str | None,
    result: dict,
    receipt_path: str | None = None,
) -> None:
    if receipt_path:
        try:
            Path(receipt_path).write_text(
                json.dumps(result, ensure_ascii=False), encoding="utf-8"
            )
        except OSError:
            pass
    if not ticket_id or tickets.get(ticket_id) is None:
        return
    tickets.record_result(ticket_id, status, result)
    if status:
        print(f"ticket {ticket_id} → {status}")


def apply_live(
    spec: dict,
    *,
    name: str,
    region: str,
    dry_run: bool = False,
    ticket_id: str | None = None,
    client=None,
    ecs=None,
    sg_id: str | None = None,
    receipt_path: str | None = None,
) -> int:
    """读真云、算差异、写、校验。client/ecs/sg_id 可注入，测试时不需要网络。"""
    if ecs is None:
        try:
            from alibabacloud_ecs20140526 import models as real_ecs
        except ImportError:
            print("⛔ 未安装阿里云 SDK：pip install -e \".[aliyun]\"")
            return EXIT_WRITE_FAILED
        ecs = real_ecs
    if client is None or sg_id is None:
        resolved_id, resolved_client = reader.resolve_security_group(region, name)
        client = client or resolved_client
        sg_id = sg_id or resolved_id

    observed = reader.read_aliyun(name, region)
    if observed["unsupported"]:
        print("\n".join(plan.unreadable_lines(observed)))
        _receipt(ticket_id, None, {"result": "refused-unreadable"}, receipt_path)
        return EXIT_UNREADABLE

    changes = model.diff(spec, observed)
    level, findings = plan.judge(changes)
    print(f"目标：{region} / {name}（{sg_id}）")

    if not changes:
        print("✓ 已收敛，和 Git 一致")
        _receipt(ticket_id, "applied", {"result": "already-converged"}, receipt_path)
        return EXIT_OK

    print(f"变更：{len(changes)} 处，风险：{level}")
    if level == "禁止合并":
        print("⛔ 存在禁止项，拒绝执行：")
        for finding in findings:
            if finding.startswith("[禁止合并]"):
                print(f"  · {finding}")
        _receipt(ticket_id, None, {"result": "refused-blocked"}, receipt_path)
        return EXIT_REFUSED

    if any(change["kind"] == "reorder" for change in changes):
        print("⛔ 有顺序变更。安全组的优先级是数字，暂不支持整体重排；")
        print("   请把它拆成'删除 + 新增'两个 PR。")
        _receipt(ticket_id, None, {"result": "refused-reorder"}, receipt_path)
        return EXIT_REFUSED

    steps = _plan_steps(changes, spec)
    for action, rule, priority in steps:
        print(f"  {action:9} {rule['direction']:7} {rule['protocol']:4} {rule['ports']:>9}  对端 {rule['peer']}")

    if dry_run:
        print("（dry-run：没有写任何东西）")
        return EXIT_OK

    # 乐观并发：动手前再读一次，确认这期间没人改过。安全组没有版本号，
    # 只能比"规则集合是否和刚才读到的一致"。
    again = reader.read_aliyun(name, region)
    if {model.identity(rule) for rule in again["rules"]} != {
        model.identity(rule) for rule in observed["rules"]
    }:
        print("⚠ 云端在读取之后被改过，本次不写任何东西；请基于最新状态重跑。")
        _receipt(ticket_id, None, {"result": "state-changed"}, receipt_path)
        return EXIT_STATE_CHANGED

    try:
        for action, rule, priority in steps:
            fields = (
                authorize_fields(rule, region=region, sg_id=sg_id, priority=priority)
                if action == "authorize"
                else revoke_fields(rule, region=region, sg_id=sg_id)
            )
            _call(client, ecs, rule["direction"], action, fields)
    except Exception as exc:
        print(f"✗ 写入失败：{exc}")
        _receipt(ticket_id, None, {"result": "write-failed", "error": str(exc)[:300]}, receipt_path)
        return EXIT_WRITE_FAILED

    # 读回校验：写完必须和 Git 一致，否则不算成功
    deadline = time.time() + 15
    while True:
        after = reader.read_aliyun(name, region)
        if not model.diff(spec, after):
            break
        if time.time() > deadline:
            leftover = len(model.diff(spec, after))
            print(f"✗ 写入后仍未收敛，还剩 {leftover} 处差异")
            _receipt(ticket_id, None, {"result": "not-converged", "leftover": leftover}, receipt_path)
            return EXIT_NOT_CONVERGED
        time.sleep(1)

    print("✓ 已写入，读回校验：无差异")
    _receipt(
        ticket_id,
        "applied",
        {
            "result": "applied",
            "applied": len(steps),
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        },
        receipt_path,
    )
    return EXIT_OK
