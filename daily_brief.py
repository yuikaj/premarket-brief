#!/usr/bin/env python3.9
"""premarket-brief 入口（Phase 2 / M0）。

半自动流程（额度走 Claude 订阅，不碰 API key）：

  1) python3.9 daily_brief.py --plan
        读 watchlist → 列出今天要研究的持仓 + 各 ticker 已缓存的旧闻
        → 生成空草稿 data/brief_draft_YYYYMMDD.json
     ↓
  2) Claude（我）联网搜每只持仓的隔夜新闻、写通俗梳理，填进上面的草稿
     ↓
  3) python3.9 daily_brief.py --render
        读草稿 → 去重 → 渲染 MD+HTML → 落盘 reports/ + 写 DB

M0 范围：1-2 只持仓的隔夜要点 + 持仓动态 + 免责。板块/术语/财报/信心度见后续 Phase。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from calibration import pending_count  # noqa: E402
from config_loader import load_watchlist  # noqa: E402
from db import get_connection, init_db  # noqa: E402
from edgar import earnings_for_ticker  # noqa: E402
from news_cache import recent_for_subject  # noqa: E402
from quotes import SOURCE_LABEL, SOURCE_URL, fetch_quotes  # noqa: E402
from report import save_report  # noqa: E402
from trading_calendar import next_trading_day, reason_not_trading  # noqa: E402

EARNINGS_WINDOW_DAYS = 60

DATA_DIR = ROOT / "data"


def _draft_path(d: str) -> Path:
    return DATA_DIR / f"brief_draft_{d.replace('-', '')}.json"


def _check_trading_day(report_date: str, force: bool) -> bool:
    """非交易日返回 False（除非 --force）。供 launchd 每天跑时自动跳过周末/假日。"""
    from datetime import date as _date

    d = _date.fromisoformat(report_date)
    reason = reason_not_trading(d)
    if reason and not force:
        nxt = next_trading_day(d)
        print(f"🛌 {report_date} 非交易日（{reason}），跳过。下一个交易日：{nxt}")
        print("   如需强制生成，加 --force")
        return False
    if reason and force:
        print(f"⚠ {report_date} 本是非交易日（{reason}），但 --force 强制继续。\n")
    return True


def cmd_plan(report_date: str, force: bool = False) -> None:
    """列出研究清单 + 已缓存旧闻，生成空草稿骨架。"""
    if not _check_trading_day(report_date, force):
        return
    init_db()  # 确保表存在
    wl = load_watchlist()

    print(f"📋 早报研究清单 · {report_date}")
    print(f"   交付：HTML+MD | 详略：{wl.settings.verbosity} | 术语解释：{wl.settings.explain_terms}\n")

    # 盘中行情（开盘以来涨跌）——真数字来自 CNBC，注入草稿供渲染；Claude 不改这块。
    # 在 8:50 跑时已开盘 2h20m，open 为真实今开；盘前/未开盘则 open=0、视为暂缺。
    _all_tickers = [h.ticker for h in wl.holdings] + [w.ticker for w in wl.watchlist]
    quote_map = fetch_quotes(_all_tickers)

    def _intraday(ticker: str) -> dict | None:
        q = quote_map.get(ticker.upper())
        if not q:
            return None
        return {
            "open": q["open"], "last": q["last"], "pct": q["pct"],
            "high": q.get("high"), "low": q.get("low"), "asof": q["asof"],
            "source": SOURCE_LABEL, "source_url": SOURCE_URL,
        }

    def _intraday_line(ticker: str) -> str:
        q = quote_map.get(ticker.upper())
        if q and q.get("pct") is not None:
            return f"   📈 开盘以来 {q['pct']:+.2f}%（开 {q['open']:.2f} → 现 {q['last']:.2f}，截至 {q['asof']}）"
        return "   📈 盘中数据暂缺（盘前/未开盘或源不可用）"

    def _show_cache(conn, subject: str) -> None:
        cached = recent_for_subject(conn, subject, limit=10)
        if cached:
            print(f"   已缓存 {len(cached)} 条旧闻（搜索时请跳过重复）：")
            for c in cached[:5]:
                print(f"     · {c['title']}  {c['url']}")
        else:
            print("   暂无缓存（首次覆盖）")

    skeleton_holdings, skeleton_themes = [], []
    with get_connection() as conn:
        print("── 持仓 ──")
        for h in wl.holdings:
            print(f"▸ {h.ticker}" + (f"  ｜备注：{h.notes}" if h.notes else ""))
            print(_intraday_line(h.ticker))
            _show_cache(conn, h.ticker)
            print()
            skeleton_holdings.append(
                {
                    "ticker": h.ticker,
                    "price_change": "",
                    "intraday": _intraday(h.ticker),
                    "overnight": "",
                    "watch": "",
                    "stance": {"direction": "", "confidence": "", "basis": "", "counter": ""},
                    "sources": [],
                }
            )

        print("── 关注列表（只盯不持有，轻量隔夜扫描，不给倾向/信心）──")
        skeleton_watchlist = []
        for w in wl.watchlist:
            print(f"▸ {w.ticker}" + (f"  ｜备注：{w.notes}" if w.notes else ""))
            print(_intraday_line(w.ticker))
            _show_cache(conn, w.ticker)
            print()
            skeleton_watchlist.append(
                {"ticker": w.ticker, "intraday": _intraday(w.ticker), "overnight": "", "sources": []}
            )

        print("── 关注板块 ──")
        for t in wl.themes:
            kw = "、".join(t.keywords) if t.keywords else ""
            wt = "、".join(t.watch_tickers) if t.watch_tickers else ""
            print(f"▸ {t.name}" + (f"  ｜关键词：{kw}" if kw else "") + (f"  ｜标的：{wt}" if wt else ""))
            _show_cache(conn, t.name)
            print()
            skeleton_themes.append(
                {"name": t.name, "logic": "", "catalysts_risks": "", "movers": "", "sources": []}
            )

    # 财报探测（SEC EDGAR）
    print("── 财报日历（SEC EDGAR，近 60 天 10-Q/10-K）──")
    skeleton_earnings = []
    for h in wl.holdings:
        res = earnings_for_ticker(h.ticker, within_days=EARNINGS_WINDOW_DAYS)
        if res.get("error"):
            print(f"▸ {h.ticker}：⚠ {res['error']}")
            continue
        recent = res.get("recent_earnings", [])
        n8k = len(res.get("recent_8k", []))
        if recent:
            for f in recent:
                print(f"▸ {h.ticker}：{f['form']} 备案 {f['filed']} · 报告期 {f['period']}（{f['age_days']}天前）")
                print(f"     原文：{f['url']}")
                skeleton_earnings.append(
                    {
                        "ticker": h.ticker,
                        "form": f["form"],
                        "filed": f["filed"],
                        "period": f["period"],
                        "url": f["url"],
                        "summary": "",
                        "vs_expectations": "",
                    }
                )
        else:
            lq = res.get("latest_quarterly")
            bg = f"（最近一份 {lq['form']} 在 {lq['filed']}）" if lq else ""
            print(f"▸ {h.ticker}：近 60 天无新 10-Q/10-K{bg}")
        if n8k:
            print(f"     另有 {n8k} 份 8-K（重大事件，相关才进报告）")
    print()

    draft = {
        "report_date": report_date,
        "highlights": [{"text": "", "kind": "fact"}],
        "holdings": skeleton_holdings,
        "watchlist": skeleton_watchlist,
        "themes": skeleton_themes,
        "earnings": skeleton_earnings,
        "glossary": [{"term": "", "plain": ""}],
    }
    path = _draft_path(report_date)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"📝 空草稿已生成：{path}")
    print("   下一步：Claude 联网搜新闻、填好草稿后，运行 --render")

    # 校准回路：提醒有多少条历史判断到期可回头打分（攒命中率）
    with get_connection() as conn:
        n = pending_count(conn, report_date)
    if n:
        print(f"\n🔎 校准：有 {n} 条历史判断已到期可评。复盘打分：/calibrate（或 python3.9 src/calibration.py --review）")


def cmd_render(report_date: str, draft_file: str | None) -> None:
    """读草稿 → 渲染落盘。"""
    path = Path(draft_file) if draft_file else _draft_path(report_date)
    if not path.exists():
        sys.exit(f"❌ 未找到草稿：{path}\n   请先运行 --plan 并填好草稿。")

    draft = json.loads(path.read_text(encoding="utf-8"))
    if not draft.get("holdings"):
        sys.exit("❌ 草稿里没有 holdings，无法生成报告。")

    wl = load_watchlist()
    result = save_report(
        draft,
        verbosity=wl.settings.verbosity,
        explain_terms=wl.settings.explain_terms,
        confidence_mode=wl.settings.confidence_mode,
    )

    print("✅ 报告已生成：")
    print(f"   HTML：{result['html_path']}  ← 双击用浏览器打开")
    print(f"   MD  ：{result['md_path']}")
    print(
        f"   覆盖持仓 {result['holdings']} 只 / 关注 {result['watchlist']} 只 / 板块 {result['themes']} 个，"
        f"新增缓存新闻 {result['new_sources']} 条"
    )

    # 可选：邮件投递（仅当 settings.delivery=email；失败只告警、不阻断——文件已落盘）
    if wl.settings.delivery == "email":
        from mailer import MailError, send_html_report  # 延迟导入，file 模式下零开销

        try:
            html = Path(result["html_path"]).read_text(encoding="utf-8")
            send_html_report(
                html,
                wl.settings.email,
                subject=f"美股早报 · {report_date}",
                text_alt=f"美股早报 {report_date}（HTML 邮件，请用支持 HTML 的客户端查看）",
            )
            print(f"   📧 已投递至 {wl.settings.email}")
        except MailError as e:
            print(f"   ⚠ 邮件投递失败（报告已存盘，不影响）：{e}")


def main() -> None:
    p = argparse.ArgumentParser(description="美股每日盘前简报")
    p.add_argument("--date", default=date.today().isoformat(), help="报告日期 YYYY-MM-DD")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--plan", action="store_true", help="生成研究清单与空草稿")
    g.add_argument("--render", action="store_true", help="读草稿渲染落盘")
    p.add_argument("--draft", help="指定草稿文件路径（默认当日草稿）")
    p.add_argument("--force", action="store_true", help="非交易日也强制生成")
    args = p.parse_args()

    if args.plan:
        cmd_plan(args.date, force=args.force)
    elif args.render:
        cmd_render(args.date, args.draft)


if __name__ == "__main__":
    main()
