#!/usr/bin/env python3
"""读取云端现状。

这个文件定义的是**一个约定**，现在只有一个实现（fixture），
将来接阿里云时只需要再写一个 `read_aliyun()`，返回同样的形状：

    {
        "name": "web-sg",
        "rules": [规则...],              # 能表达的规则
        "unsupported": [                 # 读不懂的规则，必须显式列出来
            {"raw": {...原始字段...}, "reason": "为什么读不懂"}
        ],
    }

**为什么要有 unsupported：**

真实安全组里会有我们表达不了的东西——引用另一个安全组（只有
`source_group_id`，没有 CIDR）、前缀列表、其他云厂商的特有字段。

这类规则如果被悄悄丢掉，plan 就会得出"云上没这条规则"的结论，
然后提议把本来存在的东西再加一遍；更糟的是被兜底成 `0.0.0.0/0`，
凭空造出一条"全网放行"。

所以这里的规矩是：**读不懂就报告，不猜、不兜底。**
plan 看到 unsupported 会直接拒绝出结论（退出码 3），
除非人显式说 `--ignore-unrepresentable`。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from . import model


def read_fixture(path: str | Path) -> dict:
    """读一份本地快照，当"云端现状"用。

    快照里可以带一个 `unsupported` 列表，用来模拟"云端存在但我们表达不了的规则"。
    """
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    ruleset = model.parse_ruleset(raw)

    unsupported = raw.get("unsupported", [])
    if not isinstance(unsupported, list):
        raise ValueError(f"{path} 的 unsupported 应该是一个列表")

    for item in unsupported:
        if not isinstance(item, dict) or "raw" not in item or "reason" not in item:
            raise ValueError(f"{path} 的 unsupported 每一条都要有 raw 和 reason")

    return {**ruleset, "unsupported": unsupported}


# ---------------------------------------------------------------- 阿里云

def target_from_path(path: str | Path) -> tuple[str, str, str]:
    """从 `envs/<provider>/<region>/<name>.yaml` 里读出目标。目录就是目标。"""
    parts = Path(path).parts
    if "envs" not in parts:
        raise ValueError(
            f"期望状态路径应该是 envs/<provider>/<region>/<name>.yaml，收到 {path}"
        )
    rest = parts[parts.index("envs") + 1:]
    if len(rest) < 3:
        raise ValueError(
            f"期望状态路径应该是 envs/<provider>/<region>/<name>.yaml，收到 {path}"
        )
    return rest[0], rest[1], Path(rest[2]).stem


def _aliyun_client(region: str):
    """延迟导入 SDK：离线跑 fixture 的人不应该被这个依赖挡住。"""
    try:
        from alibabacloud_ecs20140526.client import Client
        from alibabacloud_tea_openapi import models as open_api_models
    except ImportError as exc:
        raise RuntimeError(
            "未安装阿里云 SDK：pip install alibabacloud_ecs20140526"
        ) from exc

    config = open_api_models.Config(
        access_key_id=os.environ.get("ALIBABA_CLOUD_ACCESS_KEY_ID", ""),
        access_key_secret=os.environ.get("ALIBABA_CLOUD_ACCESS_KEY_SECRET", ""),
        region_id=region,
    )
    config.connect_timeout = 5000
    config.read_timeout = 15000
    token = os.environ.get("ALIBABA_CLOUD_SECURITY_TOKEN")
    if token:
        config.security_token = token
    return Client(config)


def _map_permission(perm, direction: str) -> dict:
    """把一条阿里云规则翻译成我们的规则；翻译不了就返回 {"raw", "reason"}。

    注意真实字段名和文档里写的不完全一致：protocol 和 policy 都是首字母大写，
    IPv6 / 安全组引用 / 前缀列表各走各的字段。这里一律用 getattr 取，
    取不到就当成"没有这个字段"，绝不兜底成 0.0.0.0/0。
    """
    raw = {k: v for k, v in perm.to_map().items() if v not in (None, "")}

    protocol = str(getattr(perm, "ip_protocol", "") or "").lower()
    if protocol not in model.PROTOCOLS:
        return {"raw": raw, "reason": f"协议 {protocol!r} 不在我们的模型里"}

    if direction == "ingress":
        peer = (
            getattr(perm, "source_cidr_ip", None)
            or getattr(perm, "ipv6_source_cidr_ip", None)
        )
        other = {
            "source_group_id": getattr(perm, "source_group_id", None),
            "source_prefix_list_id": getattr(perm, "source_prefix_list_id", None),
        }
    else:
        peer = (
            getattr(perm, "dest_cidr_ip", None)
            or getattr(perm, "ipv6_dest_cidr_ip", None)
        )
        other = {
            "dest_group_id": getattr(perm, "dest_group_id", None),
            "dest_prefix_list_id": getattr(perm, "dest_prefix_list_id", None),
        }

    if not peer:
        used = {k: v for k, v in other.items() if v}
        reason = (
            f"对端不是 CIDR，而是 {used}（安全组引用 / 前缀列表），无法表达成单条规则"
            if used
            else "对端既没有 CIDR 也没有可识别字段"
        )
        return {"raw": raw, "reason": reason}

    policy = str(getattr(perm, "policy", "") or "accept").lower()
    if policy not in model.ACTIONS:
        return {"raw": raw, "reason": f"动作 {policy!r} 不在我们的模型里"}

    return {
        "rule": {
            "direction": direction,
            "protocol": protocol,
            "ports": getattr(perm, "port_range", None) or "any",
            "peer": peer,
            "action": policy,
            "note": (getattr(perm, "description", "") or "")[:64],
        },
        "priority": int(getattr(perm, "priority", 1) or 1),
    }


def resolve_security_group(region: str, name: str) -> tuple[str, object]:
    """按名字找到安全组，返回 (id, client)。写操作要用这个 id。"""
    try:
        from alibabacloud_ecs20140526 import models as ecs
    except ImportError as exc:
        raise RuntimeError("未安装阿里云 SDK") from exc

    client = _aliyun_client(region)
    try:
        found = client.describe_security_groups(
            ecs.DescribeSecurityGroupsRequest(region_id=region, security_group_name=name)
        )
    except Exception as exc:
        raise RuntimeError(f"调用阿里云失败：{exc}") from None
    groups = getattr(getattr(found.body, "security_groups", None), "security_group", None) or []
    if not groups:
        raise RuntimeError(
            f"{region} 下找不到名为 {name} 的安全组（也可能是当前凭证看不到它）"
        )
    return groups[0].security_group_id, client


def read_aliyun(name: str, region: str) -> dict:
    """用 ECS OpenAPI 读一个安全组的现状。

    回来的顺序是 (优先级, 规则键) —— 保证同一份云端状态读两次结果完全一致，
    否则"顺序"这一项会产生假变更。
    """
    try:
        from alibabacloud_ecs20140526 import models as ecs
    except ImportError as exc:
        raise RuntimeError("未安装阿里云 SDK") from exc

    sg_id, client = resolve_security_group(region, name)

    mapped: list[tuple[int, dict]] = []
    unsupported: list[dict] = []
    seen: set[tuple] = set()

    for direction in ("ingress", "egress"):
        try:
            resp = client.describe_security_group_attribute(
                ecs.DescribeSecurityGroupAttributeRequest(
                    region_id=region, security_group_id=sg_id, direction=direction
                )
            )
        except Exception as exc:
            raise RuntimeError(f"读规则失败：{exc}") from None
        for perm in getattr(getattr(resp.body, "permissions", None), "permission", None) or []:
            item = _map_permission(perm, direction)
            if "raw" in item:
                unsupported.append(item)
                continue
            key = model.identity(item["rule"])
            if key in seen:
                # 云端允许完全重复的规则；我们不静默合并，把它报出来
                unsupported.append({
                    "raw": {k: v for k, v in perm.to_map().items() if v not in (None, "")},
                    "reason": "与另一条规则完全重复（五个身份字段相同）",
                })
                continue
            seen.add(key)
            mapped.append((item["priority"], item["rule"]))

    mapped.sort(key=lambda pair: (pair[0], model.identity(pair[1])))
    ruleset = model.parse_ruleset(
        {"name": name, "rules": [rule for _, rule in mapped]}
    )
    return {**ruleset, "unsupported": unsupported}
