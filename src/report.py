"""报告渲染与落盘（模块五）。

输入：一份结构化"草稿"（dict，由 Claude 联网搜索+梳理后填好），
输出：
  - reports/brief_YYYYMMDD.md    （存档源，对内/可回看）
  - reports/brief_YYYYMMDD.html  （带样式，浏览器双击即读，主交付物）
  - 写入 reports 表（历史留存，模块 5.3）
并把当天用到的新闻源记入 news_cache（去重）。

M0 范围：隔夜要点 + 持仓动态 + 免责页脚。
（倾向/信心 → Phase 4；板块/术语 → Phase 3；财报 → Phase 5）

纯标准库。

草稿 JSON 结构：
{
  "report_date": "2026-06-11",       # YYYY-MM-DD
  "weekday": "周四",                  # 可选，缺省自动推算
  "highlights": [                     # 隔夜要点 3-5 条
    {"text": "...", "kind": "fact"},  # kind: fact(🟢) / opinion(🟡)
    ...
  ],
  "holdings": [
    {
      "ticker": "AAPL",
      "price_change": "+1.2%",        # 可选，拿不到则留空
      "overnight": "隔夜动态（通俗）", # 必填
      "watch": "需留意的事",           # 可选
      "sources": [                     # 可选，引用+去重用
        {"title": "...", "url": "...", "source": "Reuters", "published_at": "..."}
      ]
    }
  ]
}
"""

from __future__ import annotations

import html
import sqlite3
from datetime import date, datetime
from pathlib import Path

from calibration import snapshot_stances
from db import PROJECT_ROOT, get_connection
from news_cache import record_source
from verify import assert_valid, stance_present, verify_draft_sources

REPORTS_DIR = PROJECT_ROOT / "reports"

DISCLAIMER = (
    "本报告为 AI 基于公开信息的分析，不构成投资建议。"
    "AI 可能出错、数据可能延迟，所有决策与风险由用户自负。"
)

_WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
_KIND_BADGE = {"fact": "🟢事实", "opinion": "🟡观点"}


def _verify_badge(s: dict) -> tuple[str, str]:
    """返回 (徽章文字, 备注)。区分三档，避免"链接能开"被误当"内容已核"：
      ✓已核对  来源可访问且引用字面在页面中找到（最强）
      ✓可访问  来源链接能打开，但未声明可核对的字面（仅证明链接有效）
      ⚠未核验  抓取失败/403/超时，或声明的字面没找到
    """
    v = s.get("_verify")
    if not v:
        return "", ""
    if v["status"] == "ok":
        return ("✓已核对" if v.get("checks") else "✓可访问"), v.get("note", "")
    return "⚠未核验", v.get("note", "")


def _weekday_cn(report_date: str) -> str:
    d = datetime.strptime(report_date, "%Y-%m-%d").date()
    return _WEEKDAYS[d.weekday()]


# ────────────────────────── Markdown 渲染 ──────────────────────────

def _md_source_lines(sources: list) -> list[str]:
    out: list[str] = []
    for s in sources or []:
        src = s.get("source", "")
        tag = f"（{src}）" if src else ""
        badge, _ = _verify_badge(s)
        badge_txt = f" [{badge}]" if badge else ""
        if s.get("_trust") == "low":
            badge_txt += " [⚠低可信源]"
        elif s.get("_trust") == "trusted":
            badge_txt += " [✓可信源]"
        out.append(f"    - 来源：{s.get('title', '')}{tag}{badge_txt} {s.get('url', '')}")
    return out


def _intraday_oneliner(item: dict) -> str:
    """把某只股票的 intraday（开盘以来）结构化数据格式化成一句话；无数据返回空串。
    数字来自 CNBC（--plan 注入），非 LLM 撰写。"""
    iv = item.get("intraday")
    if not iv or iv.get("pct") is None or not iv.get("open"):
        return ""
    s = f"{iv['pct']:+.2f}%（开 {iv['open']:.2f} → 现 {iv['last']:.2f}"
    if iv.get("asof"):
        s += f"，截至 {iv['asof']}"
    if iv.get("source"):
        s += f" · {iv['source']}"
    return s + "）"


def _intraday_snapshot(items: list) -> str:
    """一行紧凑：T1 +x.x% · T2 -y.y% …（仅含有盘中数据的）。"""
    parts = []
    for it in items or []:
        iv = it.get("intraday")
        if iv and iv.get("pct") is not None:
            parts.append(f"{it.get('ticker', '')} {iv['pct']:+.1f}%")
    return " · ".join(parts)


