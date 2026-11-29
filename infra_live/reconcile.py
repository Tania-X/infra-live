#!/usr/bin/env python3
"""reconcile —— 对账循环跑一次：读、比、决定、记账。

和 `apply` 的区别：

    apply      人已经决定了要改，直接执行
    reconcile  自己判断"现在该不该动"

策略只有两档：

    notify（默认）  发现漂移只报告，不动手
    heal            把对象拉回 Git 里的期望状态（确定性，模型不参与）

**自愈不是"让 AI 修好"。** 它只重放 Git 里那个已知状态，和 Argo CD 的
selfHeal 同一条铁律：绝不发明新状态。模型一旦进这条回路，就等于绕开
了 PR 审批。

护栏：
- blocked 一律不动手
- 读不全一律不动手
- heal 有每小时上限，超了自动降级为 notify（防抖动、防有人一直在对抗系统）
- 每次跑都写一条台账
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from . import apply, model, plan, reader

DEFAULT_SPEC = "envs/aliyun/cn-hangzhou/web-sg.yaml"
DEFAULT_CLOUD = "demos/cloud.json"
DEFAULT_LEDGER = ".audit/reconcile.jsonl"

EXIT_CONVERGED = 0
EXIT_DRIFT = 1
EXIT_BLOCKED = 2
EXIT_UNREADABLE = 3
EXIT_HEAL_FAILED = 4
EXIT_NOT_CONVERGED = 5


def _counts(changes: list[dict]) -> dict:
    counts = {"add": 0, "remove": 0, "modify": 0, "reorder": 0}
    for change in changes:
        counts[change["kind"]] += 1
    return counts


def _summary(counts: dict) -> str:
    names = {"add": "新增", "remove": "删除", "modify": "修改", "reorder": "顺序变化"}
    return "、".join(f"{counts[kind]} 处{names[kind]}" for kind in names if counts[kind])


def _heals_last_hour(ledger: Path) -> int:
    if not ledger.exists():
        return 0
    cutoff = datetime.now(timezone.utc) - timedelta(hours=1)
    count = 0
    for line in ledger.read_text(encoding="utf-8").splitlines():
        try:
            entry = json.loads(line)
            if entry.get("decision") != "heal":
                continue
            if datetime.fromisoformat(entry["at"]) >= cutoff:
                count += 1
        except (ValueError, KeyError):
            continue
    return count


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="reconcile", description="对账一次（默认只报告）")
    parser.add_argument("--spec", default=DEFAULT_SPEC)
    parser.add_argument("--cloud", default=DEFAULT_CLOUD)
    parser.add_argument("--live", action="store_true", help="读真实云端（只支持 notify）")
    parser.add_argument("--policy", choices=("notify", "heal"), default="notify")
    parser.add_argument("--max-per-hour", type=int, default=6, help="heal 每小时上限")
    parser.add_argument("--ledger", default=DEFAULT_LEDGER)
    return parser


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv[1:])
    started = time.perf_counter()
    ledger = Path(args.ledger)

    spec = model.parse_ruleset(
        yaml.safe_load(Path(args.spec).read_text(encoding="utf-8"))
    )

    if args.live:
        provider, region, name = reader.target_from_path(args.spec)
        if provider != "aliyun":
            print(f"⛔ live 还不支持 provider={provider}")
            return EXIT_UNREADABLE
        try:
            observed = reader.read_aliyun(name, region)
        except (RuntimeError, ValueError) as exc:
            print(f"⛔ 读不到云端：{exc}")
            return EXIT_UNREADABLE
        target = f"aliyun:{region}/{name}"
    else:
        observed = reader.read_fixture(args.cloud)
        target = args.cloud

    entry: dict = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "event": "reconcile",
        "target": target,
        "spec": args.spec,
        "policy": args.policy,
    }

    def record(**fields: object) -> None:
        entry.update(fields)
        entry["duration_ms"] = int((time.perf_counter() - started) * 1000)
        ledger.parent.mkdir(parents=True, exist_ok=True)
        with ledger.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

    # 读不全就停：带着缺口的"漂移"是假漂移
    if observed["unsupported"]:
        print("\n".join(plan.unreadable_lines(observed)))
        record(decision="refuse-unreadable", unsupported=len(observed["unsupported"]))
        return EXIT_UNREADABLE

    changes = model.diff(spec, observed)
    level, findings = plan.judge(changes)

    print(f"对账：{target}（{'实时' if args.live else '快照'}）")

    if not changes:
        print("✓ 已收敛，和 Git 一致")
        record(decision="converged", drift={}, risk=level)
        return EXIT_CONVERGED

    counts = _counts(changes)
    print(f"漂移：{_summary(counts)}")
    print(f"风险：{level}")

    if args.policy == "notify":
        print("策略：notify —— 只报告，不动手")
        record(decision="report", drift=counts, risk=level)
        return EXIT_DRIFT

    if args.live:
        print("策略：heal —— 但真实云端还不支持写入，这次不动")
        record(decision="refuse-live-heal", drift=counts, risk=level)
        return EXIT_HEAL_FAILED

    if level == "禁止合并":
        print("策略：heal —— 但存在禁止项，拒绝执行")
        for finding in findings:
            if finding.startswith("[禁止合并]"):
                print(f"  · {finding}")
        record(decision="refuse-blocked", drift=counts, risk=level)
        return EXIT_BLOCKED

    if _heals_last_hour(ledger) >= args.max_per_hour:
        print(f"策略：heal —— 但一小时内的自愈次数已达上限 {args.max_per_hour}，降级为只报告")
        record(decision="throttled", drift=counts, risk=level)
        return EXIT_DRIFT

    print("策略：heal —— 拉回 Git 的期望状态")
    outcome = apply.converge(spec, observed, Path(args.cloud))

    if outcome["result"] == "applied":
        print(f"✓ 已执行 {outcome['applied']} 条变更，读回校验：无差异")
        record(decision="heal", drift=counts, risk=level, result="applied", applied=outcome["applied"])
        return EXIT_CONVERGED

    if outcome["result"] == "partial-failure":
        print(f"✗ 执行到第 {outcome['applied'] + 1} 条失败：{outcome['error']}")
        record(
            decision="heal",
            drift=counts,
            risk=level,
            result="partial-failure",
            applied=outcome["applied"],
            error=outcome["error"],
        )
        return EXIT_HEAL_FAILED

    if outcome["result"] == "not-converged":
        print(f"✗ 执行完毕但未收敛，还剩 {outcome['leftover']} 处差异")
        record(decision="heal", drift=counts, risk=level, result="not-converged")
        return EXIT_NOT_CONVERGED

    print("⚠ 云端在读取之后被改过，本次不动")
    record(decision="heal", drift=counts, risk=level, result="state-changed")
    return EXIT_HEAL_FAILED


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
