"""校准回路（Phase 7）——让早报回头给自己的判断打分，越用越准。

核心循环：
  ① 每份早报 --render 时，自动把每只持仓的 stance（倾向/信心/依据/反方）
     快照进 calibration 表（outcome 留空）。—— 见 report.save_report 调 snapshot_stances。
  ② 过约一周后，这条判断"到期可评"。--review 列出到期未评的判断；
     人/Claude 对照实际价格走势，--score 标 对/错/平（带观察到的 move + 来源）。
  ③ --summary 统计各信心档（高/中/低）的命中率，看校准好不好——
     理想状态：信心"高"的命中率应显著高于"低"。

设计取舍（贴合项目防幻觉纪律）：
  · 打分是半人工：不接付费行情源，评估时由 Claude 联网查实际涨跌、给出建议，人确认。
    move 字段留底观察到的变动（鼓励带来源），不让模型凭空判对错。
  · 防前视泄漏：评分窗口起点 = 做判断那一刻的价位（≈早报当天开盘/早报引用价），
    不是前一日收盘。若早报是开盘后才跑的，做判断前已发生、被看到的那段涨跌不算战绩，
    只衡量"开口之后"的走势。这样无论哪天/多晚跑，校准都不掺水。created_at 已留快照时刻。
  · 命中率只在"对/错"间算（对 / (对+错)）；"平"（中性兑现/无显著变化）与"未定"不计入分母，
    避免把"没看错也没看对"算成胜负。

纯标准库（sqlite3 / json / argparse）。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

from db import get_connection, init_db
from verify import stance_present

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"

VALID_OUTCOMES = {"对", "错", "平"}
# 一条判断做出后，约一周（5 个自然日，粗略覆盖一个交易周）后才"到期可评"
DEFAULT_AGE_DAYS = 5


# ────────────────────────── ① 快照（render 时自动调） ──────────────────────────

def snapshot_stances(draft: dict, conn: sqlite3.Connection | None = None) -> int:
    """把草稿里每只有实质 stance 的持仓快照进 calibration 表。返回新增/更新条数。

    幂等：同一 (report_date, ticker) 重复 render 不重复插入；
    若该判断尚未打分（outcome 为空），则用最新 stance 覆盖（render 前改了草稿的情形）；
    已打分的不动（保护历史评分）。
    """
    rd = draft.get("report_date")
    if not rd:
        return 0
    own_conn = conn is None
    conn = conn or get_connection()
    n = 0
    try:
        for h in draft.get("holdings", []):
            st = h.get("stance")
            if not stance_present(st):
                continue
            ticker = h.get("ticker", "")
            if not ticker:
                continue
            row = conn.execute(
                "SELECT id, outcome FROM calibration WHERE report_date=? AND ticker=?",
                (rd, ticker),
            ).fetchone()
            fields = (
                (st.get("direction") or "").strip(),
                (st.get("confidence") or "").strip(),
                (st.get("basis") or "").strip(),
                (st.get("counter") or "").strip(),
            )
            if row is None:
                conn.execute(
                    "INSERT INTO calibration "
                    "(report_date, ticker, direction, confidence, basis, counter) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (rd, ticker, *fields),
                )
                n += 1
            elif row["outcome"] is None:
                conn.execute(
                    "UPDATE calibration SET direction=?, confidence=?, basis=?, counter=? "
                    "WHERE id=?",
                    (*fields, row["id"]),
                )
                n += 1
        if own_conn:
            conn.commit()
    finally:
        if own_conn:
            conn.close()
    return n


# ────────────────────────── ② 复盘 / 打分 ──────────────────────────

def pending(conn: sqlite3.Connection, as_of: str, age_days: int = DEFAULT_AGE_DAYS) -> list[sqlite3.Row]:
    """返回"到期可评"（outcome 为空、且做出已满 age_days 天）的判断，按日期升序。"""
    cutoff = (date.fromisoformat(as_of) - timedelta(days=age_days)).isoformat()
    return conn.execute(
        "SELECT * FROM calibration WHERE outcome IS NULL AND report_date <= ? "
        "ORDER BY report_date, ticker",
        (cutoff,),
    ).fetchall()


def pending_count(conn: sqlite3.Connection, as_of: str, age_days: int = DEFAULT_AGE_DAYS) -> int:
    return len(pending(conn, as_of, age_days))


def score(
    conn: sqlite3.Connection,
    report_date: str,
    ticker: str,
    outcome: str,
    move: str | None = None,
    note: str | None = None,
) -> bool:
    """给一条判断打分。outcome ∈ 对/错/平。返回是否命中一行。"""
    if outcome not in VALID_OUTCOMES:
        raise ValueError(f"outcome 非法：{outcome!r}（须 {sorted(VALID_OUTCOMES)}）")
    cur = conn.execute(
        "UPDATE calibration SET outcome=?, move=?, note=?, scored_date=? "
        "WHERE report_date=? AND ticker=? AND outcome IS NULL",
        (outcome, move, note, date.today().isoformat(), report_date, ticker),
    )
    conn.commit()
    return cur.rowcount > 0


# ────────────────────────── ③ 命中率统计 ──────────────────────────

def summary(conn: sqlite3.Connection) -> dict:
    """按信心档（高/中/低）+ 总体，统计对/错/平/未定与命中率。"""
    rows = conn.execute(
        "SELECT confidence, outcome, COUNT(*) AS c FROM calibration "
        "GROUP BY confidence, outcome"
    ).fetchall()
    buckets: dict[str, dict[str, int]] = {}
    for r in rows:
        conf = r["confidence"] or "?"
        key = r["outcome"] or "未定"
        buckets.setdefault(conf, {}).setdefault(key, 0)
        buckets[conf][key] += r["c"]

    def _rate(b: dict[str, int]) -> float | None:
        right, wrong = b.get("对", 0), b.get("错", 0)
        return right / (right + wrong) if (right + wrong) else None

    out = {"by_confidence": {}, "total": {"对": 0, "错": 0, "平": 0, "未定": 0}}
    for conf, b in buckets.items():
        out["by_confidence"][conf] = {
            "对": b.get("对", 0), "错": b.get("错", 0),
            "平": b.get("平", 0), "未定": b.get("未定", 0),
            "命中率": _rate(b),
        }
        for k in ("对", "错", "平", "未定"):
            out["total"][k] += b.get(k, 0)
    out["total"]["命中率"] = _rate(out["total"])
    return out


# ────────────────────────── 回填（从已有草稿播种） ──────────────────────────

def backfill_from_drafts(conn: sqlite3.Connection) -> int:
    """扫 data/brief_draft_*.json，把历史草稿里的 stance 补进 calibration。一次性播种用。"""
    n = 0
    for p in sorted(DATA_DIR.glob("brief_draft_*.json")):
        try:
            draft = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        n += snapshot_stances(draft, conn=conn)
    return n


# ────────────────────────── CLI ──────────────────────────

_CONF_ORDER = {"高": 0, "中": 1, "低": 2}


def _fmt_rate(r: float | None) -> str:
    return "—（样本不足）" if r is None else f"{r * 100:.0f}%"


def _print_summary(s: dict) -> None:
    print("📊 校准命中率（命中率 = 对 /（对+错），平与未定不计入分母）\n")
    print(f"{'信心':<6}{'对':>4}{'错':>4}{'平':>4}{'未定':>6}{'命中率':>12}")
    print("─" * 36)
    confs = sorted(s["by_confidence"], key=lambda c: _CONF_ORDER.get(c, 9))
    for conf in confs:
        b = s["by_confidence"][conf]
        print(f"{conf:<6}{b['对']:>4}{b['错']:>4}{b['平']:>4}{b['未定']:>6}{_fmt_rate(b['命中率']):>12}")
    t = s["total"]
    print("─" * 36)
    print(f"{'总体':<6}{t['对']:>4}{t['错']:>4}{t['平']:>4}{t['未定']:>6}{_fmt_rate(t['命中率']):>12}")
    scored = t["对"] + t["错"] + t["平"]
    if scored < 10:
        print(f"\n⚠ 已评 {scored} 条，样本偏少，命中率仅供参考。攒到 ~20+ 条再认真看趋势。")


def _print_pending(rows: list[sqlite3.Row], as_of: str) -> None:
    if not rows:
        print("✅ 暂无到期可评的判断（都还没满评估周期，或已全部打分）。")
        return
    print(f"🔎 截至 {as_of}，{len(rows)} 条判断到期可评（做出已满 {DEFAULT_AGE_DAYS} 天、尚未打分）：\n")
    for r in rows:
        print(f"  [{r['report_date']}] {r['ticker']}  倾向 {r['direction']} ｜ 信心 {r['confidence']}")
        if r["basis"]:
            print(f"      当时依据：{r['basis']}")
        if r["counter"]:
            print(f"      当时反方：{r['counter']}")
    print(
        "\n  打分：python3.9 src/calibration.py --score <日期> <TICKER> <对|错|平> "
        '[--move "近一周 +6%"] [--note "..."]'
    )


def main() -> None:
    p = argparse.ArgumentParser(description="校准回路：复盘历史判断的命中率")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--review", action="store_true", help="列出到期可评的判断")
    g.add_argument("--summary", action="store_true", help="按信心档统计命中率")
    g.add_argument("--score", nargs=3, metavar=("DATE", "TICKER", "OUTCOME"),
                   help="给一条判断打分：DATE TICKER 对|错|平")
    g.add_argument("--backfill", action="store_true", help="从已有草稿回填历史 stance（一次性播种）")
    p.add_argument("--date", default=date.today().isoformat(), help="复盘基准日（默认今天）")
    p.add_argument("--age", type=int, default=DEFAULT_AGE_DAYS, help="到期天数阈值（默认 5）")
    p.add_argument("--move", help="打分时观察到的价格变动（建议带来源）")
    p.add_argument("--note", help="打分备注")
    args = p.parse_args()

    init_db()
    with get_connection() as conn:
        if args.review:
            _print_pending(pending(conn, args.date, args.age), args.date)
        elif args.summary:
            _print_summary(summary(conn))
        elif args.backfill:
            n = backfill_from_drafts(conn)
            print(f"✅ 回填完成，写入/更新 {n} 条 stance 快照。")
            _print_summary(summary(conn))
        elif args.score:
            d, tk, oc = args.score
            try:
                ok = score(conn, d, tk.upper(), oc, move=args.move, note=args.note)
            except ValueError as e:
                sys.exit(f"❌ {e}")
            if ok:
                print(f"✅ 已记录：[{d}] {tk.upper()} → {oc}" + (f"（{args.move}）" if args.move else ""))
            else:
                print(f"⚠ 未找到可打分的判断（[{d}] {tk.upper()} 不存在或已评过）。")


if __name__ == "__main__":
    main()
