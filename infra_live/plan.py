#!/usr/bin/env python3
"""v1 —— 用 model.py 的规范形，比对「期望」和「现状」。

三个概念：

    规则 = 方向 / 协议 / 端口 / 对端 / 动作（+ 一句说明）
    期望 = envs/*.yaml      人写的、Git 存的、以后 AI 也只写这个
    现状 = current.json     假装是从云上读回来的（还不连云）

这个文件只做两件事：判风险、打印。比对和归一化都在 model.py。

用法：
    python plan.py                          # 默认 envs/aliyun/cn-hangzhou/web-sg.yaml
    python plan.py envs/web-sg-redis.yaml   # 反面样例，返回 2
"""

from __future__ import annotations

import ipaddress
import json
import sys
from pathlib import Path

import yaml

from . import model
from . import reader

# 对全网开放就拉响警报的端口（管理面 + 数据面）
DANGER_PORTS = {22, 3389, 3306, 5432, 6379, 9200, 11211, 27017}

WORLD = {"0.0.0.0/0", "::/0"}

LEVELS = ["低", "中", "高", "禁止合并"]
EXIT_CODE = {"低": 0, "中": 0, "高": 1, "禁止合并": 2}
EXIT_UNREADABLE = 3


def port_span(rule: dict) -> tuple[int, int]:
    """"any" -> 全部端口；"8000/9000" -> (8000, 9000)。"""
    if rule["ports"] == "any":
        return 1, 65535
    start, end = rule["ports"].split("/")
    return int(start), int(end)


def describe(rule: dict) -> str:
    side = "目的" if rule["direction"] == "egress" else "来源"
    return (
        f'{rule["direction"]:7} {rule["protocol"]:4} {rule["ports"]:>9}  '
        f'{side} {rule["peer"]:>18}  动作 {rule["action"]}'
    )


def describe_modify(before: dict, after: dict) -> str:
    """写清"什么从什么改成什么"，不用箭头。"""
    parts = []
    if before["peer"] != after["peer"]:
        parts.append(f'对端从 {before["peer"]} 改为 {after["peer"]}')
    if before["action"] != after["action"]:
        parts.append(f'动作从 {before["action"]} 改为 {after["action"]}')
    head = f'{after["direction"]:7} {after["protocol"]:4} {after["ports"]:>9}  '
    return head + "；".join(parts or [f'动作 {after["action"]}'])


def peer_relation(before: str, after: str) -> str:
    """对端是收窄了、扩大了，还是换到了不相干的网段。"""
    old = ipaddress.ip_network(before)
    new = ipaddress.ip_network(after)
    if old == new:
        return "same"
    if old.version != new.version:
        return "other"
    if new.subnet_of(old):
        return "narrower"
    if old.subnet_of(new):
        return "wider"
    return "other"


def judge_modify(before: dict, after: dict) -> tuple[str, str]:
    """一条规则被改之后，判它属于哪一档。

    顺序很重要：先看红线（改完仍然是对全网放行管理端口），
    再看动作（拒绝改放行最危险），最后看网段是收窄还是扩大。
    """
    if after["action"] == "accept" and after["peer"] in WORLD:
        start, end = port_span(after)
        if any(start <= port <= end for port in DANGER_PORTS):
            return "禁止合并", f'{after["ports"]} 对全网（{after["peer"]}）开放，且是管理端口'

    parts: list[tuple[str, str]] = []

    if before["action"] != after["action"]:
        if after["action"] == "accept":
            parts.append(("高", "动作由拒绝改为放行"))
        else:
            parts.append(("低", "动作由放行改为拒绝"))

    relation = peer_relation(before["peer"], after["peer"])
    if relation == "narrower":
        parts.append(("低", f'对端收窄：原来 {before["peer"]}，现在 {after["peer"]}'))
    elif relation == "wider":
        parts.append(("高", f'对端扩大：原来 {before["peer"]}，现在 {after["peer"]}'))
    elif relation == "other":
        parts.append(("中", f'对端更换：原来 {before["peer"]}，现在 {after["peer"]}'))

    if not parts:
        return "中", f'{after["ports"]} 规则属性变化'

    level = max((part[0] for part in parts), key=LEVELS.index)
    return level, "；".join(part[1] for part in parts)


# 不带端口的协议：管理端口那套判定对它们不适用
PORTLESS = {"icmp", "icmpv6", "gre"}


def judge_rule(rule: dict, *, existing: bool = False) -> tuple[str, str]:
    """判一条规则本身的风险。

    `existing=True` 用在巡检（audit）上：判"现状"；
    `existing=False` 用在提案（plan）上：判"新增"。
    规则一样，只是措辞不同——这是 audit 和 plan 唯一的区别。
    """
    prefix = "现状" if existing else "新增"

    if rule["action"] == "drop":
        return "低", f'{prefix}拒绝规则 {rule["ports"]}，对端 {rule["peer"]}'

    public = rule["peer"] in WORLD

    if rule["protocol"] in PORTLESS:
        if public:
            return "中", f'{rule["protocol"]} 对全网（{rule["peer"]}）开放'
        return "低", f'{rule["protocol"]} 规则 {rule["peer"]}'

    start, end = port_span(rule)
    danger = any(start <= port <= end for port in DANGER_PORTS)

    if public and danger:
        return "禁止合并", f'{rule["ports"]} 对全网（{rule["peer"]}）开放，且是管理端口'
    if public:
        return "高", f'{rule["ports"]} 对全网（{rule["peer"]}）开放'
    return "中", f'{prefix}放行 {rule["ports"]}，对端 {rule["peer"]}'


