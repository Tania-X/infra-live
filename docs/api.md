# API 契约

服务默认跑在 `http://127.0.0.1:8000`。机器可读的版本在 `/openapi.json`，交互式文档在 `/docs`。

**以 `/openapi.json` 为准。** 服务起来后 `/docs` 是 Swagger UI、`/redoc` 是 ReDoc，
可以直接在浏览器里试接口。前端类型由 `openapi.json` 生成（`cd web && npm run gen:api`），不要手写。 这份文档解释"为什么"，字段形状看 OpenAPI。响应模型是
`extra="forbid"`：handler 多返回字段会直接 500，避免"字段被静默丢掉"（`pr` / `ticket_id` /
`repo` 都踩过）。

## 端点一览

| Tag | 方法 | 路径 | 作用 |
|---|---|---|---|
| 系统 | GET | `/health` | 健康检查 |
| 资源 | GET | `/targets` | 列出被管理的目标 |
| 资源 | GET | `/targets/{provider}/{region}/{name}` | 期望、现状、差异、巡检；`?live=true` 直读云端。返回 `source` 和 `snapshot_at` |
| 提案 | POST | `/proposals` | 一句话生成提案（写 Git，不碰云） |
| 提案 | GET | `/proposals` | 提案历史（摘要字段） |
| 提案 | GET | `/proposals/{ticket_id}` | 单张 ticket 的完整链路 |
| 提案 | POST | `/proposals/{ticket_id}/pr` | 给草稿开 PR（已开过则复用） |
| 提案 | POST | `/proposals/sync` | 同步 PR 状态与部署回执 |
| 对话 | POST | `/chat` | 运维助手（只有读现状、产提案两个工具） |
| 观测 | GET | `/traces` | 最近的对话 trace |
| 观测 | GET | `/traces/{trace_id}` | 单条 trace 的 span 树 |
| 治理 | GET | `/governance` | 漂移概览与对账记录 |

**这个服务没有 `apply` 接口，而且不应该有。** 执行权在 CI：merge 之后才跑，且只有那条路径持有写凭证。

## 通用约定

- 字段一律 **snake_case**（前端自己转 camelCase）
- 请求和响应都是 `application/json`
- 没有认证、没有限流：只能跑在本机或内网
- 错误一律长这样：

```json
{
  "error": {
    "code": 409,
    "message": "读取不完整，不能给结论",
    "details": { "unsupported": [ ... ] }
  }
}
```

| 状态码 | 含义 |
|---|---|
| 400 | 参数不对（比如 target 不是 `provider/region/name`） |
| 404 | 目标不存在 |
| 409 | 读取不完整，不能给结论 |
| 422 | 意图不合规 / 请求格式不对 |
| 502 | 云端读取失败 |
| 503 | 缺模型 key 或 GitHub token |

## 枚举与语义

**`changes`** 是以 `kind` 为判别键的联合类型：

| kind | 含义 | 字段 |
|---|---|---|
| `add` | 期望里有、现状里没有 | `rule`, `position` |
| `remove` | 现状里有、期望里没有 | `rule`, `position` |
| `modify` | 同一个「端口组」被改了 | `before`, `after` |
| `reorder` | 共有规则的先后变了 | `before[]`, `after[]` |

「端口组」= 同方向 + 同协议 + 同端口 + 同地址族。

**风险等级** `risk.level` 有四个取值：`低` / `中` / `高` / `禁止合并`。

这里有两个不同的风险，别混：

- `risk` —— **这次变更**有多危险（plan 的结论）
- `audit[].level` —— **现状本身**有多危险（巡检的结论）

同一份数据里，`risk.level` 可能是「低」（因为改动是收窄），而 `audit` 里有「禁止合并」（因为现状里 22 对全网开放）。两者都对。

## GET /health

```json
{ "status": "ok" }
```

## GET /targets

从 `envs/` 目录树里发现的目标：

```json
[
  {
    "provider": "aliyun",
    "region": "cn-hangzhou",
    "name": "web-sg",
    "path": "envs/aliyun/cn-hangzhou/web-sg.yaml"
  }
]
```

## GET /targets/{provider}/{region}/{name}

查询参数：`live=false`（默认读本地快照，`true` 直接读云端，需要云凭证）。

```json
{
  "target": "aliyun/cn-hangzhou/web-sg",
  "source": "snapshot",
  "desired": [ { "direction": "ingress", "protocol": "tcp", "ports": "443/443",
                 "peer": "203.0.113.0/24", "action": "accept", "note": "HTTPS" } ],
  "observed": [ { "...": "..." } ],
  "changes": [
    { "kind": "modify",
      "before": { "...": "..." },
      "after":  { "...": "..." } }
  ],
  "risk": { "level": "低", "findings": ["[低] 对端收窄：0.0.0.0/0 → 203.0.113.0/24"] },
  "audit": [ { "level": "禁止合并", "reason": "22/22 对全网（0.0.0.0/0）开放，且是管理端口" } ]
}
```

