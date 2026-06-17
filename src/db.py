"""SQLite schema 初始化与连接助手。

Phase 1：仅建表，不写业务逻辑。三张表对齐 PRD Phase 1：
  - reports      历史报告留存（模块 5.3）
  - news_cache   新闻去重缓存（模块 2.1，按 content_hash 去重）
  - watchlist    预留迁移用；MVP 阶段以 config/watchlist.json 为唯一权威数据源，
                 此表先建不写（PRD 第 104 行：起步用 json，跑通后再迁 SQLite）

纯标准库（sqlite3），无三方依赖。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

# 项目根目录 = 本文件的上一级
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = PROJECT_ROOT / "data" / "brief.db"

SCHEMA = """
-- 历史报告留存（模块 5.3）
CREATE TABLE IF NOT EXISTS reports (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    report_date TEXT    NOT NULL,            -- YYYY-MM-DD（交易日）
    content_md  TEXT    NOT NULL,            -- 报告 Markdown 全文
    verbosity   TEXT,                        -- concise / standard / detailed
    created_at  TEXT    NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_reports_date ON reports(report_date);

-- 新闻去重缓存（模块 2.1）：content_hash 来自标题/URL，避免跨天重复
CREATE TABLE IF NOT EXISTS news_cache (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    content_hash  TEXT    NOT NULL UNIQUE,   -- sha256(title|url)
    subject       TEXT,                      -- 关联的 ticker 或 theme 名
    title         TEXT,
    url           TEXT,
    source        TEXT,
    published_at  TEXT,                      -- 新闻发布时间（源提供）
    fetched_at    TEXT    NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_news_subject ON news_cache(subject);

-- watchlist 预留迁移表（MVP 不写入，权威数据源为 config/watchlist.json）
CREATE TABLE IF NOT EXISTS watchlist (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT    NOT NULL,            -- 'holding' / 'theme' / 'setting'
    payload     TEXT    NOT NULL,            -- JSON 原文
    updated_at  TEXT    NOT NULL DEFAULT (datetime('now'))
);

-- 校准回路（Phase 7）：每份早报的持仓 stance 自动快照进来，
-- 过段时间回头按实际走势打分（对/错/平），统计各信心档命中率。
-- 让系统"越用越准"：判断是否扎实，靠历史命中率说话，而非自我感觉。
CREATE TABLE IF NOT EXISTS calibration (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    report_date  TEXT    NOT NULL,           -- 做出该判断的交易日
    ticker       TEXT    NOT NULL,
    direction    TEXT    NOT NULL,           -- 偏多 / 偏空 / 中性观望
    confidence   TEXT    NOT NULL,           -- 高 / 中 / 低
    basis        TEXT,                        -- 当时依据（快照留底，便于复盘）
    counter      TEXT,                        -- 当时反方
    outcome      TEXT,                        -- NULL=未评 / 对 / 错 / 平
    move         TEXT,                        -- 评估时观察到的价格变动（可带来源）
    note         TEXT,                        -- 打分备注
    scored_date  TEXT,                        -- 打分日期
    created_at   TEXT    NOT NULL DEFAULT (datetime('now')),
    UNIQUE(report_date, ticker)
);
CREATE INDEX IF NOT EXISTS idx_calib_outcome ON calibration(outcome);
"""


def get_connection(db_path: Path = DB_PATH) -> sqlite3.Connection:
    """返回到 SQLite 的连接，行可按列名访问。"""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: Path = DB_PATH) -> Path:
    """建表（幂等）。返回数据库路径。"""
    with get_connection(db_path) as conn:
        conn.executescript(SCHEMA)
    return db_path


if __name__ == "__main__":
    path = init_db()
    print(f"✅ 已初始化数据库：{path}")