def render_markdown(
    draft: dict, explain_terms: bool = True, confidence_mode: bool = True
) -> str:
    rd = draft["report_date"]
    wd = draft.get("weekday") or _weekday_cn(rd)
    lines: list[str] = [f"【美股早报 · {rd}（{wd}）】", ""]

    # 一、隔夜要点
    lines.append("═══ 一、隔夜要点 ═══")
    highlights = draft.get("highlights", [])
    if highlights:
        for i, h in enumerate(highlights, 1):
            badge = _KIND_BADGE.get(h.get("kind", "fact"), "🟢事实")
            lines.append(f"{i}. {badge} {h['text']}")
    else:
        lines.append("（今晨无显著隔夜要点）")
    lines.append("")

    # 二、我的持仓
    lines.append("═══ 二、我的持仓 ═══")
    for h in draft.get("holdings", []):
        head = f"▸ {h['ticker']}"
        if h.get("price_change"):
            head += f"  [昨日 {h['price_change']}]"
        lines.append(head)
        iv = _intraday_oneliner(h)
        if iv:
            lines.append(f"  · 开盘以来：{iv}")
        lines.append(f"  · 隔夜动态：{h.get('overnight', '（暂无相关动态）')}")
        if h.get("watch"):
            lines.append(f"  · 需留意：{h['watch']}")
        st = h.get("stance")
        if confidence_mode and stance_present(st):
            lines.append(
                f"  · 倾向：{st['direction']} ｜ 信心：{st['confidence']}  🟡AI推测"
            )
            lines.append(f"    依据：{st.get('basis', '')}")
            lines.append(f"    反方：{st.get('counter', '')}")
        lines += _md_source_lines(h.get("sources", []))
        lines.append("")

    # 三、关注列表（只盯不持有，轻量扫描）
    watchlist = draft.get("watchlist")
    if watchlist is not None:
        lines.append("═══ 三、关注列表 ═══")
        active = [w for w in watchlist if (w.get("overnight") or "").strip()]
        if active:
            for w in active:
                lines.append(f"▸ {w['ticker']}")
                ivw = _intraday_oneliner(w)
                if ivw:
                    lines.append(f"  · 开盘以来：{ivw}")
                lines.append(f"  · 隔夜动态：{w['overnight']}")
                lines += _md_source_lines(w.get("sources", []))
            lines.append("")
        else:
            lines.append("今晨关注列表无显著新闻动态。")
            lines.append("")
        snap = _intraday_snapshot(watchlist)
        if snap:
            lines.append(f"开盘以来一览（全部关注）：{snap}")
            lines.append("")

    # 四、关注板块
    themes = draft.get("themes", [])
    if themes:
        lines.append("═══ 四、关注板块 ═══")
        for t in themes:
            lines.append(f"▸ {t['name']}")
            if t.get("logic"):
                lines.append(f"  · 近期逻辑：{t['logic']}")
            if t.get("catalysts_risks"):
                lines.append(f"  · 催化剂/风险：{t['catalysts_risks']}")
            if t.get("movers"):
                lines.append(f"  · 核心标的动态：{t['movers']}")
            lines += _md_source_lines(t.get("sources", []))
            lines.append("")

    # 五、财报日历
    earnings = [e for e in draft.get("earnings", []) if (e.get("summary") or "").strip()]
    if draft.get("earnings") is not None:
        lines.append("═══ 五、财报日历 ═══")
        if earnings:
            for e in earnings:
                lines.append(
                    f"▸ {e['ticker']}  {e.get('form', '')}"
                    f"（备案 {e.get('filed', '')} · 报告期 {e.get('period', '')}）"
                )
                lines.append(f"  · 通俗摘要：{e['summary']}")
                if e.get("vs_expectations"):
                    lines.append(f"  · 关键数字 vs 预期：{e['vs_expectations']}")
                if e.get("url"):
                    lines.append(f"    - 原文：{e['url']}  [EDGAR 官方]")
            lines.append("")
        else:
            lines.append("近 60 天无持仓公司新财报（10-Q/10-K）。")
            lines.append("")

    # 六、名词解释
    glossary = draft.get("glossary", [])
    if explain_terms and glossary:
        lines.append("═══ 六、名词解释 ═══")
        for g in glossary:
            lines.append(f"· {g['term']}：{g.get('plain', '')}")
        lines.append("")

    lines.append("───────────────────")
    lines.append(f"※ {DISCLAIMER}")
    return "\n".join(lines)


