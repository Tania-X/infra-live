# infra-live

**用 Git 管理云防火墙：AI 提议，Git 审批，CI 执行。**

一句话 → 一份可 review 的 YAML 变更 → PR → 人工 merge → CI 执行 → 回滚就是再提一次反方向的变更。

| 层 | 谁产出 | 载体 |
|---|---|---|
| 意图 | 模型（或人） | 一个受 schema 约束的 JSON |
| 提案 | 代码渲染 | `envs/` 下的 YAML + diff + 风险 + PR |
| 执行 | CI | 只有这条路径持有写凭证 |

这条分工是本项目唯一重要的事：模型不写 YAML、不判风险、不执行；执行权只在 CI，且只在 merge 之后。

## 快速开始

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[aliyun,service,test]"

.venv/bin/infra-live fmt --check          # 规范形检查（CI 用）
.venv/bin/infra-live plan                 # 期望 vs 现状：差多少、危不危险
.venv/bin/infra-live audit --current current.json   # 巡检现状
.venv/bin/python tests.py                 # 65 个测试函数，不需要 pytest
```

界面（需要先构建一次前端）：

```bash
cd web && npm install && npm run build && cd ..
.venv/bin/infra-live serve                # http://127.0.0.1:8000
```

不想装环境也行：

```bash
docker build -t infra-live:0.6.0 .
docker run --rm -p 8000:8000 infra-live:0.6.0 serve --host 0.0.0.0
```

## 界面

![资源](docs/screenshot-resources.png)

页面拆成两块，因为它们是两个不同的问题：

| 面板 | 回答 | 数据 |
|---|---|---|
| 云端现状 | 这个目标**现在**是什么样 | 云端快照 + 巡检结论 |
| Git 期望 vs 云端 | Git **想要**什么、差在哪 | 期望状态 + diff + plan 风险 |

两边不一致 = 还没收敛，**不是故障**。真实链路里由 reconcile/apply 拉回；真实写在私有部署仓，merge 后由 CI 执行。

![对话](docs/screenshot-chat.png)

对话页里能看到模型调了哪些工具（`describe_target` / `propose_change`），提案卡片标着「未执行 · 要人来开 PR 并 merge」，下面是**当前文件 → 提案文件**的彩色 diff。

输入框旁边有个开关：「出提案后直接开 PR」。关着的时候提案只是草稿；打开才会把同一份内容推成 PR——**PR 的 merge 仍然由你在 GitHub 决定**。

前端在 `web/`（Vite + React + TypeScript），构建产物由 `infra-live serve` 托管。

## 核心概念

### 目录即目标

```
envs/
  aliyun/
    cn-hangzhou/
      web-sg.yaml        # 阿里云 cn-hangzhou 下、名为 web-sg 的安全组
```

路径说明"改的是哪个对象"，YAML 里只写期望状态。**云上的 ID 不进 Git**：适配层用 `(provider, region, name)` 解析目标，解析不到或有歧义就报错——不猜。

以后接 docker 就是 `envs/docker/local/web-net.yaml`，管道一行不用改。

### 一条规则

```yaml
- direction: ingress
  protocol: tcp
  ports: 22/22        # 或 any
  peer: 198.51.100.7/32
  action: accept
  note: "SSH，仅固定出口 IP"   # 只给人看，不参与比对
```

五个身份字段，多一个都不算同一条规则。**没有 `priority` 字段——列表顺序就是优先级**：插入一条不会让后面的规则都算"变了"，只有真的调换先后才报「顺序变化」。

归一化只有一个定义：`dump` 的输出。`fmt` = `dump(parse(文件))`；`fmt --check` 只比对不写。代价是它会重排文件并丢掉 `#` 注释。

### 变更只有四种

| 符号 | 含义 | 怎么来的 |
|---|---|---|
| `~` | 修改 | 同方向 + 同协议 + 同端口 + 同地址族的两条规则，一条删一条加，配对成一处修改 |
| `+` | 新增 | 期望里有、现状里没有 |
| `-` | 删除 | 现状里有、期望里没有 |
| `↕` | 顺序变化 | 两边共有规则的先后不一样了 |

