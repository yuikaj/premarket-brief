"""防幻觉约束（render 前结构校验 + 来源回链核验）。

两层：
  ① validate_draft —— 渲染前的结构硬约束，违反则拒绝出报告：
       · highlights/holdings 的 kind 只能 fact / opinion
       · price_change 必须形如 +1.2% / -3.73%，或留空（杜绝随手编涨跌）
       · overnight 出现数字/金额的持仓，必须至少有一条 source（事实须可追溯）
       · 每条 source 的 URL 必须是合法 http(s) 链接
  ③ verify_source —— 用 urllib 尝试抓取来源页：
       · 可访问(200) → 标 ok；若 source 带 expects 字面量，逐条检查是否真出现在页面
       · 403/超时/报错 → 标 unverified（把"无法验证"变成可见提醒，而非默认可信）
     注意：很多财经站(如 GuruFocus)会 403，核验失败属正常，报告里如实标"未能自动核验"。

纯标准库（urllib / re / ssl）。
"""

from __future__ import annotations

import json
import re
import ssl
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

_BLOCKLIST_PATH = Path(__file__).resolve().parent.parent / "config" / "source_blocklist.json"

PRICE_RE = re.compile(r"^[+-]?\d+(\.\d+)?%$")
URL_RE = re.compile(r"^https?://", re.IGNORECASE)
# 粗略"含数字/金额"判定：$、百分比、或 2 位以上数字（宁可严，触发就要求引用）
FIGURE_RE = re.compile(r"\$\s?\d|\d+(\.\d+)?\s?%|\d{2,}")
# 信心度里若出现百分比/数字概率，视为违规（PRD 4.2：禁止伪精确）
PERCENT_RE = re.compile(r"\d+\s*%|\d+\s*分|0?\.\d+")

# 模块四：倾向 / 信心 的合法取值
VALID_DIRECTIONS = {"偏多", "偏空", "中性观望"}
VALID_CONFIDENCE = {"高", "中", "低"}

_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


class DraftValidationError(Exception):
    """草稿违反结构硬约束，拒绝渲染。"""


# ────────────────────────── 来源域名管控 ──────────────────────────

def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def _domain_matches(host: str, domain: str) -> bool:
    """host 是否属于 domain（含子域）。"""
    domain = domain.lower().strip()
    return bool(domain) and (host == domain or host.endswith("." + domain))


