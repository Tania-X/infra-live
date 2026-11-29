#!/usr/bin/env python3
"""audit.py —— 巡检现状，什么都不改。

`plan` 回答"我这次改得对不对"，`audit` 回答"我现在安不安全"。

两者用的是同一套风险规则（`plan.judge_rule`），区别只有一个：
plan 判"变更"，audit 判"存量"。所以这里没有任何写操作，只读、只打印。

用法：
    python audit.py --current current.json                          # 本地快照
    python audit.py --live envs/aliyun/cn-hangzhou/video2sop.yaml   # 真实云端

退出码和 plan 一致：0 无严重项 / 1 有高风险 / 2 有严重项 / 3 读不全。
"""

from __future__ import annotations

import argparse
import sys

from . import plan
from . import reader

LEVEL_NAME = {"低": "低", "中": "中", "高": "高", "禁止合并": "严重"}

LEVEL_LABEL = {
    "低": "🟢 低",
    "中": "🟡 中",
    "高": "🟠 高",
    "禁止合并": "⛔ 严重",
}


def parse_live_target(raw: str) -> tuple[str, str, str]:
    """`--live` 接受两种写法：

        envs/aliyun/cn-hangzhou/web-sg.yaml   有期望状态文件时
        aliyun/cn-hangzhou/web-sg             只巡检，不需要文件
    """
    if raw.count("/") == 2 and not raw.startswith("envs/"):
        provider, region, name = raw.split("/")
        return provider, region, name
    return reader.target_from_path(raw)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="audit", description="巡检现状（只读）")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--current", help="本地快照 JSON")
    source.add_argument("--live", metavar="SPEC", help="envs/<provider>/<region>/<name>.yaml")
    return parser


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv[1:])

    if args.live:
        provider, region, name = parse_live_target(args.live)
        if provider != "aliyun":
            print(f"⛔ 还不支持 provider={provider}")
            return plan.EXIT_UNREADABLE
        try:
            observed = reader.read_aliyun(name, region)
        except (RuntimeError, ValueError) as exc:
            print(f"⛔ 读不到云端现状：{exc}")
            print(f"退出码 {plan.EXIT_UNREADABLE}")
            return plan.EXIT_UNREADABLE
        label = f"aliyun:{region}/{name}（实时）"
    else:
        observed = reader.read_fixture(args.current)
        label = args.current

    if observed["unsupported"]:
        print("\n".join(plan.unreadable_lines(observed)))
        return plan.EXIT_UNREADABLE

    rules = observed["rules"]
    print(f"巡检：{label}（{len(rules)} 条规则）")
    print()

    findings = [plan.judge_rule(rule, existing=True) for rule in rules]
    if not findings:
        print("安全组是空的：没有规则 = 全部拒绝。")
        print("退出码 0")
        return 0

    # 按严重程度从高到低排，人先看该看的
    ordered = sorted(findings, key=lambda pair: -plan.LEVELS.index(pair[0]))
    for level, reason in ordered:
        print(f"  {LEVEL_LABEL[level]}  {reason}")

    worst = max((level for level, _ in findings), key=plan.LEVELS.index)
    counts = {level: sum(1 for lv, _ in findings if lv == level) for level in plan.LEVELS}
    summary = "、".join(
        f"{counts[lv]} 条{LEVEL_NAME[lv]}" for lv in reversed(plan.LEVELS) if counts[lv]
    )

    print()
    print(f"结论：{summary}")
    print(f"退出码 {plan.EXIT_CODE[worst]}（0=无严重项，1=有高风险，2=有严重项）")
    return plan.EXIT_CODE[worst]


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