# ──────────────────────────── HTML 渲染 ────────────────────────────

_HTML_CSS = """
:root { color-scheme: light dark; }
body {
  font-family: -apple-system, "PingFang SC", "Hiragino Sans GB",
               "Microsoft YaHei", "Noto Sans CJK SC", sans-serif;
  max-width: 760px; margin: 0 auto; padding: 32px 24px 64px;
  line-height: 1.7; color: #1a1a1a; background: #fafafa;
}
h1 { font-size: 1.5rem; margin: 0 0 4px; }
.date { color: #888; font-size: .9rem; margin-bottom: 12px; }
.toc {
  position: sticky; top: 0; z-index: 10;
  display: flex; gap: 6px; flex-wrap: wrap;
  padding: 10px 0; margin: 0 0 20px;
  background: rgba(250, 250, 250, 0.95); backdrop-filter: blur(6px);
  border-bottom: 1px solid #e0e0e0;
}
.toc a {
  font-size: .85rem; color: #3a3a3a; text-decoration: none;
  padding: 4px 11px; border-radius: 999px; background: #ececec;
}
.toc a:hover { background: #dce6f0; color: #1a3a5a; }
h2 {
  font-size: 1.15rem; margin: 32px 0 12px; padding-bottom: 6px;
  border-bottom: 2px solid #e0e0e0; scroll-margin-top: 56px;
}
ol.highlights { padding-left: 1.4em; }
ol.highlights li { margin: 8px 0; }
.badge { font-size: .85rem; margin-right: 4px; }
.holding {
  background: #fff; border: 1px solid #ececec; border-radius: 10px;
  padding: 14px 18px; margin: 14px 0;
}
.holding .ticker { font-weight: 700; font-size: 1.05rem; }
.holding .chg { color: #666; font-weight: 500; font-size: .9rem; margin-left: 8px; }
.holding .row { margin: 6px 0; }
.holding .label { color: #555; font-weight: 600; }
.sources { margin: 8px 0 0; padding-left: 1.1em; font-size: .82rem; color: #777; }
.sources li { margin: 3px 0; }
.sources a { color: #3366cc; text-decoration: none; }
.sources a:hover { text-decoration: underline; }
.domain { color: #aaa; font-size: .92em; }
.vbadge { font-size: .92em; padding: 0 5px; border-radius: 4px; white-space: nowrap; }
.v-ok { color: #1a7f37; background: #e8f5e9; }
.v-warn { color: #9a6700; background: #fff3cd; }
.stance {
  margin: 10px 0 4px; padding: 10px 12px; border-radius: 8px;
  background: #f6f8fa; border: 1px solid #e3e7eb;
}
.stance-head { margin-bottom: 6px; }
.stance-row { margin: 3px 0; font-size: .95rem; }
.dir { font-weight: 700; padding: 1px 8px; border-radius: 4px; margin-right: 8px; }
.dir-long { color: #1a7f37; background: #e8f5e9; }
.dir-short { color: #b3261e; background: #fde8e6; }
.dir-neutral { color: #555; background: #ececec; }
.conf { color: #444; margin-right: 8px; }
.ai-tag { font-size: .82rem; color: #9a6700; }
.watch { border-left: 3px solid #9aa0a6; }
.theme { border-left: 3px solid #6a8caf; }
.earnings { border-left: 3px solid #b08968; }
.glossary { margin: 8px 0; }
.glossary dt { font-weight: 600; margin-top: 10px; }
.glossary dd { margin: 2px 0 0 1em; color: #555; }
.disclaimer {
  margin-top: 40px; padding-top: 14px; border-top: 1px solid #ddd;
  font-size: .8rem; color: #999;
}
@media (prefers-color-scheme: dark) {
  body { color: #e6e6e6; background: #1b1b1b; }
  .holding { background: #262626; border-color: #383838; }
  h2 { border-color: #3a3a3a; }
  .glossary dd { color: #bbb; }
  .toc { background: rgba(27, 27, 27, 0.95); border-color: #3a3a3a; }
  .toc a { background: #2c2c2c; color: #ddd; }
  .toc a:hover { background: #34465a; color: #cfe2f5; }
}
"""


def _esc(x) -> str:
    return html.escape(str(x or ""))


