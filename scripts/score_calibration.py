#!/usr/bin/env python3.9
"""校准回路的自动打分器 —— 给 calibration 表里积压的 stance 批量定对错，并出统计。

为什么需要它：`src/calibration.py` 建好了整条回路（快照 → 复盘 → 命中率），
但打分那一步是半人工的，于是 414 条 stance 一条都没评过，`--summary` 一直是空的。
这个脚本把「对照实际涨跌」那步做成确定性的，人只需复核。

与项目防幻觉纪律一致：
  · 价格来自 Nasdaq 公开历史接口，Python 抓取/解析，LLM 不参与、不产生数字。
  · 评分窗口起点 = 判断当天的**开盘价**（≈做判断那一刻的价位），不是前一日收盘，
    也不是当天收盘 —— 与 calibration.py 的防前视泄漏约定一致：只衡量「开口之后」的走势。
  · 终点 = 该 ticker 自己价格序列上的第 N 个交易日收盘（逐票索引，自动跳过停牌/缺失日）。

判定规则：
  · 「中性观望」没有方向性主张，一律记 平（不进命中率分母，即 calibration.py 的既定语义）。
  · 方向性判断：|收益| < --band 记 平；否则符号一致记 对，相反记 错。

统计口径（三段，对应 README 的结论）：
  ① 表态画像：多少次肯表态、表态时偏向哪边、有没有过高置信度的方向判断（不依赖价格）。
  ② 命中率 × 信心档，带 Wilson 95% 区间和样本量。
  ③ 基线对照：同样这些行上「一律偏多」能拿多少；以及模型选择表态的行 vs 保持中性的行，
     上涨率差多少（检验「挑时机」这件事本身有没有信息量）。

纯标准库（urllib / json / sqlite3 / argparse / math）。
自检（不写库）：python3.9 scripts/score_calibration.py --horizon 5
写库：           python3.9 scripts/score_calibration.py --horizon 5 --write
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import ssl
import sys
import urllib.error
import urllib.request
from collections import Counter
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
DB_PATH = DATA_DIR / "brief.db"
# 价格缓存含 ticker（=持仓，隐私），随 data/*.db 一同 gitignore
CACHE_PATH = DATA_DIR / "price_cache.json"

NEUTRAL = "中性观望"
LONG = "偏多"
SHORT = "偏空"

_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
_HIST = (
    "https://api.nasdaq.com/api/quote/{sym}/historical"
    "?assetclass={ac}&fromdate={d1}&todate={d2}&limit=9999"
)
SOURCE_LABEL = "Nasdaq 历史行情（日线，开盘/收盘）"


# ────────────────────────── 价格层（确定性，不经 LLM） ──────────────────────────

def _money(v: str) -> float | None:
    try:
        return float(str(v).replace("$", "").replace(",", "").strip())
    except (ValueError, AttributeError):
        return None


def _fetch_one(sym: str, d1: str, d2: str) -> dict[str, dict[str, float]]:
    """取单只票的日线。Nasdaq 按 assetclass 分路由，stocks 取不到就退 etf。"""
    for ac in ("stocks", "etf"):
        url = _HIST.format(sym=sym, ac=ac, d1=d1, d2=d2)
        req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30, context=ssl.create_default_context()) as r:
                payload = json.load(r)
        except (urllib.error.URLError, json.JSONDecodeError, OSError, TimeoutError):
            continue
        rows = ((payload.get("data") or {}).get("tradesTable") or {}).get("rows") or []
        series: dict[str, dict[str, float]] = {}
        for row in rows:
            try:
                mm, dd, yy = row["date"].split("/")
            except (KeyError, ValueError):
                continue
            o, c = _money(row.get("open")), _money(row.get("close"))
            if o is None or c is None:
                continue
            series[f"{yy}-{mm}-{dd}"] = {"open": o, "close": c}
        if series:
            return series
    return {}


def load_prices(tickers: list[str], d1: str, d2: str, refresh: bool = False) -> dict:
    cache = {}
    if CACHE_PATH.exists() and not refresh:
        try:
            cache = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            cache = {}
    missing = [t for t in tickers if t not in cache]
    for t in missing:
        series = _fetch_one(t, d1, d2)
        if not series:
            print(f"  ⚠ {t}: 取不到历史价格,该票的判断将跳过", file=sys.stderr)
        cache[t] = series
    if missing:
        CACHE_PATH.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    return cache


# ────────────────────────── 判定 ──────────────────────────

def forward_return(series: dict, report_date: str, horizon: int) -> tuple[float, str] | None:
    """判断当天开盘 → 第 horizon 个交易日收盘的收益。取不到返回 None。"""
    days = sorted(series)
    if report_date not in series:
        return None
    j = days.index(report_date) + horizon
    if j >= len(days):
        return None
    entry = series[report_date]["open"]
    exit_ = series[days[j]]["close"]
    if not entry:
        return None
    return exit_ / entry - 1, days[j]


def verdict(direction: str, ret: float, band: float) -> str:
    if direction == NEUTRAL:
        return "平"
    if abs(ret) < band:
        return "平"
    up = ret > 0
    return "对" if (up == (direction == LONG)) else "错"


# ────────────────────────── 统计 ──────────────────────────

def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    """Wilson 95% 区间 —— 小样本比正态近似诚实,低置信档只有二十几条时必须用。"""
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def fisher_exact_greater(a: int, b: int, c: int, d: int) -> float:
    """2×2 单侧 Fisher 精确检验 P(表格至少这么极端 | 边际固定)。
    表格 [[a, b], [c, d]] = [[中·对, 中·错], [低·对, 低·错]]。
    小样本（低置信档只有二十几条）下卡方不可靠，用精确检验。
    """
    n = a + b + c + d
    r1, c1 = a + b, a + c

    def _p(x: int) -> float:
        return (math.comb(r1, x) * math.comb(n - r1, c1 - x)) / math.comb(n, c1)

    lo, hi = max(0, c1 - (n - r1)), min(r1, c1)
    return sum(_p(x) for x in range(a, hi + 1)) if lo <= a <= hi else float("nan")


def _rate_line(label: str, k: int, n: int) -> str:
    if n == 0:
        return f"  {label:<14s} n=0    —"
    lo, hi = wilson(k, n)
    return f"  {label:<14s} n={n:<4d} {k}/{n} = {k/n:6.1%}   95% CI [{lo:.1%}, {hi:.1%}]"


# ────────────────────────── 主流程 ──────────────────────────

def main() -> None:
    p = argparse.ArgumentParser(description="批量给 calibration 表打分并出校准统计")
    p.add_argument("--horizon", type=int, default=5, help="持有期(交易日),默认 5")
    p.add_argument("--band", type=float, default=0.01,
                   help="平盘带,|收益| 小于它记『平』,默认 0.01 (±1%%)")
    p.add_argument("--write", action="store_true", help="把 outcome 写回数据库(默认只统计不写)")
    p.add_argument("--refresh", action="store_true", help="忽略价格缓存,重新抓取")
    args = p.parse_args()

    if not DB_PATH.exists():
        sys.exit(f"❌ 找不到 {DB_PATH}")
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT report_date, ticker, direction, confidence FROM calibration ORDER BY report_date, ticker"
    ).fetchall()
    if not rows:
        sys.exit("❌ calibration 表是空的")

    tickers = sorted({r["ticker"] for r in rows})
    dates = sorted({r["report_date"] for r in rows})
    d1, d2 = dates[0], date.today().isoformat()
    print(f"读到 {len(rows)} 条 stance｜{len(tickers)} 只票｜{dates[0]} → {dates[-1]}")
    print(f"取价：{SOURCE_LABEL}\n")
    prices = load_prices(tickers, d1, d2, refresh=args.refresh)

    # ① 表态画像（不依赖价格）
    n_all = len(rows)
    dirn = [r for r in rows if r["direction"] != NEUTRAL]
    conf_dir = Counter(r["confidence"] for r in dirn)
    high_dir = sum(1 for r in dirn if r["confidence"] == "高")
    print("── ① 表态画像（全样本，不依赖价格） ──")
    print(f"  总 stance          {n_all}")
    print(f"  方向性表态         {len(dirn)}  ({len(dirn)/n_all:.1%})")
    print(f"  其中偏多 / 偏空    {sum(1 for r in dirn if r['direction']==LONG)} / "
          f"{sum(1 for r in dirn if r['direction']==SHORT)}"
          f"  (偏多占 {sum(1 for r in dirn if r['direction']==LONG)/len(dirn):.1%})")
    print(f"  高置信度的方向判断 {high_dir}")
    print(f"  方向性表态的信心分布 中 {conf_dir.get('中',0)} / 低 {conf_dir.get('低',0)} / 高 {conf_dir.get('高',0)}\n")

    # 逐条判定
    scored, skipped = [], 0
    for r in rows:
        fr = forward_return(prices.get(r["ticker"]) or {}, r["report_date"], args.horizon)
        if fr is None:
            skipped += 1
            continue
        ret, exit_date = fr
        scored.append({
            "report_date": r["report_date"], "ticker": r["ticker"],
            "direction": r["direction"], "confidence": r["confidence"],
            "ret": ret, "exit_date": exit_date,
            "outcome": verdict(r["direction"], ret, args.band),
        })
    print(f"── ② 命中率 × 信心档（T+{args.horizon}，平盘带 ±{args.band:.0%}） ──")
    print(f"  可评 {len(scored)} 条，跳过 {skipped} 条（价格窗口不足：判断太新或缺数据）")
    d_scored = [s for s in scored if s["direction"] != NEUTRAL]
    hit = [s for s in d_scored if s["outcome"] in ("对", "错")]
    print(f"  其中方向性 {len(d_scored)} 条，落在平盘带外、真正计入命中率的 {len(hit)} 条\n")
    for conf in ("高", "中", "低"):
        sub = [s for s in hit if s["confidence"] == conf]
        print(_rate_line(f"信心「{conf}」", sum(1 for s in sub if s["outcome"] == "对"), len(sub)))
    print(_rate_line("合计", sum(1 for s in hit if s["outcome"] == "对"), len(hit)))

    mid = [s for s in hit if s["confidence"] == "中"]
    low = [s for s in hit if s["confidence"] == "低"]
    if mid and low:
        a = sum(1 for s in mid if s["outcome"] == "对")
        c = sum(1 for s in low if s["outcome"] == "对")
        gap = (a / len(mid) - c / len(low)) * 100
        pv = fisher_exact_greater(a, len(mid) - a, c, len(low) - c)
        print(f"\n  中 − 低 = {gap:+.1f}pp   Fisher 单侧 p = {pv:.4f}"
              f"   （信心档是否有区分度；高置信档不存在，故只能两档对比）")

    # ③ 基线对照
    print(f"\n── ③ 基线对照 ──")
    base_up = sum(1 for s in hit if s["ret"] > 0)
    print(_rate_line("模型的方向判断", sum(1 for s in hit if s["outcome"] == "对"), len(hit)))
    print(_rate_line("一律偏多(同样本)", base_up, len(hit)))
    committed = [s for s in scored if s["direction"] == LONG]
    neutral = [s for s in scored if s["direction"] == NEUTRAL]
    print("\n  「挑时机」有没有信息量 —— 模型说涨的行 vs 它保持中性的行，实际上涨率：")
    print(_rate_line("判偏多的行", sum(1 for s in committed if s["ret"] > 0), len(committed)))
    print(_rate_line("判中性的行", sum(1 for s in neutral if s["ret"] > 0), len(neutral)))

    # 写库
    if args.write:
        n = 0
        for s in scored:
            move = f"{s['report_date']} 开盘 → {s['exit_date']} 收盘 {s['ret']:+.2%}（{SOURCE_LABEL}）"
            note = f"自动打分 T+{args.horizon}，平盘带 ±{args.band:.0%}（scripts/score_calibration.py）"
            cur = conn.execute(
                "UPDATE calibration SET outcome=?, move=?, note=?, scored_date=? "
                "WHERE report_date=? AND ticker=? AND outcome IS NULL",
                (s["outcome"], move, note, date.today().isoformat(), s["report_date"], s["ticker"]),
            )
            n += cur.rowcount
        conn.commit()
        print(f"\n✅ 已写回 {n} 条 outcome（原本就已打分的不动）。"
              f"\n   复核：python3.9 src/calibration.py --summary")
    else:
        print("\n（未写库。加 --write 把 outcome 写回 calibration 表。）")
    conn.close()


if __name__ == "__main__":
    main()
