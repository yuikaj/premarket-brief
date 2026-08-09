#!/bin/bash
# ─────────────────────────────────────────────────────────────────────────────
# 每天定时跑完整早报（由 launchd 调用，也可手动跑）。
#
# 原理：用 claude 的非交互模式（-p / --print）展开本项目的 /brief slash 命令，
#       一口气跑完：--plan → 联网搜每只持仓/板块的隔夜新闻 → 过四道镜头写
#       stance → --render 渲染落盘（HTML+MD）。
#
# 路径（重要）：项目本体在【非保护目录】 ~/premarket-brief，不在 ~/Documents。
#       因为 macOS TCC 会拦"后台进程访问 Documents"（实测 launchd 在 Documents 下
#       退出码 78、连日志都写不进）。搬出 Documents 后 launchd 无需任何授权即可自动跑。
#       ~/Documents/Projects/premarket-brief 只是个给 Finder 看的 symlink 入口——
#       本脚本与 plist 一律用真实路径，绝不走那个 symlink（否则解析时仍遍历 Documents）。
#
# 用法：
#   bash scripts/run_brief.sh                # 跑今天
#   bash scripts/run_brief.sh 2026-06-24     # 补跑某天（透传给 /brief）
#   bash scripts/run_brief.sh --force        # 非交易日强制
#
# 走订阅、持仓不出本机（注意：若 settings.delivery=email，渲染时报告会发邮件）。
# ─────────────────────────────────────────────────────────────────────────────
set -uo pipefail

PROJECT="/Users/jian227/premarket-brief"
CLAUDE="/Users/jian227/.local/bin/claude"     # launchd 的 PATH 不含 ~/.local/bin，故写绝对路径
LOG_DIR="$PROJECT/logs"
mkdir -p "$LOG_DIR"

DATE="$(date +%Y-%m-%d)"
LOG="$LOG_DIR/brief_run_${DATE}.log"

# 把脚本参数（如日期 / --force）透传进 /brief 的 prompt
ARGS="$*"
PROMPT="/brief ${ARGS}"

cd "$PROJECT" || { echo "❌ 进不去项目目录 $PROJECT"; exit 1; }

echo "===== $(date '+%Y-%m-%d %H:%M:%S') 启动 headless 早报：「${PROMPT}」 =====" | tee -a "$LOG"

# 为什么用 --dangerously-skip-permissions（而非 --allowedTools 精确放行）：
#   无人值守必须保证【绝不弹权限框】。实测 2026-06-26：用 allowlist 时，那天 /brief
#   临时用了清单外的工具，headless 下弹确认框、卡死 4 小时（06:00 启动→10:01 用户点掉才完成）。
#   allowlist 永远可能漏，漏一次就冻一次 → 对定时任务是致命伤。
# 隐私：这不破坏「持仓不出本机」——shares/cost_basis 从不外发；/brief 本就靠 WebSearch
#   (查询含 ticker) + 邮件投递把信息送出，本 flag 只是让本机的 claude 跑我们自有的
#   /brief 时不再逐个弹框，不新增对外暴露面。
"$CLAUDE" -p "${PROMPT}" \
  --dangerously-skip-permissions \
  --max-turns 80 \
  2>&1 | tee -a "$LOG"
CODE="${PIPESTATUS[0]}"

echo "===== 退出码 ${CODE} @ $(date '+%H:%M:%S') =====" | tee -a "$LOG"

# 跑完若报告已落盘，弹通知 + 自动用浏览器打开。
# ★ daily_brief.py 的文件名是紧凑日期 brief_YYYYMMDD.html（无横杠），
#   这里必须用同样格式，否则永远"找不到"报告（历史 bug）。
#   若传了日期参数（如 2026-06-24）则用那个日期，跟 /brief 实际产出对齐。
REPORT_DATE="$(date +%Y%m%d)"
for a in $ARGS; do
  if [[ "$a" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]]; then REPORT_DATE="${a//-/}"; fi
done
HTML="$PROJECT/reports/brief_${REPORT_DATE}.html"
if [ -f "$HTML" ]; then
  /usr/bin/osascript -e "display notification \"早报已生成，点开看\" with title \"📋 美股早报 ${DATE}\" sound name \"Glass\"" 2>/dev/null || true
  open "$HTML" 2>/dev/null || true
  echo "✅ 报告：$HTML"
else
  echo "⚠️ 没找到今天的报告（可能非交易日跳过、或中途失败）。看日志：$LOG"
fi

exit "$CODE"