def _html_sources(sources: list) -> list[str]:
    if not sources:
        return []
    out = ['<ul class="sources">']
    for s in sources:
        src = f'（{_esc(s["source"])}）' if s.get("source") else ""
        url, title = _esc(s.get("url", "")), _esc(s.get("title", ""))
        link = f'<a href="{url}" target="_blank">{title}</a>' if url else title
        badge, note = _verify_badge(s)
        if badge:
            cls = "v-ok" if badge.startswith("✓") else "v-warn"
            badge_html = f' <span class="vbadge {cls}" title="{_esc(note)}">{badge}</span>'
        else:
            badge_html = ""
        domain = _esc(url.split("/")[2]) if "//" in url else ""
        dom_html = f' <span class="domain">{domain}</span>' if domain else ""
        if s.get("_trust") == "low":
            trust_html = ' <span class="vbadge v-warn">⚠低可信源</span>'
        elif s.get("_trust") == "trusted":
            trust_html = ' <span class="vbadge v-ok">✓可信源</span>'
        else:
            trust_html = ""
        out.append(f"<li>{link}{src}{dom_html}{badge_html}{trust_html}</li>")
    out.append("</ul>")
    return out


_DIR_CLASS = {"偏多": "dir-long", "偏空": "dir-short", "中性观望": "dir-neutral"}


def _html_stance(stance: dict) -> list[str]:
    d = stance.get("direction", "")
    c = stance.get("confidence", "")
    dcls = _DIR_CLASS.get(d, "dir-neutral")
    return [
        '<div class="stance">',
        '<div class="stance-head">'
        f'<span class="dir {dcls}">倾向：{_esc(d)}</span>'
        f'<span class="conf">信心：{_esc(c)}</span>'
        '<span class="ai-tag">🟡 AI 推测</span></div>',
        f'<div class="stance-row"><span class="label">依据：</span>{_esc(stance.get("basis", ""))}</div>',
        f'<div class="stance-row"><span class="label">反方：</span>{_esc(stance.get("counter", ""))}</div>',
        "</div>",
    ]


def _html_intraday(item: dict) -> str:
    """持仓/关注卡片里的「开盘以来」行（涨绿跌红）；无数据返回空串。
    数字来自 CNBC（--plan 注入），非 LLM 撰写。"""
    iv = item.get("intraday")
    if not iv or iv.get("pct") is None or not iv.get("open"):
        return ""
    pct = iv["pct"]
    color = "#0a8a0a" if pct > 0 else ("#c00" if pct < 0 else "#666")
    asof = f"，截至 {_esc(iv['asof'])}" if iv.get("asof") else ""
    src = f" · {_esc(iv['source'])}" if iv.get("source") else ""
    return (
        '<div class="row"><span class="label">开盘以来：</span>'
        f'<span style="color:{color};font-weight:700">{pct:+.2f}%</span>'
        f'（开 {iv["open"]:.2f} → 现 {iv["last"]:.2f}{asof}{src}）</div>'
    )


def _build_nav(draft: dict, explain_terms: bool) -> str:
    """根据实际存在的节，生成置顶跳转条（只列出会渲染的节）。"""
    glossary = draft.get("glossary", [])
    has_glossary = explain_terms and any((g.get("term") or "").strip() for g in glossary)
    sections = [
        ("highlights", "隔夜要点", True),
        ("holdings", "持仓", True),
        ("watchlist", "关注列表", draft.get("watchlist") is not None),
        ("themes", "板块", bool(draft.get("themes"))),
        ("earnings", "财报", draft.get("earnings") is not None),
        ("glossary", "名词解释", has_glossary),
    ]
    links = "".join(
        f'<a href="#{aid}">{label}</a>' for aid, label, present in sections if present
    )
    return f'<nav class="toc">{links}</nav>'


