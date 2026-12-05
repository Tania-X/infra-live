# AGENTS.md

## Project

Python 3.11+ 包 `infra_live/`：用 Git 管理云防火墙。只依赖 `pyyaml` + `pydantic`；HTTP 服务额外需要 `fastapi` / `uvicorn`（可选依赖组 `service`）。

前端在 `web/`（Vite + React + TypeScript），构建产物 `web/dist` 由 FastAPI 托管，所以 `infra-live serve` 一条命令就是完整应用。

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[aliyun,service,test]"
.venv/bin/infra-live plan          # 期望 vs 现状
.venv/bin/python tests.py          # 65 个测试函数，不用 pytest
cd web && npm install && npm run build
```

没有 pytest、没有 lint 配置。测试是一个普通脚本，缺 service 依赖时**显式跳过**并打印原因，不假装通过。

## Business

把"一句话变更"编译成"可 review、可回滚的云资源变更"：

- 意图在 Git（`envs/<provider>/<region>/<name>.yaml`）
- 执行在 CI，只在 merge 之后
- 模型只提议，**永远不执行**

`plan` 判"这次改得对不对"，`audit` 判"现在安不安全"——两个问题，两套输出，共用一套风险规则（`plan.judge_rule`）。

**状态**：v0.6.0。阿里云读写都已联调：写路径在私有部署仓，由 merge 后的 CI 执行；公开仓仍然不持有任何云凭证。

## Hard constraints（不要重新引入）

- **服务里没有 `apply`，永远不要加。** 执行权在 CI 的 merge 后路径。服务一旦能执行，"审批"就从 merge 变成了点按钮。
- **PR 阶段的 workflow 不得持有云凭证。** 公开仓库的 Actions 日志也是公开的，第三方安全组数据不能出现在 issue、日志或提交里。
- **模型只能产出受 schema 约束的 JSON**（`intent.py`）。它不得写 YAML、不得给风险等级、不得有执行工具。
- **读不懂的规则必须进 `unsupported`**，`plan` 随即退出码 3。禁止把未知形态兜底成 `0.0.0.0/0`——旧实现栽在这里。
- **Git 是意图的唯一事实。** 服务只能产提案 / 开 PR，不得直接改 `envs/`。
- **自愈只重放 Git 的状态**（`reconcile --policy heal`），不得让模型参与；blocked、读不全、超频一律降级为只报告。
- **规范形只有一个定义**：`model.dump`。不要手写第二套归一化逻辑。
- **凭证只在 `~/.infra-live/`**（600，不在仓库里）。任何情况下不提交。
- **`apply --live` 只能在私有部署仓库跑**，公开仓库（本仓库）不持有任何云写凭证。
- **回执只认机器人评论**（`github-actions[bot]`）且必须带隐藏标记；人写的标记一律忽略。

## Git

- **main 受保护：任何改动都走 PR，不直接 push main。** 保护规则是 PR 必走、
  `plan` / `web` 两个检查必过、管理员也不例外。
- 流程：`git switch -c feat/xxx` → commit → push 分支 → 开 PR → 检查绿 → merge。
- 短命分支 `feat/*`、`fix/*`、`chore/*`；版本用 tag（`v0.6.0`）。
- Conventional Commits，正文中文：`feat(scope): 一句话`。
- 检查挂了就修分支，不要试图绕（main 也 force push 不上去）。

## PR checklist

- `infra-live fmt --check` 和 `python tests.py` 必须绿。
- 改风险规则 → `plan` 和 `audit` 同时生效（共用 `judge_rule`），并补测试。
- 改 API → 跑 `infra-live openapi > openapi.json`，再 `cd web && npm run gen:api`；CI 会检查这两份生成物有没有漂移。
- 改 reader / aliyun 映射 → 用真实响应验证，不要对着文档猜字段名（大写 `TCP`/`Accept`、IPv6 独立字段都是踩出来的）。
- 改 UI → 重新生成 `docs/screenshot-*.png`。
- 新增状态码 → 同步 README 的退出码表和 `docs/api.md`。

## Docs

- README 中文，只讲"是什么、怎么跑"；设计理由放 `docs/`。
- 注释解释 *为什么*，不解释 *是什么*，一到两行。
- 示例用占位符，不放真实路径、真实安全组名或个人信息。
