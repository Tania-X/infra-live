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
    parser.add_argument("--all", action="store_true", help="扫一遍 envs/，逐目标对账")
    parser.add_argument("--policy", choices=("notify", "heal"), default="notify")
    parser.add_argument("--max-per-hour", type=int, default=6, help="heal 每小时上限")
    parser.add_argument("--ledger", default=DEFAULT_LEDGER)
    return parser


def _display_target(spec_path: Path) -> str:
    """台账里写的目标名。路径不合约定时退回文件名，别因为展示失败而中断对账。"""
    try:
        provider, region, name = reader.target_from_path(spec_path)
        return f"{provider}/{region}/{name}"
    except ValueError:
        return spec_path.stem


def _read_target(args, spec_path: Path) -> tuple[dict, str, bool]:
    """返回 (observed, 数据来源标签, 是否实时)。"""
    if args.live:
        provider, region, name = reader.target_from_path(spec_path)
        if provider != "aliyun":
            raise ValueError(f"live 还不支持 provider={provider}")
        return reader.read_aliyun(name, region), f"aliyun/{region}/{name}", True
    return reader.read_fixture(args.cloud), args.cloud, False


def check(
    spec: dict,
    observed: dict,
    target: str,
    *,
    args: argparse.Namespace,
    spec_path: Path,
    live: bool,
    cloud: str,
) -> tuple[int, str]:
    """对一个目标做一次对账。返回 (退出码, 一行摘要)。

    `target` 是环境目标（aliyun/cn-hangzhou/web-sg），`cloud` 是这次读的数据源。
    """
    started = time.perf_counter()
    ledger = Path(args.ledger)
    entry: dict = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "event": "reconcile",
        "target": target,
        "cloud": cloud,
        "spec": str(spec_path),
        "policy": args.policy,
    }

    def record(**fields: object) -> None:
        entry.update(fields)
        entry["duration_ms"] = int((time.perf_counter() - started) * 1000)
        ledger.parent.mkdir(parents=True, exist_ok=True)
        with ledger.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

    if observed["unsupported"]:
        print("\n".join(plan.unreadable_lines(observed)))
        record(decision="refuse-unreadable", unsupported=len(observed["unsupported"]))
        return EXIT_UNREADABLE, "读取不完整"

    changes = model.diff(spec, observed)
    level, findings = plan.judge(changes)
    print(f"对账：{target}（来源：{cloud}）")

    if not changes:
        print("✓ 已收敛，和 Git 一致")
        record(decision="converged", drift={}, risk=level)
        return EXIT_CONVERGED, "一致"

    counts = _counts(changes)
    print(f"漂移：{_summary(counts)}")
    print(f"风险：{level}")

    if args.policy == "notify":
        print("策略：notify —— 只报告，不动手")
        record(decision="report", drift=counts, risk=level)
        return EXIT_DRIFT, f"漂移 {sum(counts.values())} 处"

    if live:
        print("策略：heal —— 但真实云端还不支持写入，这次不动")
        record(decision="refuse-live-heal", drift=counts, risk=level)
        return EXIT_HEAL_FAILED, "真实云端不支持自愈"

    if level == "禁止合并":
        print("策略：heal —— 但存在禁止项，拒绝执行")
        for finding in findings:
            if finding.startswith("[禁止合并]"):
                print(f"  · {finding}")
        record(decision="refuse-blocked", drift=counts, risk=level)
        return EXIT_BLOCKED, "禁止项，拒绝自愈"

    if _heals_last_hour(ledger) >= args.max_per_hour:
        print(f"策略：heal —— 但一小时内的自愈次数已达上限 {args.max_per_hour}，降级为只报告")
        record(decision="throttled", drift=counts, risk=level)
        return EXIT_DRIFT, "超频，降级为报告"

    print("策略：heal —— 拉回 Git 的期望状态")
    outcome = apply.converge(spec, observed, Path(args.cloud))

    if outcome["result"] == "applied":
        print(f"✓ 已执行 {outcome['applied']} 条变更，读回校验：无差异")
        record(decision="heal", drift=counts, risk=level, result="applied", applied=outcome["applied"])
        return EXIT_CONVERGED, f"已自愈 {outcome['applied']} 条"

    if outcome["result"] == "partial-failure":
        print(f"✗ 执行到第 {outcome['applied'] + 1} 条失败：{outcome['error']}")
        record(
            decision="heal", drift=counts, risk=level,
            result="partial-failure", applied=outcome["applied"], error=outcome["error"],
        )
        return EXIT_HEAL_FAILED, "自愈半失败"

    if outcome["result"] == "not-converged":
        print(f"✗ 执行完毕但未收敛，还剩 {outcome['leftover']} 处差异")
        record(decision="heal", drift=counts, risk=level, result="not-converged")
        return EXIT_NOT_CONVERGED, "自愈后未收敛"

    print("⚠ 云端在读取之后被改过，本次不动")
    record(decision="heal", drift=counts, risk=level, result="state-changed")
    return EXIT_HEAL_FAILED, "云端已变，未动手"


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv[1:])

    if not args.all:
        spec_path = Path(args.spec)
        spec = model.parse_ruleset(yaml.safe_load(spec_path.read_text(encoding="utf-8")))
        try:
            observed, cloud, live = _read_target(args, spec_path)
        except (RuntimeError, ValueError) as exc:
            print(f"⛔ 读不到云端：{exc}")
            return EXIT_UNREADABLE
        code, _ = check(
            spec, observed, _display_target(spec_path),
            args=args, spec_path=spec_path, live=live, cloud=cloud,
        )
        return code

    # --all：扫一遍 envs/，逐个对账，最后给一张汇总
    paths = sorted(Path("envs").rglob("*.yaml"))
    if not paths:
        print("envs/ 下没有期望状态")
        return EXIT_CONVERGED

    worst = 0
    rows: list[tuple[str, str]] = []
    for spec_path in paths:
        provider, region, name = reader.target_from_path(spec_path)
        spec = model.parse_ruleset(yaml.safe_load(spec_path.read_text(encoding="utf-8")))
        try:
            observed, cloud, live = _read_target(args, spec_path)
        except (RuntimeError, ValueError) as exc:
            print(f"⛔ {provider}/{region}/{name}：{exc}")
            rows.append((f"{provider}/{region}/{name}", "读取失败"))
            worst = max(worst, EXIT_UNREADABLE)
            continue
        code, summary = check(
            spec, observed, _display_target(spec_path),
            args=args, spec_path=spec_path, live=live, cloud=cloud,
        )
        rows.append((f"{provider}/{region}/{name}", summary))
        worst = max(worst, code)
        print()

    print("=== 汇总 ===")
    for name, summary in rows:
        print(f"  {name:<32} {summary}")
    return worst


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
