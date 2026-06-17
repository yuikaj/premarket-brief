#!/bin/bash
# premarket-brief 清晨备料脚本（由 launchd 调用）。
# 只跑 --plan：拉 EDGAR 财报、建当天草稿骨架、刷新去重缓存——无 LLM、零权限风险。
# 交易日成功则弹 macOS 通知提醒你打开 Claude Code 说一句话。
# 非交易日 --plan 会自己打印 🛌 跳过，本脚本不发通知。

set -uo pipefail

PROJECT="/Users/jian227/premarket-brief"
PY="/usr/local/bin/python3.9"
LOG_DIR="$PROJECT/logs"
mkdir -p "$LOG_DIR"

DATE="$(date +%Y-%m-%d)"
LOG="$LOG_DIR/plan_${DATE}.log"

cd "$PROJECT" || exit 1

{
  echo "===== $(date '+%Y-%m-%d %H:%M:%S') 启动 --plan ====="
  OUTPUT="$("$PY" daily_brief.py --plan --date "$DATE" 2>&1)"
  echo "$OUTPUT"
} >>"$LOG" 2>&1

# 仅当草稿真的生成（=交易日且成功）才提醒
if echo "${OUTPUT:-}" | grep -q "空草稿已生成"; then
  /usr/bin/osascript -e "display notification \"数据已就绪，打开 Claude Code 说一句『跑今天的早报』\" with title \"📋 美股早报 ${DATE}\" sound name \"Glass\"" || true
fi
