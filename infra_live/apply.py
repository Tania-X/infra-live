#!/usr/bin/env python3
"""apply.py —— 把期望状态落到「云」上，然后读回来校验收敛。

现在「云」是 `demos/cloud.json` 一份文件，所以不需要任何凭证。
接阿里云时只需要换掉 `write_cloud()`：把"写一个 JSON 文件"换成调 OpenAPI。

它要解决四件事，这也是它存在的全部理由：

1. **幂等**：已经收敛时再跑一次，什么都不做，退出码 0
2. **半失败**：第 N 步失败，把已经改过的状态落盘，下次接着收敛
3. **拒绝禁止项**：blocked 的变更即使被 merge 进来，apply 也不执行
4. **收敛校验**：执行完再读一次，diff 必须为空才算成功

用法：
    python apply.py --spec envs/aliyun/cn-hangzhou/web-sg.yaml --cloud demos/cloud.json
    python apply.py ... --fail-after 1        # 故意在第 1 步之后失败（演示用）
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

from . import live, model, plan, reader, tickets

EXIT_APPLY_FAILED = 4
EXIT_NOT_CONVERGED = 5
EXIT_STATE_CHANGED = 6

DEFAULT_AUDIT = ".audit/apply.jsonl"


def write_cloud(path: Path, ruleset: dict) -> None:
    """把状态写回「云」。

    先写临时文件再 replace，避免写到一半崩了留下一个坏文件。
    真实实现里这里就是调 Authorize / Revoke 的地方。
    """
    payload = {"name": ruleset["name"], "rules": ruleset["rules"]}
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, path)


def snapshot(ruleset: dict) -> tuple:
    """用来判断"云端有没有被别人改过"：只比语义，不比 note。"""
    return tuple(model.identity(rule) for rule in ruleset["rules"])


def apply_one(rules: list[dict], change: dict) -> list[dict]:
    """执行一条变更，返回新的规则列表。"""
    kind = change["kind"]

    if kind == "add":
        return rules + [change["rule"]]

    if kind == "remove":
        target = model.identity(change["rule"])
        return [r for r in rules if model.identity(r) != target]

    if kind == "modify":
        before = model.identity(change["before"])
        return [change["after"] if model.identity(r) == before else r for r in rules]

    return rules          # reorder 在最后统一按期望顺序排，不在这里做


def normalise_order(rules: list[dict], spec: dict) -> list[dict]:
    """按期望状态的顺序排（顺序即优先级）。

    已经不在期望里的规则（不该出现）留在最后，宁可显眼也不要静默丢掉。
    """
    order = {model.identity(rule): index for index, rule in enumerate(spec["rules"])}
    return sorted(rules, key=lambda r: order.get(model.identity(r), len(order)))


def converge(spec: dict, observed: dict, cloud_path: Path, *, fail_after: int = -1) -> dict:
    """把 observed 收敛到 spec：写回、读回、校验。

    只做执行，不做前置判断——"读不全 / blocked / 已经收敛"由调用方决定，
    因为 apply 和 reconcile 对这些情况的处置不一样（一个报错，一个记账）。

    乐观并发校验在这里做：动手前再读一次，和调用方手里那份比。
    """
    changes = model.diff(spec, observed)

    fresh = reader.read_fixture(cloud_path)
    if snapshot(fresh) != snapshot(observed):
        return {"result": "state-changed", "applied": 0, "error": None}

    rules = list(observed["rules"])
    done = 0
    try:
        for change in changes:
            if fail_after >= 0 and done >= fail_after:
                raise RuntimeError(f"第 {done + 1} 条变更失败（--fail-after 注入）")
            rules = apply_one(rules, change)
            done += 1
    except RuntimeError as exc:
        write_cloud(cloud_path, {"name": spec["name"], "rules": normalise_order(rules, spec)})
        return {"result": "partial-failure", "applied": done, "error": str(exc)}

    write_cloud(cloud_path, {"name": spec["name"], "rules": normalise_order(rules, spec)})

    leftover = model.diff(spec, reader.read_fixture(cloud_path))
    if leftover:
        return {
            "result": "not-converged",
            "applied": done,
            "error": None,
            "leftover": len(leftover),
        }
    return {"result": "applied", "applied": done, "error": None}


def audit(path: Path, entry: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="apply", description="把期望状态落到「云」上")
    parser.add_argument("--spec", default="envs/aliyun/cn-hangzhou/web-sg.yaml", help="期望状态 YAML")
    parser.add_argument("--cloud", default="demos/cloud.json", help="云端状态（现在是 JSON 文件）")
    parser.add_argument("--audit", default=DEFAULT_AUDIT, help="审计日志路径")
    parser.add_argument(
        "--live",
        action="store_true",
        help="写到真实阿里云安全组（默认写 demos/cloud.json）",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="配合 --live：只算不写",
    )
    parser.add_argument(
        "--receipt-json",
        default=None,
        help="把执行结果写成 JSON 文件（CI 回执用）",
    )
    parser.add_argument(
        "--ticket",
        default=None,
        help="把执行回执写回这张 ticket（p-YYYYMMDD-NNN）",
    )
    parser.add_argument(
        "--fail-after",
        type=int,
        default=-1,
        help="执行到第 N 条之后故意失败（演示半失败，-1 表示不注入）",
    )
    return parser


def _receipt(ticket_id: str | None, status: str | None, result: dict) -> None:
    """有 ticket 就把回执落库；ticket 不存在不阻断执行。"""
    if not ticket_id:
        return
    if tickets.get(ticket_id) is None:
        print(f"⚠ ticket {ticket_id} 不存在，回执没记")
        return
    tickets.record_result(ticket_id, status, result)
    if status:
        print(f"ticket {ticket_id} → {status}")


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv[1:])
    spec_path = Path(args.spec)
    cloud_path = Path(args.cloud)
    audit_path = Path(args.audit)
    fail_after = args.fail_after

    spec = model.parse_ruleset(yaml.safe_load(spec_path.read_text(encoding="utf-8")))

    if args.live:
        try:
            provider, region, name = reader.target_from_path(spec_path)
        except ValueError as exc:
            print(f"⛔ {exc}")
            return plan.EXIT_UNREADABLE
        if provider != "aliyun":
            print(f"⛔ live 只支持 aliyun，收到 {provider}")
            return plan.EXIT_UNREADABLE
        try:
            return live.apply_live(
                spec,
                name=name,
                region=region,
                dry_run=args.dry_run,
                ticket_id=args.ticket,
                receipt_path=args.receipt_json,
            )
        except RuntimeError as exc:
            print(f"⛔ {exc}")
            return plan.EXIT_UNREADABLE

    observed = reader.read_fixture(cloud_path)

    entry: dict = {
        "at": datetime.now(timezone.utc).isoformat(),
        "spec": str(spec_path),
        "cloud": str(cloud_path),
        "name": spec["name"],
    }

    # 1. 读不全就不动
    if observed["unsupported"]:
        entry |= {"result": "refused-unreadable", "unsupported": len(observed["unsupported"])}
        audit(audit_path, entry)
        print("\n".join(plan.unreadable_lines(observed)))
        _receipt(args.ticket, None, {"result": "refused-unreadable"})
        return plan.EXIT_UNREADABLE

    changes = model.diff(spec, observed)
    level, findings = plan.judge(changes)
    entry |= {"changes": len(changes), "risk": level}

    # 2. 已经收敛：什么都不做，这就是幂等
    if not changes:
        entry |= {"result": "already-converged"}
        audit(audit_path, entry)
        print(f"已收敛：{cloud_path} 和 {spec_path} 没有差异")
        _receipt(args.ticket, "applied", {"result": "already-converged"})
        return 0

    # 3. 禁止项就算被 merge 进来也不执行
    if level == "禁止合并":
        entry |= {"result": "refused-blocked"}
        audit(audit_path, entry)
        print("⛔ 存在禁止项，apply 拒绝执行：")
        for finding in findings:
            if finding.startswith("[禁止合并]"):
                print(f"  · {finding}")
        print(f"\n退出码 {plan.EXIT_CODE['禁止合并']}")
        return plan.EXIT_CODE["禁止合并"]

    # 4. 执行 + 收敛校验（乐观并发也在里面）
    outcome = converge(spec, observed, cloud_path, fail_after=fail_after)
    result = outcome["result"]

    if result == "state-changed":
        entry |= {"result": result}
        audit(audit_path, entry)
        print("⚠ 云端在我们读取之后被改过，本次不写任何东西。")
        print("  另一个人（或另一个 apply）刚改过同一个目标；请基于最新状态重跑。")
        print(f"退出码 {EXIT_STATE_CHANGED}")
        _receipt(args.ticket, None, {"result": "state-changed"})
        return EXIT_STATE_CHANGED

    if result == "partial-failure":
        entry |= {"result": result, "applied": outcome["applied"], "error": outcome["error"]}
        audit(audit_path, entry)
        print(f"✗ {outcome['error']}")
        print(f"已执行 {outcome['applied']}/{len(changes)} 条，当前状态已落盘；重跑会从剩下的继续。")
        print(f"退出码 {EXIT_APPLY_FAILED}")
        _receipt(args.ticket, None, {"result": "partial-failure", "applied": outcome["applied"], "error": outcome["error"]})
        return EXIT_APPLY_FAILED

    if result == "not-converged":
        entry |= {"result": result, "leftover": outcome["leftover"]}
        audit(audit_path, entry)
        print(f"✗ 执行完毕但未收敛，还剩 {outcome['leftover']} 处差异")
        print(f"退出码 {EXIT_NOT_CONVERGED}")
        _receipt(args.ticket, None, {"result": "not-converged", "leftover": outcome["leftover"]})
        return EXIT_NOT_CONVERGED

    entry |= {"result": "applied", "applied": outcome["applied"]}
    audit(audit_path, entry)
    print(f"✓ 已执行 {outcome['applied']} 条变更，读回校验：无差异")
    _receipt(args.ticket, "applied", {"result": "applied", "applied": outcome["applied"]})
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
