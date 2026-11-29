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
from pathlib import Path

import model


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
