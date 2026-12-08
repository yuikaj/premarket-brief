#!/usr/bin/env python3.9
"""把 calibration 表里已打分的结果聚合成一份 ticker-free 的 JSON 报告。

和 `score_calibration.py` 的分工：那个脚本负责**定对错**（抓 Nasdaq 历史价、
按开盘→第 N 个交易日收盘算收益、写回 outcome），是有网络依赖的一步。
这个脚本只读**它已经写进库的结果**，做聚合和区间估计，纯离线、可重跑、不写库。

为什么要单独一份：这些数字要被引用到项目之外（README、展示站），
而 calibration 表里带 ticker —— 那等于持仓/关注列表。
本脚本的输出**只有计数和比率，逐票信息一律不出库**，可以安全公开。

    python3.9 scripts/calibration_summary.py
    python3.9 scripts/calibration_summary.py --json > reports/calibration_summary.json
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "brief.db"

NEUTRAL = "中性观望"
LONG = "偏多"
BAND = 0.01  # 与 score_calibration.py 的默认平盘带一致
_PCT = re.compile(r"([+-]?\d+(?:\.\d+)?)%")


def wilson(k: int, n: int):
    """Wilson 95% 区间。样本小的时候正态近似会给出越界的区间。"""
    if n == 0:
        return None, None
    z = 1.959963984540054
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return round(c - h, 4), round(c + h, 4)


def rate(k: int, n: int):
    lo, hi = wilson(k, n)
    return dict(correct=k, n=n,
                rate=round(k / n, 4) if n else None, ci95=[lo, hi])


def parse_ret(move: str):
    """从 move 文本里取收益率。取最后一个百分数，前面的日期不含 %。"""
    if not move:
        return None
    m = _PCT.findall(move)
    return float(m[-1]) / 100.0 if m else None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--db", default=str(DB_PATH))
    args = ap.parse_args()

    con = sqlite3.connect(args.db)
    con.row_factory = sqlite3.Row
    rows = [dict(r) for r in con.execute(
        "SELECT report_date, direction, confidence, outcome, move FROM calibration")]
    con.close()

    directional = [r for r in rows if r["direction"] != NEUTRAL]
    neutral = [r for r in rows if r["direction"] == NEUTRAL]

    # ① 表态画像 —— 完全不依赖价格
    profile = dict(
        total_stances=len(rows),
        report_days=len({r["report_date"] for r in rows}),
        directional=len(directional),
        neutral=len(neutral),
        long=sum(1 for r in directional if r["direction"] == LONG),
        short=sum(1 for r in directional if r["direction"] != LONG),
        high_confidence_total=sum(1 for r in rows if r["confidence"] == "高"),
        high_confidence_directional=sum(
            1 for r in directional if r["confidence"] == "高"),
    )

    # ② 命中率 × 信心档 —— 只看落在平盘带外、真正有对错的方向性判断
    hit = [r for r in directional if r["outcome"] in ("对", "错")]
    by_conf = {}
    for conf in ("高", "中", "低"):
        sub = [r for r in hit if r["confidence"] == conf]
        if sub:
            by_conf[conf] = rate(sum(1 for r in sub if r["outcome"] == "对"), len(sub))
    overall = rate(sum(1 for r in hit if r["outcome"] == "对"), len(hit))

    gap = None
    if "中" in by_conf and "低" in by_conf:
        gap = round(by_conf["中"]["rate"] - by_conf["低"]["rate"], 4)

    # ③ 基线对照 —— 同样这些行上「一律偏多」拿多少
    rets = [(r, parse_ret(r["move"])) for r in hit]
    usable = [(r, v) for r, v in rets if v is not None]
    always_long = rate(sum(1 for _, v in usable if v > 0), len(usable))

    # 「挑时机」本身有没有信息量：判偏多的行 vs 保持中性的行，实际上涨率
    def up_rate(subset):
        vals = [parse_ret(r["move"]) for r in subset]
        vals = [v for v in vals if v is not None]
        return rate(sum(1 for v in vals if v > 0), len(vals))

    timing = dict(
        committed_long=up_rate([r for r in directional if r["direction"] == LONG]),
        stayed_neutral=up_rate(neutral),
    )

    out = dict(
        stance_profile=profile,
        hit_rate_by_confidence=by_conf,
        hit_rate_overall=overall,
        confidence_gap_pp=round(gap * 100, 1) if gap is not None else None,
        baseline_always_long=always_long,
        timing_information=timing,
        band=BAND,
        caveat=("hit rate counts only directional calls that landed outside the "
                "±1% flat band; neutral stances make no directional claim and are "
                "excluded from the denominator by design"),
    )

    if args.json:
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return

    p = out["stance_profile"]
    print(f"{p['total_stances']} 条 stance / {p['report_days']} 个交易日")
    print(f"  方向性 {p['directional']}（偏多 {p['long']} / 偏空 {p['short']}）"
          f"，中性 {p['neutral']}")
    print(f"  高置信度共 {p['high_confidence_total']} 条，"
          f"其中方向性 {p['high_confidence_directional']} 条")
    print("\n命中率 × 信心档（平盘带外的方向性判断）")
    for conf, r in out["hit_rate_by_confidence"].items():
        print(f"  {conf}  {r['correct']}/{r['n']} = {r['rate']:.1%}  "
              f"CI [{r['ci95'][0]:.1%}, {r['ci95'][1]:.1%}]")
    o = out["hit_rate_overall"]
    print(f"  合计 {o['correct']}/{o['n']} = {o['rate']:.1%}")
    if out["confidence_gap_pp"] is not None:
        print(f"  中 − 低 = {out['confidence_gap_pp']:+.1f}pp")
    b = out["baseline_always_long"]
    print(f"\n基线「一律偏多」同样本 {b['correct']}/{b['n']} = {b['rate']:.1%}")
    t = out["timing_information"]
    print(f"判偏多的行上涨率 {t['committed_long']['rate']:.1%}"
          f"（n={t['committed_long']['n']}）  vs  "
          f"保持中性的行 {t['stayed_neutral']['rate']:.1%}"
          f"（n={t['stayed_neutral']['n']}）")


if __name__ == "__main__":
    main()