def render_html(
    draft: dict, explain_terms: bool = True, confidence_mode: bool = True
) -> str:
    rd = draft["report_date"]
    wd = draft.get("weekday") or _weekday_cn(rd)

    parts: list[str] = [
        "<!doctype html>",
        '<html lang="zh-CN"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>美股早报 {_esc(rd)}</title>",
        f"<style>{_HTML_CSS}</style></head><body>",
        f"<h1>美股早报</h1>",
        f'<div class="date">{_esc(rd)} · {_esc(wd)}</div>',
        _build_nav(draft, explain_terms),
    ]

    # 一、隔夜要点
    parts.append('<h2 id="highlights">一、隔夜要点</h2>')
    highlights = draft.get("highlights", [])
    if highlights:
        parts.append('<ol class="highlights">')
        for h in highlights:
            badge = _KIND_BADGE.get(h.get("kind", "fact"), "🟢事实")
            parts.append(
                f'<li><span class="badge">{badge}</span>{_esc(h["text"])}</li>'
            )
        parts.append("</ol>")
    else:
        parts.append("<p>（今晨无显著隔夜要点）</p>")

    # 二、我的持仓
    parts.append('<h2 id="holdings">二、我的持仓</h2>')
    for h in draft.get("holdings", []):
        parts.append('<div class="holding">')
        chg = (
            f'<span class="chg">昨日 {_esc(h["price_change"])}</span>'
            if h.get("price_change")
            else ""
        )
        parts.append(f'<div><span class="ticker">{_esc(h["ticker"])}</span>{chg}</div>')
        iv_row = _html_intraday(h)
        if iv_row:
            parts.append(iv_row)
        parts.append(
            f'<div class="row"><span class="label">隔夜动态：</span>'
            f'{_esc(h.get("overnight", "（暂无相关动态）"))}</div>'
        )
        if h.get("watch"):
            parts.append(
                f'<div class="row"><span class="label">需留意：</span>'
                f'{_esc(h["watch"])}</div>'
            )
        st = h.get("stance")
        if confidence_mode and stance_present(st):
            parts += _html_stance(st)
        parts += _html_sources(h.get("sources", []))
        parts.append("</div>")

    # 三、关注列表（只盯不持有）
    watchlist = draft.get("watchlist")
    if watchlist is not None:
        parts.append('<h2 id="watchlist">三、关注列表</h2>')
        active = [w for w in watchlist if (w.get("overnight") or "").strip()]
        if active:
            for w in active:
                parts.append('<div class="holding watch">')
                parts.append(f'<div><span class="ticker">{_esc(w["ticker"])}</span></div>')
                iv_row = _html_intraday(w)
                if iv_row:
                    parts.append(iv_row)
                parts.append(
                    f'<div class="row"><span class="label">隔夜动态：</span>'
                    f'{_esc(w["overnight"])}</div>'
                )
                parts += _html_sources(w.get("sources", []))
                parts.append("</div>")
        else:
            parts.append("<p>今晨关注列表无显著新闻动态。</p>")
        snap = _intraday_snapshot(watchlist)
        if snap:
            parts.append(
                f'<p class="intraday-snap"><b>开盘以来一览（全部关注）：</b>{_esc(snap)}</p>'
            )

    # 四、关注板块
    themes = draft.get("themes", [])
    if themes:
        parts.append('<h2 id="themes">四、关注板块</h2>')
        for t in themes:
            parts.append('<div class="holding theme">')
            parts.append(f'<div><span class="ticker">{_esc(t["name"])}</span></div>')
            for label, key in (
                ("近期逻辑", "logic"),
                ("催化剂/风险", "catalysts_risks"),
                ("核心标的动态", "movers"),
            ):
                if t.get(key):
                    parts.append(
                        f'<div class="row"><span class="label">{label}：</span>'
                        f'{_esc(t[key])}</div>'
                    )
            parts += _html_sources(t.get("sources", []))
            parts.append("</div>")

    # 四、财报日历
    earnings = [e for e in draft.get("earnings", []) if (e.get("summary") or "").strip()]
    if draft.get("earnings") is not None:
        parts.append('<h2 id="earnings">五、财报日历</h2>')
        if earnings:
            for e in earnings:
                parts.append('<div class="holding earnings">')
                parts.append(
                    f'<div><span class="ticker">{_esc(e["ticker"])}</span>'
                    f'<span class="chg">{_esc(e.get("form", ""))} · 备案 {_esc(e.get("filed", ""))}'
                    f' · 报告期 {_esc(e.get("period", ""))}</span></div>'
                )
                parts.append(
                    f'<div class="row"><span class="label">通俗摘要：</span>{_esc(e["summary"])}</div>'
                )
                if e.get("vs_expectations"):
                    parts.append(
                        f'<div class="row"><span class="label">关键数字 vs 预期：</span>'
                        f'{_esc(e["vs_expectations"])}</div>'
                    )
                if e.get("url"):
                    url = _esc(e["url"])
                    parts.append(
                        '<ul class="sources"><li>'
                        f'<a href="{url}" target="_blank">EDGAR 原文</a>'
                        ' <span class="vbadge v-ok">EDGAR 官方</span></li></ul>'
                    )
                parts.append("</div>")
        else:
            parts.append("<p>近 60 天无持仓公司新财报（10-Q/10-K）。</p>")

    # 五、名词解释
    glossary = draft.get("glossary", [])
    if explain_terms and glossary:
        parts.append('<h2 id="glossary">六、名词解释</h2>')
        parts.append('<dl class="glossary">')
        for g in glossary:
            parts.append(f"<dt>{_esc(g['term'])}</dt><dd>{_esc(g.get('plain', ''))}</dd>")
        parts.append("</dl>")

    parts.append(f'<div class="disclaimer">※ {_esc(DISCLAIMER)}</div>')
    parts.append("</body></html>")
    return "\n".join(parts)


