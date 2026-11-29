"""命令行入口：`infra-live <命令> [参数]`。

五个命令各管一段，但共用同一套模型和比对逻辑：

    plan     这次改了什么、危不危险      （只读）
    audit    现在安不安全                （只读）
    propose  一句话 → 意图 → 规则变更    （写 Git，不碰云）
    apply    把差异落到云上              （需要写权限）
    fmt      把 YAML 写成规范形          （只改文件）
"""

from __future__ import annotations

import sys

from . import apply, audit, fmt, plan, propose

COMMANDS = {
    "plan": plan.main,
    "audit": audit.main,
    "apply": apply.main,
    "propose": propose.main,
    "fmt": fmt.main,
}

USAGE = """用法：infra-live <命令> [参数]

  plan      对期望状态和云端现状做 diff，并判风险（默认只读）
  audit     巡检现状，只出结论
  propose   一句话生成规则变更，可 --pr 直接开 PR
  apply     把差异落到云上（现在只支持假云端）
  fmt       把 envs/ 下的 YAML 写成规范形，--check 只检查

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
