"""盘中行情抓取（开盘以来涨跌）——真数字来自 CNBC 行情服务，不经 LLM。

设计与防幻觉一致（同 edgar.py 取 XBRL 的思路）：
  · 数字直接来自 CNBC 公开行情接口，Python 抓取/解析，Claude 只在旁边写解读、不编数字。
  · 取不到就返回缺省（None），渲染层显示"盘中数据暂缺"，绝不臆造。

数据源：CNBC quote-html-webservice（免 key、JSON、支持竖线批量），约延迟 ~15 分钟。
  单请求即可批量取全部自选；失败优雅降级。

纯标准库（urllib / json / ssl）。自检：python3.9 src/quotes.py
"""

from __future__ import annotations

import json
import ssl
import urllib.parse
import urllib.request

_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
_BASE = (
    "https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol"
    "?symbols={syms}&requestMethod=itv&noform=1&partnerId=2&fund=1&exthrs=1&output=json"
)

# 数据来源标注（渲染时作为可追溯来源，诚实标延迟）
SOURCE_LABEL = "CNBC 行情（约延迟 15 分钟）"
SOURCE_URL = "https://www.cnbc.com/quotes/"


def _to_float(v: str | float | None) -> float | None:
    """CNBC 价格可能带千分位逗号（'1,139.08'），统一去逗号转 float。"""
    if v is None:
        return None
    try:
        return float(str(v).replace(",", "").strip())
    except (ValueError, AttributeError):
        return None


def fetch_quotes(tickers: list[str], timeout: int = 20) -> dict[str, dict]:
    """批量取盘中行情。返回 {ticker: {open,last,pct,high,low,asof}}；缺的不进字典。

    pct = 开盘以来涨跌% = (last-open)/open*100，四舍五入两位。
    整体抓取失败（网络/解析）→ 返回 {}，由调用方优雅降级。
    """
    tickers = [t.strip().upper() for t in tickers if t and t.strip()]
    if not tickers:
        return {}

    syms = urllib.parse.quote("|".join(tickers), safe="")
    url = _BASE.format(syms=syms)
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            data = json.load(resp)
    except Exception:  # noqa: BLE001 —— 网络/超时/解析任何错都降级
        return {}

    try:
        fq = data["FormattedQuoteResult"]["FormattedQuote"]
    except (KeyError, TypeError):
        return {}
    if isinstance(fq, dict):
        fq = [fq]

    out: dict[str, dict] = {}
    for q in fq:
        if not isinstance(q, dict) or q.get("code") != 0:
            continue
        sym = (q.get("symbol") or "").upper()
        o = _to_float(q.get("open"))
        last = _to_float(q.get("last"))
        if not sym or o is None or last is None or o == 0:
            continue
        out[sym] = {
            "open": o,
            "last": last,
            "pct": round((last - o) / o * 100, 2),
            "high": _to_float(q.get("high")),
            "low": _to_float(q.get("low")),
            "asof": q.get("last_timedate") or q.get("last_time") or "",
        }
    return out


def pct_str(pct: float | None) -> str:
    """把 pct 格式化成 verify.py 认可的 price_change 形态（+1.2% / -3.7%）。"""
    if pct is None:
        return ""
    return f"{pct:+.1f}%"


if __name__ == "__main__":
    import sys

    # 自检用通用示例，不写真实自选（ticker 组合会暴露持仓，同 .gitignore 的口径）
    test = sys.argv[1:] or ["AAPL", "MSFT", "SPY"]
    print(f"抓取 {len(test)} 只（来源：{SOURCE_LABEL}）…")
    res = fetch_quotes(test)
    for t in test:
        q = res.get(t)
        if q:
            print(f"  {t:6} 开 {q['open']:>9.2f} → 现 {q['last']:>9.2f}  开盘以来 {pct_str(q['pct'])}  截至 {q['asof']}")
        else:
            print(f"  {t:6} ⚠ 盘中数据暂缺")
    print(f"\n覆盖 {len(res)}/{len(test)}")