# ─────────────────────────── 落盘 / 持久化 ───────────────────────────

def _record_sources(conn: sqlite3.Connection, draft: dict) -> int:
    """把草稿里的新闻源（持仓 + 板块）记入 news_cache，返回新增条数。"""
    new_count = 0
    subjects = [(h["ticker"], h.get("sources", [])) for h in draft.get("holdings", [])]
    subjects += [(w["ticker"], w.get("sources", [])) for w in draft.get("watchlist", [])]
    subjects += [(t["name"], t.get("sources", [])) for t in draft.get("themes", [])]
    for subject, sources in subjects:
        for s in sources:
            if s.get("url") or s.get("title"):
                if record_source(
                    conn,
                    subject=subject,
                    title=s.get("title", ""),
                    url=s.get("url", ""),
                    source=s.get("source"),
                    published_at=s.get("published_at"),
                ):
                    new_count += 1
    return new_count


def save_report(
    draft: dict,
    verbosity: str = "standard",
    verify: bool = True,
    explain_terms: bool = True,
    confidence_mode: bool = True,
) -> dict:
    """渲染 MD+HTML、落盘、写 DB、记缓存。返回产出路径与统计。

    防幻觉：先做结构硬约束（不过则抛 DraftValidationError 拒绝渲染），
    再（可选）回链核验来源、把结果标进报告。
    """
    # ① 结构硬约束 —— 不过直接拒绝出报告
    assert_valid(draft)
    # ③ 来源回链核验（失败降级为"未核验"标注，不阻断）
    if verify:
        verify_draft_sources(draft)

    rd = draft["report_date"]
    stamp = rd.replace("-", "")
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)

    md = render_markdown(draft, explain_terms=explain_terms, confidence_mode=confidence_mode)
    html_doc = render_html(draft, explain_terms=explain_terms, confidence_mode=confidence_mode)

    md_path = REPORTS_DIR / f"brief_{stamp}.md"
    html_path = REPORTS_DIR / f"brief_{stamp}.html"
    md_path.write_text(md, encoding="utf-8")
    html_path.write_text(html_doc, encoding="utf-8")

    with get_connection() as conn:
        conn.execute(
            "INSERT INTO reports (report_date, content_md, verbosity) VALUES (?, ?, ?)",
            (rd, md, verbosity),
        )
        new_sources = _record_sources(conn, draft)
        # 校准回路：把本份早报的持仓 stance 快照留底，供日后回头打分
        snapshot_stances(draft, conn=conn)

    return {
        "md_path": md_path,
        "html_path": html_path,
        "holdings": len(draft.get("holdings", [])),
        "watchlist": len(draft.get("watchlist", []) or []),
        "themes": len(draft.get("themes", [])),
        "new_sources": new_sources,
    }


if __name__ == "__main__":
    # 自检：用一份假草稿渲染，不写正式日期文件
    demo = {
        "report_date": date.today().isoformat(),
        "highlights": [
            {"text": "示例事实条目。", "kind": "fact"},
            {"text": "示例观点条目。", "kind": "opinion"},
        ],
        "holdings": [
            {
                "ticker": "AAPL",
                "price_change": "+1.2%",
                "overnight": "示例隔夜动态。",
                "watch": "示例需留意。",
                "sources": [
                    {"title": "示例新闻", "url": "https://example.com", "source": "Demo"}
                ],
            }
        ],
    }
    print(render_markdown(demo))
    print("\n--- HTML 长度:", len(render_html(demo)), "字符 ---")