def load_source_policy() -> tuple[list[str], list[str], list[str]]:
    """读取 config/source_blocklist.json，返回 (blocked, low_trust, trusted) 域名列表。"""
    if not _BLOCKLIST_PATH.exists():
        return [], [], []
    try:
        raw = json.loads(_BLOCKLIST_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return [], [], []
    return (
        list(raw.get("blocked", [])),
        list(raw.get("low_trust", [])),
        list(raw.get("trusted", [])),
    )


def classify_host(
    host: str, blocked: list[str], low_trust: list[str], trusted: list[str] | None = None
) -> str:
    """返回 'blocked' / 'low_trust' / 'trusted' / 'ok'（blocked 优先级最高）。"""
    if any(_domain_matches(host, d) for d in blocked):
        return "blocked"
    if any(_domain_matches(host, d) for d in (low_trust or [])):
        return "low_trust"
    if any(_domain_matches(host, d) for d in (trusted or [])):
        return "trusted"
    return "ok"


# ────────────────────────── ① 结构校验 ──────────────────────────

def stance_present(stance: dict | None) -> bool:
    """stance 是否有实质内容（任一字段非空）。全空的脚手架视为"无倾向"。"""
    if not stance:
        return False
    return any((stance.get(k) or "").strip() for k in ("direction", "confidence", "basis", "counter"))


def _check_stance(label: str, stance: dict) -> list[str]:
    """模块四四要素硬约束：倾向/信心合法、必须有依据和反方、信心禁用百分比。"""
    errors: list[str] = []
    direction = (stance.get("direction") or "").strip()
    confidence = (stance.get("confidence") or "").strip()
    basis = (stance.get("basis") or "").strip()
    counter = (stance.get("counter") or "").strip()

    if direction not in VALID_DIRECTIONS:
        errors.append(f"{label}.stance.direction 非法：{direction!r}（须 {sorted(VALID_DIRECTIONS)}）")
    if confidence not in VALID_CONFIDENCE:
        errors.append(f"{label}.stance.confidence 非法：{confidence!r}（须 高/中/低，禁用百分比）")
    elif PERCENT_RE.search(confidence):
        errors.append(f"{label}.stance.confidence 不得用百分比/数字概率：{confidence!r}")
    if not basis:
        errors.append(f"{label}.stance 缺少 basis（依据）—— 带倾向的判断必须给依据")
    if not counter:
        errors.append(f"{label}.stance 缺少 counter（反方）—— 每条倾向必须附反方视角（PRD 4.1 铁律）")
    return errors


def _check_sources(label: str, sources: list, blocked: list[str]) -> list[str]:
    """校验一组 source 的 URL 合法性与黑名单。"""
    errors: list[str] = []
    for j, s in enumerate(sources):
        url = (s.get("url") or "").strip()
        if not URL_RE.match(url):
            errors.append(f"{label}.sources[{j}] URL 非法/缺失：{url!r}")
            continue
        host = _host(url)
        if any(_domain_matches(host, d) for d in blocked):
            errors.append(
                f"{label}.sources[{j}] 来源域名在黑名单中：{host}（小报/不可信源，拒绝引用）"
            )
    return errors


def validate_draft(draft: dict) -> list[str]:
    """返回错误列表；非空即应拒绝渲染。"""
    errors: list[str] = []
    blocked, _, _ = load_source_policy()

    for i, h in enumerate(draft.get("highlights", [])):
        kind = h.get("kind", "fact")
        if kind not in ("fact", "opinion"):
            errors.append(f"highlights[{i}].kind 非法：{kind!r}（须 fact / opinion）")

    # 持仓
    for i, h in enumerate(draft.get("holdings", [])):
        tk = h.get("ticker", f"#{i}")
        sources = h.get("sources", []) or []

        pc = h.get("price_change", "") or ""
        if pc and not PRICE_RE.match(pc):
            errors.append(
                f"{tk}.price_change 格式非法：{pc!r}（须形如 +1.2% / -3.73%，或留空）"
            )

        if FIGURE_RE.search(h.get("overnight", "") or "") and not sources:
            errors.append(
                f"{tk}.overnight 含数字/金额却无 source —— 事实必须可追溯，请补来源或删去数字"
            )
        errors += _check_sources(tk, sources, blocked)

        stance = h.get("stance")
        if stance_present(stance):
            errors += _check_stance(tk, stance)

    # 关注列表（只盯不持有，仍走同一套：带数字的隔夜动态必须有 source）
    for i, w in enumerate(draft.get("watchlist", [])):
        tk = w.get("ticker", f"watch#{i}")
        sources = w.get("sources", []) or []
        if FIGURE_RE.search(w.get("overnight", "") or "") and not sources:
            errors.append(
                f"关注列表[{tk}].overnight 含数字/金额却无 source —— 事实必须可追溯，请补来源或删去数字"
            )
        errors += _check_sources(f"关注列表[{tk}]", sources, blocked)

    # 财报（有摘要的条目必须挂 EDGAR 原文链接，作可追溯来源）
    for i, e in enumerate(draft.get("earnings", [])):
        if (e.get("summary") or "").strip():
            tk = e.get("ticker", f"earnings#{i}")
            url = (e.get("url") or "").strip()
            if not URL_RE.match(url):
                errors.append(f"财报[{tk}] 有摘要却缺合法原文链接：{url!r}")

    # 板块（防幻觉同样适用：板块带数字的论述也必须有来源）
    for i, t in enumerate(draft.get("themes", [])):
        name = t.get("name", f"theme#{i}")
        sources = t.get("sources", []) or []
        body = " ".join(
            str(t.get(k, "") or "") for k in ("logic", "catalysts_risks", "movers")
        )
        if FIGURE_RE.search(body) and not sources:
            errors.append(
                f"板块「{name}」论述含数字却无 source —— 事实必须可追溯，请补来源或删去数字"
            )
        errors += _check_sources(f"板块「{name}」", sources, blocked)

    return errors


def assert_valid(draft: dict) -> None:
    """校验失败则抛 DraftValidationError（附全部问题）。"""
    errors = validate_draft(draft)
    if errors:
        raise DraftValidationError(
            "草稿未通过防幻觉结构校验，已拒绝渲染：\n  - " + "\n  - ".join(errors)
        )


# ────────────────────────── ③ 来源回链核验 ──────────────────────────

def verify_source(url: str, expects: list[str] | None = None, timeout: int = 8) -> dict:
    """抓取来源页，返回核验结果 dict。

    {
      "status": "ok" | "unverified",
      "note": "...",                 # 人类可读说明
      "checks": [{"text": "...", "found": bool}, ...]   # 仅 expects 非空时
    }
    """
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            body = resp.read(800_000).decode("utf-8", "ignore")
    except urllib.error.HTTPError as e:
        return {"status": "unverified", "note": f"HTTP {e.code}（来源拒绝/不可读）", "checks": []}
    except Exception as e:  # noqa: BLE001 —— 超时/连接/SSL 等一律降级为未核验
        return {"status": "unverified", "note": f"抓取失败（{type(e).__name__}）", "checks": []}

    checks = [{"text": t, "found": t in body} for t in (expects or [])]
    if checks and not all(c["found"] for c in checks):
        missing = [c["text"] for c in checks if not c["found"]]
        return {"status": "unverified", "note": f"页面可访问，但未找到：{missing}", "checks": checks}
    return {"status": "ok", "note": "来源可访问" + ("，引用字面已核对" if checks else ""), "checks": checks}


def _annotate_sources(
    sources: list, low_trust: list[str], trusted: list[str], timeout: int
) -> None:
    for s in sources or []:
        url = (s.get("url") or "").strip()
        if URL_RE.match(url):
            s["_verify"] = verify_source(url, s.get("verify"), timeout=timeout)
            host = _host(url)
            if any(_domain_matches(host, d) for d in low_trust):
                s["_trust"] = "low"
            elif any(_domain_matches(host, d) for d in trusted):
                s["_trust"] = "trusted"
            else:
                s["_trust"] = "ok"
        else:
            s["_verify"] = {"status": "unverified", "note": "URL 缺失", "checks": []}
            s["_trust"] = "ok"


def verify_draft_sources(draft: dict, timeout: int = 8) -> None:
    """就地给每条 source（持仓 + 板块）附 `_verify` + `_trust` 结果。"""
    _, low_trust, trusted = load_source_policy()
    for h in draft.get("holdings", []):
        _annotate_sources(h.get("sources", []), low_trust, trusted, timeout)
    for w in draft.get("watchlist", []):
        _annotate_sources(w.get("sources", []), low_trust, trusted, timeout)
    for t in draft.get("themes", []):
        _annotate_sources(t.get("sources", []), low_trust, trusted, timeout)
