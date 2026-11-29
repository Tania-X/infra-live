# infra-live

**一句话：改 YAML → 跑一条命令 → 看到「云端还差什么」和「这事危险吗」。**

这就是 GitOps 最小闭环里，唯一属于「业务」的那一段。后面的 CI、PR、AI 都是往这个结论上加壳。

## 跑起来

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[aliyun,service,test]"

.venv/bin/infra-live fmt                           # 把 envs/*.yaml 写成规范形
.venv/bin/infra-live fmt --check                   # 只检查（CI 用，不规范就返回 1）

.venv/bin/infra-live plan                          # 正常场景，退出码 0
.venv/bin/infra-live plan demos/web-sg-redis.yaml   # 反面场景，退出码 2

.venv/bin/python tests.py                         # 25 条行为测试
```

打开 PR 时，GitHub Actions 会自动跑上面这三件事，把结果贴成评论，
并按退出码决定这个 PR 是绿的还是红的。见 `.github/workflows/plan.yml`。

## 文件

| 位置 | 是什么 |
|---|---|
| `envs/<provider>/<region>/<name>.yaml` | 期望状态。路径就是目标 |
| `demos/*.yaml` | 反面样例，**CI 不检查**——故意写坏的样本不该让每次 PR 都变红 |
| `current.json` | 云端现状。用一份快照假装本地的「云」 |
| `infra_live/model.py` | 规范形 + 比对：`parse` / `dump` / `diff` |
| `infra_live/reader.py` | 读取现状；读不全就报告，不猜 |
| `infra_live/plan.py` | 判风险 + 打印 |
| `infra_live/audit.py` | 巡检**现状**，只出结论、不改任何东西 |
| `infra_live/apply.py` | 把差异落到「云」上，读回校验 |
| `infra_live/intent.py` | 意图的 JSON Schema 与校验（Pydantic） |
| `infra_live/propose.py` | 一句话 → 意图 JSON → 规则变更（`--pr` 直接开 PR） |
| `infra_live/chat.py` | 对话：模型可以查、可以提议，**没有执行工具** |
| `infra_live/llm.py` | 所有模型调用的唯一出口 |
| `infra_live/github_pr.py` | 建分支 / 写文件 / 开 PR |
| `infra_live/fmt.py` | 把 YAML 写成规范形 |
| `infra_live/service.py` | HTTP 服务：只查询、对话和提案，**没有 apply** |
| `infra_live/api_models.py` | 和前端的契约：请求/响应形状，导出 OpenAPI |
| `docs/api.md` | 给人看的接口契约（前端照着这个写） |
| `web/` | 前端：Vite + React + TS，三页（资源 / 对话 / 关于） |
| `infra_live/cli.py` | 命令行入口：`infra-live <plan|audit|apply|propose|fmt|serve>` |
| `tests.py` | 25 条行为测试，不依赖 pytest |
| `pyproject.toml` | 包元数据、依赖、命令行入口 |
| `Dockerfile` / `compose.yaml` | 镜像与服务编排 |
| `audit-targets.txt` | 定时巡检的目标清单（只有名字，不含规则） |
| `scripts/audit-daily.sh` | 每天跑一次只读巡检，报告写本地 `.audit/` |

## 目录即目标

```
envs/
  aliyun/
    cn-hangzhou/
      web-sg.yaml        # 阿里云 cn-hangzhou 下、名为 web-sg 的安全组
```

路径说明"改的是哪个对象"，YAML 里只写期望状态（kind + rules）。

**云上的 ID 不进 Git。** 适配层用 `(provider, region, name)` 去解析目标；解析不到、或者重名有歧义，就报错——和"读不懂的规则"同一个原则：不猜。

以后接 docker 就是 `envs/docker/local/web-net.yaml`，管道一行不用改。

## 一条规则长什么样

五个身份字段，多一个都不算同一条规则：

```yaml
- direction: ingress
  protocol: tcp
  ports: 22/22        # 或 any
  peer: 198.51.100.7/32
  action: accept
  note: "SSH，仅固定出口 IP"   # 只给人看，不参与比对
```

**没有 priority 字段——列表顺序就是优先级**。插入一条不会让后面的规则都算"变了"，
只有真的调换先后，才会出现一处「顺序变化」。

## 归一化 = 解析 + 按规范打印

- `parse` 宽松：`22`、裸 IP、`-1/-1`、`1/65535` 都认
- `dump` 严格：只输出规范形
- `fmt` = `dump(parse(文件))`，写回文件；`--check` 只比对不写

代价：`fmt` 会重排文件并**丢掉 `#` 注释**。要保留注释得换按位置解析的 YAML 库。

## 变更只有四种

| 符号 | 含义 | 怎么来的 |
|---|---|---|
| `~` | 修改 | 同方向 + 同协议 + 同端口 + 同地址族的两条规则，一条要删、一条要加，配对成一处修改 |
| `+` | 新增 | 期望里有、现状里没有 |
| `-` | 删除 | 现状里有、期望里没有 |
| `↕` | 顺序变化 | 两边共有规则的先后不一样了 |

`修改` 是配对出来的，云上并没有"改一条规则"这个动作——它永远是删一条加一条。
配成一行只是为了让人一眼看懂：`443 ← 0.0.0.0/0 → 203.0.113.0/24`。

## AI 提案（`propose.py`）

一句话变成一条规则变更，但**模型只填一个 JSON**：

```bash
export DEEPSEEK_API_KEY=...                                  # 只放环境变量
.venv/bin/infra-live propose "把 443 只允许 203.0.113.0/24 访问"
.venv/bin/infra-live propose --intent intent.example.json      # 不调模型，调试用
.venv/bin/infra-live propose "..." --write                     # 写回 YAML（不提交）

# 直接开 PR（需要 GITHUB_TOKEN；只改 envs 下这一个文件，不开 merge）
export GITHUB_TOKEN=... GITHUB_REPO=Tania-X/infra-live GITHUB_BASE=main
.venv/bin/infra-live propose "把 HTTP 80 也收窄到公司网段" --pr
```

分工是这里唯一重要的事：

| 谁 | 干什么 |
|---|---|
| 模型 | 只输出 `{"op": "set", "rule": {...}}` 或 `{"op": "remove", ...}` |
| 代码 | 校验字段 → 套用到规则集 → 写规范形 YAML → 算 diff → 判风险 |

模型不写 YAML、不判风险、不执行。它给的是"想要什么"，差多少、危不危险仍然是 `plan.py` 算的。

校验分两层，各管一段：

| 层 | 管什么 | 在哪 |
|---|---|---|
| Pydantic | 形状：字段名、枚举、多余字段 | `intent.py` |
| 规则模型 | 语义：端口区间、CIDR 掩码、协议与端口是否匹配 | `model.py` |

`propose.py --schema` 会打印 JSON Schema。换成支持结构化输出的模型时，直接把它作为 `response_format` 传过去，模型在解码层就被约束住了。

## 定时巡检

```bash
bash scripts/audit-daily.sh        # 手动跑一次；报告写进 .audit/
```

它只是"跑一次"的逻辑，**仓库里不含任何定时器**。要每天跑，用你自己的 cron / launchd / CI 去调这个脚本——什么时候跑、结果发到哪，是运维决策，不该由代码替你做。

有风险时弹一条 macOS 通知；报告只落在本地 `.audit/`，不进 Git。

**为什么不在 GitHub Actions 里跑：** 这个仓库是公开的，Actions 日志和 issue 也是公开的。把第三方的安全组敞口贴上去，等于给攻击者一张地图。等仓库转私有、或把结果写进私有仓库/对象存储，再挪到 CI——workflow 写法不用变，只换结果的去处。

## Docker

```bash
docker build -t infra-live:0.2.0 .

docker run --rm infra-live:0.2.0 plan
docker run --rm infra-live:0.2.0 audit --current current.json
docker run --rm -p 8000:8000 infra-live:0.2.0 serve --host 0.0.0.0
```

或者直接起服务：

```bash
docker compose up          # http://127.0.0.1:8000
```

镜像里已经装好 `[service,aliyun]`，用非 root（uid 10001）跑，`envs/` 和 `current.json` 打进了镜像当默认值，实际使用时用卷挂载覆盖。

**国内拉不动官方基础镜像**时，换个源：

```bash
docker build --build-arg PYTHON_IMAGE=docker.m.daocloud.io/library/python:3.12-slim .
# 或
PYTHON_IMAGE=docker.m.daocloud.io/library/python:3.12-slim docker compose up
```

`compose.yaml` 里两个密钥都从宿主环境读，**不要**写进文件——它是要进 Git 的。

## 界面

![资源](docs/screenshot-resources.png)

![对话](docs/screenshot-chat.png)

前端在 `web/`：Vite + React + TypeScript。构建产物由 `infra-live serve` 直接托管，所以起服务就是完整应用。

```bash
cd web && npm install && npm run dev   # 开发，自动代理到 127.0.0.1:8000
cd web && npm run build                # 产物进 web/dist，被 FastAPI 托管
```

## HTTP 服务

```bash
.venv/bin/infra-live serve            # 或 .venv/bin/infra-live serve --port 8123
.venv/bin/uvicorn infra_live.service:app --reload
```

| 接口 | 作用 |
|---|---|
| `GET /health` | 活着没 |
| `GET /targets` | 有哪些目标（从 `envs/` 目录树里扫出来） |
| `GET /targets/{p}/{r}/{n}?live=false` | 这个目标差多少 + 现在安不安全 |
| `POST /proposals` | 一句话 → 意图 → 新 YAML（可带 `open_pr`） |
| `POST /chat` | 多轮对话；模型可调 `describe_target` 和 `propose_change` |

**契约**：`/openapi.json` 有全部响应 schema（含 `changes` 的判别联合），可以直接 `npx openapi-typescript http://127.0.0.1:8000/openapi.json -o web/src/api-types.ts`。人读版在 [docs/api.md](docs/api.md)。

### 对话怎么工作

```bash
curl -s localhost:8000/chat -H 'content-type: application/json' -d '{
  "target": "aliyun/cn-hangzhou/web-sg",
  "messages": [{"role": "user", "content": "这个安全组现在有什么风险？"}]
}'
```

服务端只给模型两个工具：

| 工具 | 作用 |
|---|---|
| `describe_target` | 读期望、现状、diff、巡检结论（只读） |
| `propose_change` | 产出提案，走和 CLI 完全相同的 schema 校验和风险判定 |

模型可以先查再改，也可以反问。**没有 `apply` 工具**——它想改云，唯一出路是让人类 merge 一个 PR。

坏参数不会写进提案：错误会回给模型让它自己纠正，提案字段仍然是空。

**这个服务里没有 `apply`，而且不应该有。** 执行权在 CI：merge 之后才跑，且只有那条路径持有写凭证。如果服务也能执行，"审批"就从 merge 变成了点按钮，GitOps 就失效了。

服务现在没有认证、没有限流，只能跑在本机或内网。要对外，先补这两样。

## 巡检：现在安不安全

`plan` 判"这次改了什么"，`audit` 判"现在是什么样"。同一套风险规则，措辞不同。

```bash
.venv/bin/infra-live audit --current current.json
.venv/bin/infra-live audit --live envs/aliyun/cn-hangzhou/web-sg.yaml
```

真实安全组的一次巡检：

```
巡检：aliyun:cn-hangzhou/video2sop（实时）（6 条规则）

  ⛔ 严重  22/22 对全网（0.0.0.0/0）开放，且是管理端口
  ⛔ 严重  3389/3389 对全网（0.0.0.0/0）开放，且是管理端口
  🟠 高    443/443 对全网（0.0.0.0/0）开放
  🟠 高    50001/50001 对全网（0.0.0.0/0）开放
  🟠 高    80/80 对全网（0.0.0.0/0）开放
  🟡 中    icmp 对全网（0.0.0.0/0）开放

结论：2 条严重、3 条高、1 条中
退出码 2
```

它只读、只打印。发现的问题要走正常提案流程才能改——**巡检不给你快捷方式**，否则就绕过了 Git 审批。

## 执行：假云端先把"写"走顺

```bash
cp current.json demos/cloud.json       # 「云」现在是一个 JSON 文件
.venv/bin/infra-live apply --spec envs/aliyun/cn-hangzhou/web-sg.yaml --cloud demos/cloud.json
# ✓ 已执行 2 条变更，读回校验：无差异

.venv/bin/infra-live apply --spec envs/aliyun/cn-hangzhou/web-sg.yaml --cloud demos/cloud.json
# 已收敛：没有差异（幂等）

.venv/bin/infra-live apply ... --fail-after 1
# ✗ 第 2 条变更失败；已执行 1/2 条，状态已落盘；重跑会接着收敛
```

它要解决的五件事：**幂等**（收敛后再跑什么都不做）、**半失败**（改到一半失败，已改的落盘，重跑接着来）、**拒绝禁止项**（blocked 就算被 merge 进来也不执行）、**收敛校验**（执行完读回来，diff 必须为空）、**乐观并发**（动手前再读一次，发现别人改过就中止，不覆盖）。

乐观并发是有上限的：云端没有"比较并交换"这种原子接口，它只能把"读→写"的窗口缩到最小，**降低概率但不提供保证**。真正的互斥要靠串行（同一目标同时只跑一个 apply），那属于部署层。

审计写在 `.audit/apply.jsonl`（不进 Git），每条记录：时间、spec、cloud、改了几条、风险、结果。

接阿里云时换掉 `write_cloud()` 和 `read_aliyun()` 就行，前面的判断一行不用改。

## 读取：读不懂就停下

真实安全组里会有我们表达不了的东西——引用另一个安全组（只有 `source_group_id`，没有 CIDR）、前缀列表、其他厂商的特有字段。

这类规则如果被悄悄丢掉，diff 就会得出"云上没这条规则"的结论，然后提议把本来存在的东西再加一遍。

所以 `reader.py` 的约定是：

```
{"name": ..., "rules": [...], "unsupported": [{"raw": {...}, "reason": "..."}]}
```

plan 看到 `unsupported` 非空，**直接退出码 3，不给结论**：

```bash
.venv/bin/infra-live plan envs/aliyun/cn-hangzhou/web-sg.yaml demos/web-sg-unsupported.json
# ⛔ 读取不完整：有 1 条规则无法表达
#   · direction=ingress protocol=tcp ports=5432/5432 source_group_id=sg-bp1appservers
# 退出码 3
```

确实要跳过：`--ignore-unrepresentable`，结果里会一直带着警告。

接阿里云时只需要再写一个 `read_aliyun()`，返回同样的形状——这就是"只改实现层"的具体含义。

这件事已经做了：`reader.read_aliyun()` 用 ECS OpenAPI 读真实安全组，`plan.py ... --live` 直接对真实现状出结论。它踩过的坑（阿里云返回大写的 `TCP`/`Accept`、IPv6 走另一个字段、安全组引用没有 CIDR）现在都有离线测试钉着。

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 可合并（低 / 中） |
| 1 | 高风险，需人工逐条确认 |
| 2 | 禁止合并（如管理端口对全网开放） |
| 3 | 读取不完整，结论不可用 |
| 4 | apply 中途失败（状态已落盘，重跑可继续） |
| 5 | apply 执行完毕但未收敛（bug） |
| 6 | 云端在读取之后被改过，本次不写（重跑即可） |

## 现在**不**做的事

- 不连云、不写云（现状还是那份快照）
- 模型只填字段，不写 YAML、不判风险、不执行
- 不拆模块、不建目录树
- 没有"不同比对策略"这种东西，`diff` 只有一个参数 `order_matters`

## License

MIT © max
