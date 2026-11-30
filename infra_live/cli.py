"""命令行入口：`infra-live <命令> [参数]`。

五个命令各管一段，但共用同一套模型和比对逻辑：

    plan     这次改了什么、危不危险      （只读）
    audit    现在安不安全                （只读）
    propose  一句话 → 意图 → 规则变更    （写 Git，不碰云）
    apply    把差异落到云上              （需要写权限）
    reconcile 对账一次：读、比、决定、记账（默认只报告）
    fmt      把 YAML 写成规范形          （只改文件）
    serve    起 HTTP 服务（只查询和提案，不执行）
    openapi  导出 OpenAPI JSON（给前端生成类型用）
"""

from __future__ import annotations

import os
import sys

from . import apply, audit, fmt, plan, propose, reconcile

def openapi(argv: list[str]) -> int:
    """导出 OpenAPI JSON。前端类型从这份文件生成，不要手写。"""
    import json

    try:
        from .service import app
    except ImportError:
        print("未安装 service 依赖：pip install -e '.[service]'")
        return 2

    json.dump(app.openapi(), sys.stdout, ensure_ascii=False, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    return 0


def serve(argv: list[str]) -> int:
    """起 HTTP 服务。uvicorn 是可选依赖，没装就给一句人话。"""
    try:
        import uvicorn
    except ImportError:
        print("未安装 service 依赖：pip install -e '.[service]'")
        return 2

    port = 8000
    if "--port" in argv:
        port = int(argv[argv.index("--port") + 1])
    host = "127.0.0.1"
    if "--host" in argv:
        host = argv[argv.index("--host") + 1]

    # 后台收信：把 PR 状态和部署回执拉回来。设 0 可以关掉。
    interval = float(os.environ.get("INFRA_LIVE_POLL_SECONDS", "30") or 0)
    if interval > 0:
        from . import service

        service.start_poller(interval)
        print(f"回执轮询：每 {interval:g} 秒")

    print(f"infra-live 服务：http://{host}:{port}（只查询和提案，不执行）")
    uvicorn.run("infra_live.service:app", host=host, port=port)
    return 0


COMMANDS = {
    "plan": plan.main,
    "audit": audit.main,
    "apply": apply.main,
    "reconcile": reconcile.main,
    "propose": propose.main,
    "fmt": fmt.main,
    "serve": serve,
    "openapi": openapi,
}

USAGE = """用法：infra-live <命令> [参数]

  plan      对期望状态和云端现状做 diff，并判风险（默认只读）
  audit     巡检现状，只出结论
  propose   一句话生成规则变更，可 --pr 直接开 PR
  apply     把差异落到云上（--live 写真实安全组）
  reconcile 对账一次：发现漂移，按策略报告或自愈（默认通知）
  fmt       把 envs/ 下的 YAML 写成规范形，--check 只检查
  serve     起 HTTP 服务，默认 127.0.0.1:8000（只查询和提案，不执行）

例：
  infra-live plan --help
  infra-live audit --live envs/aliyun/cn-hangzhou/web-sg.yaml
  infra-live propose "把 443 只允许公司网段访问" --pr
"""


def main() -> int:
    argv = sys.argv[1:]

    if not argv or argv[0] in ("-h", "--help", "help"):
        print(USAGE, end="")
        return 0 if argv else 2

    command = COMMANDS.get(argv[0])
    if command is None:
        print(f"未知命令：{argv[0]}\n")
        print(USAGE, end="")
        return 2

    # 各命令的 main 都按 "argv[0] 是程序名" 的约定写，所以把命令名垫回去
    return command([argv[0]] + argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
