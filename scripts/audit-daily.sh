#!/usr/bin/env bash
# 每天的只读巡检：不写任何云资源，只生成报告；有风险就弹一条通知。
#
#   bash scripts/audit-daily.sh        # 手动跑一次
#   定时：见 deploy/com.infra-live.audit.plist
#
# 退出码沿用 audit：0 无严重项 / 1 有高风险 / 2 有严重项 / 3 读不全。

set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [ ! -x .venv/bin/infra-live ]; then
  echo "先装环境：python3 -m venv .venv && .venv/bin/pip install -e \".[aliyun]\"" >&2
  exit 3
fi

# 凭证只从本机这个文件读，永远不进 Git
if [ -f "$HOME/.infra-live/aliyun.env" ]; then
  set -a
  # shellcheck disable=SC1090
  . "$HOME/.infra-live/aliyun.env"
  set +a
fi

mkdir -p .audit
REPORT=".audit/audit-$(date +%Y-%m-%d).md"
worst=0

{
  echo "# 巡检 $(date '+%Y-%m-%d %H:%M:%S')"
  echo
} > "$REPORT"

while IFS= read -r target; do
  case "$target" in ''|'#'*) continue ;; esac
  .venv/bin/infra-live audit --live "$target" >> "$REPORT" 2>&1
  code=$?
  [ "$code" -gt "$worst" ] && worst=$code
done < audit-targets.txt

if [ "$worst" -ge 1 ]; then
  osascript -e "display notification \"巡检发现问题，见 ${REPORT}\" with title \"infra-live\"" 2>/dev/null || true
fi

echo "报告：${REPORT}（退出码 ${worst}）"
exit "$worst"