`source` 只有两种：`snapshot`（本地快照）、`live`（实时读云端）。

## POST /proposals

请求：

```json
{
  "target": "aliyun/cn-hangzhou/web-sg",
  "text": "把 443 收窄到公司网段",
  "open_pr": false
}
```

响应（`open_pr=false` 时 `pr` 为 `null`）：

```json
{
  "target": "aliyun/cn-hangzhou/web-sg",
  "intent": { "op": "set", "rule": { "...": "..." } },
  "yaml": "name: web-sg\nrules:\n  - direction: ingress\n...",
  "diff": "--- 当前\n+++ 提案\n@@ -15,6 +15,6 @@\n-    peer: 0.0.0.0/0\n+    peer: 203.0.113.0/24",
  "changes": [ "..." ],
  "risk": { "level": "低", "findings": [ "..." ] },
  "pr": null,
  "pr_error": null
}
```

`intent` 是模型输出经过 schema 校验后的结果；`yaml` 是这份提案会写入的完整文件内容；`diff` 是「当前文件 → 提案文件」的统一 diff，前端直接按行着色渲染。

`pr` 只有 `open_pr=true` 且开成功时才有值；失败时 `pr` 为 `null`、`pr_error` 给出原因——提案本身不会丢。

响应里还有 `ticket_id`：**每次变更一张 ticket，对应一个 PR**，分支名是 `proposal/<ticket_id>`。

还有 `noop`：提案内容和 Git 现有文件一致时为 `true`——**这类 ticket 不会开 PR**（`POST /proposals/{id}/pr` 返回 409），它只说明"你要的效果已经是这个状态"。

注意 ticket 里有两个不同的差异，别混：

| 字段 | 比较的是 | 用途 |
|---|---|---|
| `diff` | Git 文件 → 提案文件 | 这个 PR 会改什么 |
| `changes` | 期望 → 云端 | merge 后 apply 会把云上改成什么（含之前积压的漂移） |

### 提案（ticket）接口

| 接口 | 作用 |
|---|---|
| `GET /proposals?limit=50` | 提案列表（id、状态、风险、PR） |
| `GET /proposals/{ticket_id}` | 详情：意图、YAML、diff、变更 |
| `POST /proposals/{ticket_id}/pr` | 给草稿开 PR（已有 PR 会复用） |
| `POST /proposals/sync` | 从 GitHub 同步 merged / closed，并记录合入人、commit、时间 |

状态机：`draft → pr_open → merged → applied`，分支 `closed`。

详情里还有链路字段：`investigation`（调查时看到的巡检结论与漂移）、
`result`（apply 的回执）、`merged_by` / `merged_sha` / `merged_at`（审批留痕）。

## POST /chat

请求：

```json
{
  "target": "aliyun/cn-hangzhou/web-sg",
  "messages": [
    { "role": "user", "content": "这个安全组现在有什么风险？" }
  ],
  "open_pr": false
}
```

响应：

```json
{
  "reply": "SSH 22 对全网开放，巡检结论是禁止合并……",
  "tool_calls": ["describe_target"],
  "proposal": null
}
```

`open_pr=true` 时，如果这一轮产出了提案，会直接开 PR，并把链接放进 `proposal.pr`：

```json
{
  "reply": "提案已生成，未执行。",
  "tool_calls": ["describe_target", "propose_change"],
  "proposal": { "intent": {}, "yaml": "...", "diff": "...", "pr": "https://github.com/..." }
```

- 服务端**无状态**：多轮对话由前端把历史一起带上（最多 20 条）
- `tool_calls` 是这次用到的工具名，按顺序：`describe_target` / `propose_change`
- 模型提出变更时，`proposal` 里是和 `POST /proposals` 同构的提案；仍需要人来开 PR

### 追踪

每次对话都会在本地 SQLite 留一条 trace，响应里带 `trace_id`：

```json
{ "reply": "...", "tool_calls": ["describe_target"], "proposal": null, "trace_id": "d8069391b9c64eba" }
```

| 接口 | 作用 |
|---|---|
| `GET /traces?limit=20` | 最近的 trace（目标、工具、耗时、风险） |
| `GET /traces/{trace_id}` | 某条 trace 的 span 树（generation / tool） |

模型只有两个工具，**没有 apply**。它想改云，唯一出路是让人类 merge 一个 PR。

## 前端类型

`/openapi.json` 里所有响应都有 schema（包括 `changes` 的判别联合）。用 `openapi-typescript` 可以直接生成 TS 类型：

```bash
npx openapi-typescript http://127.0.0.1:8000/openapi.json -o web/src/api-types.ts
```
