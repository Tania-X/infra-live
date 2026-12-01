# 页面状态与颜色

> 唯一事实源：`web/src/status.ts`。前端渲染只查那里，不要在各页面另写映射。
> 新增状态时，先加进这张表，再改 `status.ts`，最后才写页面。

## 颜色语义

| token | 颜色 | 含义 |
|---|---|---|
| `chip-ok` | 绿 `#6fae7f` | 安全、已一致、已生效、实时 |
| `chip-warn` | 橙 `#d08a3e` | 中危、待处理、等 review |
| `chip-danger` | 红 `#cf5b52` | 高危、禁止、失败 |
| `chip-neutral` | 灰 | 中性、未知、已关闭、检查中 |
| `chip-info` | 铜绿 | 已合并（等待执行） |

规则：

- 颜色只表达语义，不做装饰；同一事实只出现一次。
- **禁止合并与高危同为描边红**，靠文字区分，不再反色（反色会显得像另一个系统）。
- 任何新状态必须先出现在下面的表里。

## 资源页

| 状态 | 条件 | 文案 | chip |
|---|---|---|---|
| 数据来源 | `source=snapshot` | 快照 | neutral |
| 数据来源 | `source=live` | 实时 | ok |
| 差异 | `changes` 为空 | 已一致 | ok |
| 差异 | `changes` 非空 | N 处待同步 | warn |
| 风险 | `risk.level=低` | 低 | ok |
| 风险 | `risk.level=中` | 中 | warn |
| 风险 | `risk.level=高` | 高 | danger |
| 风险 | `risk.level=禁止合并` | 禁止合并 | danger |
| 快照过期 | 超过 10 分钟 | 数据可能过期 | warn |
| 实时失败 | 502 | 读取失败，显示的是旧数据 | danger |
| 读取不完整 | 409 | 不给结论 | danger |

## 治理页

| 状态 | 条件 | 文案 | chip |
|---|---|---|---|
| 汇总 | 全部 `converged` | 全部收敛 | ok |
| 汇总 | 有目标未收敛 | N 个有漂移 | warn |
| 单行 | `converged` | 一致 | ok |
| 单行 | 未收敛 | N 处差异 | warn |
| 对账 | 无台账记录 | 从未 | neutral |

## 提案页

| 状态 | 条件 | 文案 | chip |
|---|---|---|---|
| 状态 | `draft` | 草稿 | neutral |
| 状态 | `pr_open` | 等 review | warn |
| 状态 | `merged` | 已合并 | info |
| 状态 | `applied` | 已生效 | ok |
| 状态 | `closed` | 已关闭 | neutral |
| 无变更 | `noop=true` | 无变更 | neutral（tag） |
| 风险 | 同资源页 | 低/中/高/禁止合并 | ok/warn/danger/danger |
| 时间轴已完成 | 有对应事实 | 绿点 | ok（点） |
| 时间轴未完成 | 缺事实 | 灰点 | neutral（点） |
| 执行结果 | `applied` | 已生效 | ok |
| 执行结果 | `already-converged` | 已一致 | ok |
| 执行结果 | `refused-*` | 被拒绝 | danger |
| 执行结果 | `write-failed` | 写入失败 | danger |
| 执行结果 | `not-converged` | 写入后未收敛 | danger |
| 执行结果 | `state-changed` | 云端被改动，未执行 | warn |

## 观测页

| 状态 | 条件 | 文案 | chip |
|---|---|---|---|
| trace 结果 | `error` | 失败 | danger |
| trace 结果 | `has_proposal` | 有提案 | warn |
| trace 结果 | 其他 | 仅回答 | neutral |
| 风险 | 同资源页 | 低/中/高/禁止合并 | ok/warn/danger/danger |

## 关于页

| 状态 | 条件 | 文案 | chip |
|---|---|---|---|
| 服务 | `/health` 返回 ok | 正常 | ok |
| 服务 | 请求失败 | 异常 | danger |
| 服务 | 检查中 | 检查中 | neutral |