云上并没有"改一条规则"这个动作，它永远是一删一加；配对只是为了让人一眼看懂。

## 命令

| 命令 | 回答什么 | 写什么 |
|---|---|---|
| `infra-live plan` | 这次改得对不对 | 不写 |
| `infra-live audit` | 现在安不安全 | 不写 |
| `infra-live propose` | 一句话 → 提案 | 写 Git（可选开 PR） |
| `infra-live apply` | 把差异落到云上 | 写云（默认假云端；`--live` 写真实安全组） |
| `infra-live openapi` | 导出 OpenAPI 契约 | 只写文件 |
| `infra-live reconcile` | 现在有没有漂移、要不要修 | 按策略（默认只报告） |
| `infra-live fmt` | 规范形 | 只改本地文件 |
| `infra-live serve` | 查询、对话、提案 | 不写云 |

### 退出码

| 码 | 含义 |
|---|---|
| 0 | 可合并（低 / 中） |
| 1 | 高风险，需人工逐条确认 |
| 2 | 禁止合并（如管理端口对全网开放） |
| 3 | 读取不完整，结论不可用 |
| 4 | apply 中途失败（状态已落盘，可重跑） |
| 5 | apply 执行完毕但未收敛（bug） |
| 6 | 云端在读取之后被改过，本次不写 |

## AI：只填字段，不写 YAML

```bash
export DEEPSEEK_API_KEY=...                          # 只放环境变量
.venv/bin/infra-live propose "把 443 只允许 203.0.113.0/24 访问"
.venv/bin/infra-live propose --intent intent.example.json   # 不调模型，离线回放
```

| 谁 | 干什么 |
|---|---|
| 模型 | 只输出 `{"op": "set", "rule": {...}}` 或 `{"op": "remove", ...}` |
| 代码 | 校验 → 套用到规则集 → 写规范形 → 算 diff → 判风险 |

校验分两层：Pydantic 管形状（字段名、枚举、多余字段），规则模型管语义（端口区间、CIDR 掩码）。`propose --schema` 打印 JSON Schema，换支持结构化输出的模型时直接当 `response_format` 用。

对话（`POST /chat`）把同一套能力包成两个工具：`describe_target`（只读）和 `propose_change`（产提案）。**没有 apply 工具**——模型想改云，唯一出路是让人类 merge 一个 PR。

## 读取：读不懂就停下

真实安全组里有我们表达不了的东西——引用另一个安全组（只有 `source_group_id`、没有 CIDR）、前缀列表、其他厂商的特有字段。

这类规则如果被悄悄丢掉，diff 就会得出"云上没这条规则"的结论。所以 `reader` 的约定是：

```python
{"name": ..., "rules": [...], "unsupported": [{"raw": {...}, "reason": "..."}]}
```

`plan` 看到 `unsupported` 非空，**直接退出码 3，不给结论**。确实要跳过得显式加 `--ignore-unrepresentable`，结果里会一直带着警告。

`reader.read_aliyun()` 已经对着真实安全组联调过。它踩过的坑（阿里云返回大写的 `TCP`/`Accept`、IPv6 走另一个字段、安全组引用没有 CIDR）都有离线测试钉着——这就是"只改实现层"的具体含义。

## 执行：假云端先把"写"走顺

```bash
cp current.json demos/cloud.json
.venv/bin/infra-live apply --spec envs/aliyun/cn-hangzhou/web-sg.yaml --cloud demos/cloud.json
```

它要解决五件事：**幂等**、**半失败可续**、**拒绝禁止项**（blocked 就算被 merge 进来也不执行）、**收敛校验**（写完读回来再 diff 一次）、**乐观并发**（动手前再读一次，别人改过就中止）。

乐观并发是有上限的：云端没有"比较并交换"这种原子接口，它只能把"读→写"的窗口缩到最小，**降低概率但不保证**。真正的互斥靠串行，那属于部署层。

审计写在 `.audit/apply.jsonl`（不进 Git）。

### 真实云端

默认写假云端（`demos/cloud.json`）。加 `--live` 才写阿里云安全组：

