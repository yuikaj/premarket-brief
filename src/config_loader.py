"""读取并校验 config/watchlist.json。

Phase 1：以 dataclass 承载 PRD 模块一的数据模型（holdings / themes / settings），
做基本字段校验，给出清晰的错误信息。纯标准库，无三方依赖。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
WATCHLIST_PATH = PROJECT_ROOT / "config" / "watchlist.json"
EXAMPLE_PATH = PROJECT_ROOT / "config" / "watchlist.example.json"

VALID_VERBOSITY = {"concise", "standard", "detailed"}
VALID_DELIVERY = {"file", "email"}


class ConfigError(Exception):
    """配置文件缺失或字段非法。"""


@dataclass
class Holding:
    ticker: str
    shares: float | None = None
    cost_basis: float | None = None
    notes: str | None = None


@dataclass
class WatchItem:
    """关注列表里的单只票（只盯不持有，做轻量隔夜扫描，不给倾向/信心、不进校准）。"""
    ticker: str
    notes: str | None = None


@dataclass
class Theme:
    name: str
    keywords: list[str] = field(default_factory=list)
    watch_tickers: list[str] = field(default_factory=list)


@dataclass
class Settings:
    brief_time: str = "07:30 ET"
    verbosity: str = "standard"
    explain_terms: bool = True
    delivery: str = "file"
    email: str | None = None
    confidence_mode: bool = True


@dataclass
class Watchlist:
    holdings: list[Holding] = field(default_factory=list)
    watchlist: list[WatchItem] = field(default_factory=list)
    themes: list[Theme] = field(default_factory=list)
    settings: Settings = field(default_factory=Settings)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ConfigError(message)


def _parse_settings(raw: dict) -> Settings:
    s = Settings(
        brief_time=raw.get("brief_time", "07:30 ET"),
        verbosity=raw.get("verbosity", "standard"),
        explain_terms=bool(raw.get("explain_terms", True)),
        delivery=raw.get("delivery", "file"),
        email=raw.get("email"),
        confidence_mode=bool(raw.get("confidence_mode", True)),
    )
    _require(
        s.verbosity in VALID_VERBOSITY,
        f"settings.verbosity 非法：{s.verbosity!r}，须为 {sorted(VALID_VERBOSITY)}",
    )
    _require(
        s.delivery in VALID_DELIVERY,
        f"settings.delivery 非法：{s.delivery!r}，须为 {sorted(VALID_DELIVERY)}",
    )
    if s.delivery == "email":
        _require(bool(s.email), "delivery=email 时 settings.email 不可为空")
    return s


def load_watchlist(path: Path = WATCHLIST_PATH) -> Watchlist:
    """读取并校验 watchlist 配置，返回 Watchlist。

    若 config/watchlist.json 不存在，提示用户从 example 复制。
    """
    if not path.exists():
        raise ConfigError(
            f"未找到配置文件：{path}\n"
            f"请复制模板：cp {EXAMPLE_PATH} {path}\n"
            "（真实 watchlist.json 含持仓隐私，已被 .gitignore 排除）"
        )

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ConfigError(f"配置文件 JSON 解析失败：{e}") from e

    _require(isinstance(raw, dict), "配置文件根节点须为对象 {}")

    holdings: list[Holding] = []
    for i, h in enumerate(raw.get("holdings", [])):
        _require("ticker" in h and h["ticker"], f"holdings[{i}] 缺少 ticker")
        holdings.append(
            Holding(
                ticker=str(h["ticker"]).upper(),
                shares=h.get("shares"),
                cost_basis=h.get("cost_basis"),
                notes=h.get("notes"),
            )
        )

    watchlist: list[WatchItem] = []
    seen_watch: set[str] = set()
    for i, w in enumerate(raw.get("watchlist", [])):
        _require("ticker" in w and w["ticker"], f"watchlist[{i}] 缺少 ticker")
        tk = str(w["ticker"]).upper()
        if tk in seen_watch:
            continue  # 去重：同一只票在关注列表里只留一条
        seen_watch.add(tk)
        watchlist.append(WatchItem(ticker=tk, notes=w.get("notes")))

    themes: list[Theme] = []
    for i, t in enumerate(raw.get("themes", [])):
        _require("name" in t and t["name"], f"themes[{i}] 缺少 name")
        themes.append(
            Theme(
                name=str(t["name"]),
                keywords=list(t.get("keywords", [])),
                watch_tickers=[str(x).upper() for x in t.get("watch_tickers", [])],
            )
        )

    settings = _parse_settings(raw.get("settings", {}))

    return Watchlist(
        holdings=holdings, watchlist=watchlist, themes=themes, settings=settings
    )


if __name__ == "__main__":
    wl = load_watchlist()
    print(f"✅ 持仓 {len(wl.holdings)} 只，关注 {len(wl.watchlist)} 只，板块 {len(wl.themes)} 个")
    print(f"   持仓：{', '.join(h.ticker for h in wl.holdings)}")
    print(f"   关注：{', '.join(w.ticker for w in wl.watchlist)}")
    print(f"   板块：{', '.join(t.name for t in wl.themes)}")
    print(f"   交付：{wl.settings.delivery} | 详略：{wl.settings.verbosity}")
