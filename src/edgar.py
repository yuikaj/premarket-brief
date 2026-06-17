"""SEC EDGAR 财报采集（模块 2.2）。

确定性数据层：ticker→CIK 映射、查近期备案、识别 10-Q/10-K/8-K，给出原文链接。
通俗解读由 Claude 读原文后写（模块 3.3），不在此文件。

合规（EDGAR 必做）：
  · 所有请求带 User-Agent，取自 .env 的 SEC_USER_AGENT（格式 "App 邮箱"）
  · 控制频率：EDGAR 限 ≤10 req/s，本工具一次只查几只持仓，逐个串行即可

纯标准库（urllib）。CIK 映射表缓存到 data/，避免每天重下。
"""

from __future__ import annotations

import json
import os
import urllib.request
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
TICKERS_CACHE = DATA_DIR / "company_tickers.json"

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"

EARNINGS_FORMS = ("10-Q", "10-K")
ALL_FORMS = ("10-Q", "10-K", "8-K")


def load_env() -> None:
    """极简 .env 读取：把 KEY=VALUE 写入 os.environ（不覆盖已存在的）。"""
    envf = ROOT / ".env"
    if not envf.exists():
        return
    for line in envf.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


def user_agent() -> str:
    load_env()
    return os.environ.get("SEC_USER_AGENT") or (
        "premarket-brief/0.1 (personal research; 请在 .env 设置 SEC_USER_AGENT)"
    )


def _get_json(url: str, timeout: int = 15) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": user_agent(), "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


# ────────────────────────── ticker → CIK ──────────────────────────

def _load_ticker_map(refresh: bool = False) -> dict[str, str]:
    if TICKERS_CACHE.exists() and not refresh:
        raw = json.loads(TICKERS_CACHE.read_text(encoding="utf-8"))
    else:
        raw = _get_json(TICKERS_URL)
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        TICKERS_CACHE.write_text(json.dumps(raw), encoding="utf-8")
    return {v["ticker"].upper(): str(v["cik_str"]).zfill(10) for v in raw.values()}


def get_cik(ticker: str) -> str | None:
    return _load_ticker_map().get(ticker.upper())


# ────────────────────────── 近期备案 ──────────────────────────

def _filing_url(cik: str, accession: str, primary_doc: str) -> str:
    acc = accession.replace("-", "")
    return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc}/{primary_doc}"


def recent_filings(cik: str, within_days: int = 60) -> dict:
    """返回 {recent_earnings, recent_8k, latest_quarterly}。

    recent_earnings   窗口内（默认 60 天）的 10-Q/10-K，最值得解读
    recent_8k         窗口内的 8-K（重大事件，常含财报新闻稿；默认只计数、按需进报告）
    latest_quarterly  最近一份 10-Q/10-K（即便超窗口），作背景
    """
    sub = _get_json(SUBMISSIONS_URL.format(cik=cik))
    r = sub["filings"]["recent"]
    today = date.today()

    recent_earnings: list[dict] = []
    recent_8k: list[dict] = []
    latest_quarterly: dict | None = None

    for form, filed, period, acc, doc in zip(
        r["form"], r["filingDate"], r["reportDate"], r["accessionNumber"], r["primaryDocument"]
    ):
        if form not in ALL_FORMS:
            continue
        age = (today - datetime.strptime(filed, "%Y-%m-%d").date()).days
        rec = {
            "form": form,
            "filed": filed,
            "period": period,
            "url": _filing_url(cik, acc, doc),
            "age_days": age,
        }
        if form in EARNINGS_FORMS:
            if latest_quarterly is None:  # 数组按时间倒序，第一条即最新
                latest_quarterly = rec
            if age <= within_days:
                recent_earnings.append(rec)
        elif form == "8-K" and age <= within_days:
            recent_8k.append(rec)

    return {
        "recent_earnings": recent_earnings,
        "recent_8k": recent_8k,
        "latest_quarterly": latest_quarterly,
    }


# ────────────────────────── 关键财务数字（XBRL） ──────────────────────────
# 关键数字直接取 SEC 官方 XBRL 结构化数据，而非 LLM 读 HTML —— 杜绝财报数字幻觉。

CONCEPT_URL = "https://data.sec.gov/api/xbrl/companyconcept/CIK{cik}/us-gaap/{tag}.json"
_CONCEPTS = {
    "revenue": [
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "Revenues",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
    ],
    "net_income": ["NetIncomeLoss"],
    "eps_diluted": ["EarningsPerShareDiluted"],
}


def _parse_items(items: list) -> list[dict]:
    out = []
    for it in items:
        end = it.get("end")
        if not end:
            continue
        try:
            ed = datetime.strptime(end, "%Y-%m-%d").date()
            sd = datetime.strptime(it["start"], "%Y-%m-%d").date() if it.get("start") else None
        except (ValueError, KeyError):
            continue
        out.append({**it, "_end": ed, "_dur": (ed - sd).days if sd else 0})
    return out


def _pick_quarterly(items: list[dict], target_end: date):
    same = [i for i in items if i["_end"] == target_end]
    if not same:
        return None
    quarterly = [i for i in same if 60 <= i["_dur"] <= 100]
    return min(quarterly or same, key=lambda i: i["_dur"])


def key_financials(cik: str, period_end: str) -> dict:
    """取该报告期的官方关键数字（营收/净利/摊薄EPS）+ 去年同期值，用于算 YoY。

    返回 {revenue: {val, unit, prior}, net_income: {...}, eps_diluted: {...}}，
    取不到的概念缺省省略。数字均来自 SEC XBRL，可追溯、不经 LLM 改写。
    """
    target = datetime.strptime(period_end, "%Y-%m-%d").date()
    prior = target.replace(year=target.year - 1)
    result: dict = {}
    for label, tags in _CONCEPTS.items():
        for tag in tags:
            try:
                data = _get_json(CONCEPT_URL.format(cik=cik, tag=tag))
            except Exception:  # noqa: BLE001
                continue
            units = data.get("units", {})
            unit = next(iter(units), None)
            if not unit:
                continue
            items = _parse_items(units[unit])
            cur = _pick_quarterly(items, target)
            if not cur:
                continue
            py, best = None, 11
            for i in items:
                if 60 <= i["_dur"] <= 100:
                    diff = abs((i["_end"] - prior).days)
                    if diff < best:
                        best, py = diff, i
            result[label] = {"val": cur["val"], "unit": unit, "prior": py["val"] if py else None}
            break
    return result


def earnings_for_ticker(ticker: str, within_days: int = 60) -> dict:
    """对单只持仓查 EDGAR，返回结构化结果（含容错）。"""
    cik = get_cik(ticker)
    if not cik:
        return {"ticker": ticker, "cik": None, "error": "未在 EDGAR 找到该 ticker 的 CIK"}
    try:
        data = recent_filings(cik, within_days=within_days)
    except Exception as e:  # noqa: BLE001 —— 单源失败不拖垮整份报告
        return {"ticker": ticker, "cik": cik, "error": f"查询失败（{type(e).__name__}: {e}）"}
    return {"ticker": ticker, "cik": cik, **data}


if __name__ == "__main__":
    import sys

    tk = sys.argv[1] if len(sys.argv) > 1 else "AAPL"
    print(f"User-Agent: {user_agent()}")
    res = earnings_for_ticker(tk)
    print(json.dumps(res, ensure_ascii=False, indent=2))