```bash
infra-live apply --live --dry-run --spec envs/aliyun/cn-hangzhou/video2sop.yaml
infra-live apply --live --spec envs/aliyun/cn-hangzhou/video2sop.yaml
```

护栏（每条都有代码挡着）：

| 情况 | 处置 |
|---|---|
| 读不全 | 不写，退出码 3 |
| 有禁止项 | 不写，退出码 2 |
| 有顺序变更 | 不写（优先级重排风险高，拆成删+增） |
| 写之前发现云端被改过 | 不写，退出码 6 |
| 写完读回还有差异 | 退出码 5 |

凭证是 `ALIBABA_CLOUD_ACCESS_KEY_ID` / `ALIBABA_CLOUD_ACCESS_KEY_SECRET`（需要写权限）。
**只放在私有部署仓库的 secrets 里**，公开仓库不持有任何云凭证。

## 对账与自愈

`apply` 是人已经决定要改；`reconcile` 是**自己判断现在该不该动**。

```bash
infra-live reconcile --spec envs/aliyun/cn-hangzhou/web-sg.yaml --cloud demos/cloud.json
# 漂移：2 处修改 / 风险：低 / 策略：notify —— 只报告，不动手   （退出码 1）

infra-live reconcile ... --policy heal
# ✓ 已执行 2 条变更，读回校验：无差异                          （退出码 0）
```

**铁律：自愈不发明状态。** 它只把对象拉回 Git 里那个已知状态——和 Argo CD 的 `selfHeal` 同一条规则。**模型不在自愈回路上**：一旦让 AI 决定"该修成什么样"，就等于绕开了 PR 审批。

护栏：

| 情况 | 处置 |
|---|---|
| blocked（如管理端口对全网开放） | 拒绝执行，退出码 2 |
| 读不全 | 拒绝执行，退出码 3 |
| 一小时内自愈超过上限（默认 6 次） | 降级为只报告，退出码 1 |
| 云端在读取后被改过 | 不动，退出码 4 |
| 真实云端 + heal | 明确拒绝（reconcile 的 live heal 还没接 `apply --live`），退出码 4 |

每次跑都写一条台账到 `.audit/reconcile.jsonl`：什么时候、差在哪、决定了什么、做没做、结果如何。

```json
{"at":"...","event":"reconcile","target":"demos/cloud.json","policy":"heal",
 "decision":"heal","drift":{"add":0,"remove":0,"modify":2,"reorder":0},
 "risk":"低","result":"applied","applied":2,"duration_ms":3}
```

### 一次扫一遍

```bash
infra-live reconcile --all --live        # 扫 envs/ 下所有目标
```

```
=== 汇总 ===
  aliyun/cn-hangzhou/web-sg        漂移 2 处
  aliyun/cn-hangzhou/app-sg        一致
```

退出码取所有目标里最严重的那个，方便挂到 cron 上。

## 治理面板

![治理](docs/screenshot-governance.png)

「治理」页把两件事放在一起：**现在**漂没漂（按当前快照算出来的），**上次对账**做了什么（读台账）。

服务只读，不会自动修——自愈只能由 CLI / cron 触发，这是刻意的。

## 巡检：现状 vs 变更

`plan` 判"这次改了什么"，`audit` 判"现在是什么样"。同一套风险规则，措辞不同。

```bash
.venv/bin/infra-live audit --live aliyun/cn-hangzhou/video2sop
```

它只读、只打印。发现的问题要走正常提案流程——**巡检不给你快捷方式**，否则就绕过了 Git 审批。

`scripts/audit-daily.sh` 是"跑一次"的逻辑，**仓库里不含任何定时器**：什么时候跑、结果发到哪，是运维决策。

## HTTP 服务

```bash
.venv/bin/infra-live serve        # 默认 127.0.0.1:8000
```