def judge(changes: list[dict]) -> tuple[str, list[str]]:
    """五条判定规则。多了就是噪音，所以先只留五条。"""
    level = "低"
    findings: list[str] = []

    def bump(new: str, why: str) -> None:
        nonlocal level
        if LEVELS.index(new) > LEVELS.index(level):
            level = new
        findings.append(f"[{new}] {why}")

    for change in changes:
        kind = change["kind"]

        if kind == "remove":
            rule = change["rule"]
            bump("中", f'删除 {rule["ports"]}（对端 {rule["peer"]}），可能中断访问')
            continue

        if kind == "reorder":
            bump("中", "规则顺序变化，只在 accept/drop 重叠时才有实际影响")
            continue

        if kind == "modify":
            bump(*judge_modify(change["before"], change["after"]))
            continue

        bump(*judge_rule(change["rule"]))

    return level, findings


def short(rule: dict) -> str:
    return f'{rule["ports"]}，对端 {rule["peer"]}'


def render(
    spec: dict,
    current: dict,
    paths: tuple[str, str],
    changes: list[dict],
    level: str,
    findings: list[str],
) -> str:
    spec_path, current_path = paths
    lines = [
        f'期望：{spec["name"]}（{len(spec["rules"])} 条规则）  文件 {spec_path}',
        f'现状：{current["name"]}（{len(current["rules"])} 条规则）  文件 {current_path}',
        "",
        "无变更" if not changes else f"本次变更 {len(changes)} 处",
    ]

    modifies = [c for c in changes if c["kind"] == "modify"]
    adds = [c for c in changes if c["kind"] == "add"]
    removes = [c for c in changes if c["kind"] == "remove"]
    reorders = [c for c in changes if c["kind"] == "reorder"]

    if modifies:
        lines += [""] + [f"  ~ {describe_modify(c['before'], c['after'])}" for c in modifies]
    if adds:
        lines += [""] + [f"  + {describe(c['rule'])}" for c in adds]
    if removes:
        lines += [""] + [f"  - {describe(c['rule'])}" for c in removes]
    if reorders:
        lines.append("")
        for change in reorders:
            lines.append("  ↕ 顺序变化")
            lines.append("      旧：" + " / ".join(short(r) for r in change["before"]))
            lines.append("      新：" + " / ".join(short(r) for r in change["after"]))

    lines += ["", f"风险：{level}"]
    lines += [f"  · {finding}" for finding in findings]
    lines += ["", f"退出码 {EXIT_CODE[level]}（0=可合并，1=需人工确认，2=禁止合并）"]
    return "\n".join(lines)


def unreadable_lines(observed: dict) -> list[str]:
    """把"读不懂的规则"整理成人话。"""
    lines = [f'⛔ 读取不完整：有 {len(observed["unsupported"])} 条规则无法表达', ""]
    for item in observed["unsupported"]:
        raw = item["raw"]
        summary = " ".join(
            f"{k}={v}" for k, v in raw.items()
        )
        lines.append(f"  · {summary}")
        lines.append(f"    原因：{item['reason']}")
    lines += [
        "",
        "这些规则没有参与比对。带着它们算出的 diff 是错的，",
        "所以这里直接停下，而不是给你一个看起来正常、实际漏掉的结论。",
        "确实要跳过它们：加 --ignore-unrepresentable（结果里会一直带着警告）。",
        "",
        f"退出码 {EXIT_UNREADABLE}（3=读取不完整，结论不可用）",
    ]
    return lines


def main(argv: list[str]) -> int:
    ignore = "--ignore-unrepresentable" in argv
    args = [a for a in argv[1:] if not a.startswith("--")]
    spec_path = args[0] if len(args) > 0 else "envs/aliyun/cn-hangzhou/web-sg.yaml"
    current_path = args[1] if len(args) > 1 else "current.json"

    spec = model.parse_ruleset(yaml.safe_load(Path(spec_path).read_text(encoding="utf-8")))

    if "--live" in argv:
        provider, region, name = reader.target_from_path(spec_path)
        if provider != "aliyun":
            raise SystemExit(f"还不支持 provider={provider}")
        try:
            observed = reader.read_aliyun(name, region)
        except (RuntimeError, ValueError) as exc:
            print(f"⛔ 读不到云端现状：{exc}")
            print(f"退出码 {EXIT_UNREADABLE}")
            return EXIT_UNREADABLE
        current_path = f"aliyun:{region}/{name}（实时）"
    else:
        observed = reader.read_fixture(current_path)

    if observed["unsupported"] and not ignore:
        print("\n".join(unreadable_lines(observed)))
        return EXIT_UNREADABLE

    warning = ""
    if observed["unsupported"]:
        warning = (
            f"⚠ 已忽略 {len(observed['unsupported'])} 条无法表达的规则，"
            "下面的 diff 可能不完整\n"
        )

    changes = model.diff(spec, observed)
    level, findings = judge(changes)
    print(warning + render(spec, observed, (spec_path, current_path), changes, level, findings))
    return EXIT_CODE[level]


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