| 接口 | 作用 |
|---|---|
| `GET /health` | 活着没 |
| `GET /targets` | 有哪些目标 |
| `GET /targets/{p}/{r}/{n}?live=false` | 差多少 + 安不安全；`?live=true` 直读云端 |
| `GET /proposals` | 提案历史（摘要） |
| `GET /proposals/{id}` | 单张 ticket 的完整链路 |
| `POST /proposals/{id}/pr` | 给草稿开 PR（已开则复用） |
| `POST /proposals/sync` | 同步 PR 状态与部署回执 |
| `GET /traces` | 最近的对话 trace |
| `GET /traces/{id}` | 单条 trace 的 span 树 |
| `GET /governance` | 漂移概览与对账记录 |
| `POST /proposals` | 一句话 → 提案 |
| `POST /chat` | 多轮对话 |

契约：`/openapi.json` 有全部响应 schema（含 `changes` 的判别联合），人读版在 [docs/api.md](docs/api.md)。

**服务里没有 `apply`，也不应该有。** 一旦服务能执行，"审批"就从 merge 变成了点按钮。服务现在没有认证和限流，只能跑在本机或内网。

## 事件日志

除了 trace，每次对话还会在 `.audit/events.jsonl` 记一条元数据事件（目标、工具、耗时、是否提案），**不记内容**。要调试可以：

```bash
INFRA_LIVE_LOG_CONTENT=1 infra-live serve    # 内容和回复截断到 200 字
```

## 提案（ticket）

![提案](docs/screenshot-proposals.png)

**每次从界面发起变更 = 一张 ticket = 一个 Git PR。**

```
p-20261129-001
```

```
draft ──开 PR──► pr_open ──merge──► merged ──apply──► applied
   └────────────────────────────────────► closed（人关掉 PR）

noop（文件没有变化）──► closed（创建时自动关闭）
```

三条约定：

- id 是"日期 + 当日序号"，PR 分支直接用 `proposal/<id>`——从 Git 能反查到台账
- 一张 ticket 只对应一个 PR，重复点会复用已有的，不会开出一堆同义 PR
- merge / closed 由服务**同步 GitHub** 更新，不要求 CI 回调服务

存在 `.audit/proposals.db`（SQLite）。`POST /proposals/sync` 或页面上的「同步 PR 状态」会刷新。

ticket 详情页把五段链路画在一起：

```
需求 ──► 调查 ──► 方案 ──► 审批 ──► 结果
```

| 阶段 | 存了什么 | 谁写 |
|---|---|---|
| 需求 | 原话、目标、时间 | 创建时 |
| 调查 | 模型下判断前看到的巡检结论、漂移、风险 | 生成提案时 |
| 方案 | 意图、YAML、diff、PR | 生成 / 开 PR |
| 审批 | 合入人、merge commit、时间 | `sync` 从 GitHub 取 |
| 结果 | 执行是成是败、执行了几条 | `apply --ticket` |

```bash
infra-live apply --spec ... --cloud ... --ticket p-20261130-001
# ✓ 已执行 2 条变更，读回校验：无差异
# ticket p-20261130-001 → applied
```

### 回执：CI 的结果怎么回到 ticket

部署在**私有仓库**里跑，CI 上的 ticket 库是临时的，本地服务又在 NAT 后面——
所以回执走"邮箱"模式：

```
deploy workflow 跑完 apply
   └─ 在 PR 评论里留一条回执（人看的正文 + 机器看的隐藏标记）
        <!-- infra-live:receipt {"ticket":"p-...","result":"applied"} -->

本地服务每 30 秒轮询一次
   └─ 从 deploy 仓库已合并的 PR 里读 Ticket: p-...
      └─ 找到回执 → ticket 变 applied
```

- 只认 `github-actions[bot]` 发的回执，人在评论里写同样的标记不算
- 没有 `Ticket:` 的 PR 不写回执，不猜
- 轮询间隔用 `INFRA_LIVE_POLL_SECONDS` 调（默认 30，设 0 关闭）

## 观测：本地 trace 库

![观测](docs/screenshot-observability.png)

每次对话一条 trace，落 **SQLite**（`.audit/traces.db`），页面上直接看：

| 层 | 记什么 |
|---|---|
| trace | 目标、输入、回复、工具序列、风险、总耗时、错误 |
| generation | 模型、输入、输出、token 用量、耗时 |
| tool | 工具名、入参、返回（或错误） |

为什么不用 Langfuse 自托管：它背后是 ClickHouse + MinIO + Redis + Postgres，一套几个 G 内存，对"演示可观测性"太重。这里只保留真正有用的部分，一个 SQLite 文件就够。

```bash
curl localhost:8000/traces            # 最近的 trace
curl localhost:8000/traces/<id>       # 某一条的 span 树
```

### Langfuse 仍然可选

如果以后要接标准 LLM 观测平台，`tracing.py` 会通过官方 SDK 把同一棵树再发一份到 Langfuse——**不配置就完全静默**。

```bash
pip install -e ".[observability]"
export LANGFUSE_PUBLIC_KEY=... LANGFUSE_SECRET_KEY=... LANGFUSE_HOST=http://localhost:3000
```

想本地跑 Langfuse 的话，`deploy/langfuse.yaml` 是 v3 全套（6 个容器，内存几个 G），首次启动会自动建好项目并固定 API key（`pk-lf-local` / `sk-lf-local`）。**这属于可选演示，不是默认路径。**

已经用假收集器验证过 SDK 发出的 OTLP 报文：根 span `chat`、子 span `llm.complete`（generation）、模型名、输入输出、usage、metadata.target 都在。

## 开发流程

main 受保护，**改动一律走 PR**。`plan` 和 `web` 两个检查必须绿才能合。

```bash
git switch -c feat/xxx
# 改代码
# 改了后端模型的话，重新导出契约和前端类型：
#   infra-live openapi > openapi.json
#   cd web && npm run gen:api
git commit -m "feat(scope): 一句话"
git push -u origin feat/xxx
# 然后去 GitHub 开 PR
```

接口调试：服务起来后打开 `/docs`（Swagger UI）或 `/redoc`。前端类型是
`web/src/generated/api.d.ts`，由 `openapi.json` 生成，**不要手改**；没重新生成 CI 会红。

版本用 tag（`v0.6.0`）。

## 运行时数据目录

代码、界面、演示数据在公开仓；**真实的安全组配置在私有部署仓**。一个服务实例只需要指过去：

```bash
INFRA_LIVE_ROOT=/path/to/infra-live-deploy \
GITHUB_REPO=Tania-X/infra-live-deploy \
INFRA_LIVE_DEPLOY_REPO=Tania-X/infra-live-deploy \
INFRA_LIVE_PROPOSALS=$INFRA_LIVE_ROOT/.audit/proposals.db \
INFRA_LIVE_TRACES=$INFRA_LIVE_ROOT/.audit/traces.db \
infra-live serve
```

- `INFRA_LIVE_ROOT`：被管理的仓库（`envs/`、`current.json` 从这读），默认当前目录
- 界面永远从代码仓的 `web/dist` 出，不需要复制
- 不设这些变量时就是原来的演示模式（`web-sg`）
- **服务读的是本地 checkout**：部署仓要跟上远端（`git pull`），否则页面显示的是旧状态；
  `current.json` 也要重新生成，或用页面上的「刷新（实时）」

## 部署

```bash
docker compose up      # http://127.0.0.1:8000
```

镜像多阶段构建（node 打前端 → 产物进运行镜像），非 root 运行。国内拉不动官方基础镜像时：

```bash
docker build \
  --build-arg PYTHON_IMAGE=docker.m.daocloud.io/library/python:3.12-slim \
  --build-arg NODE_IMAGE=docker.m.daocloud.io/library/node:22-alpine .
```

`compose.yaml` 里的密钥从宿主环境读，**不要**写进文件——它是要进 Git 的。

CI 有三个 job：`plan`（PR 上跑 fmt / tests / plan 并贴评论）、`web`（npm ci + build）、`image`（构建镜像并在镜像里跑一遍）。

## 现在不做的

- **公开仓写真实云**：公开仓永远不持有云凭证。真实写路径在私有部署仓，由 merge 后的 CI 执行；那个安全组的 22 和 3389 仍对全网开放，写操作必须先过风险判定。
- **多资源类型**：只有安全组。等第二个载体出现再谈抽象，那时才需要拆领域模型。
- **认证与限流**：服务只跑本机/内网。
- **定时器**：只有脚本，没有 cron/launchd。

## License

MIT © max
