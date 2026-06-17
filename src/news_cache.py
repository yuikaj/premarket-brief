"""新闻去重缓存助手（模块 2.1）。

用 sha256(title|url) 作为 content_hash，跨天去重：渲染报告时把当天用到的新闻源
记入 news_cache；下次跑早报前可查 recent_for_subject，让 Claude 跳过已覆盖的旧闻。

纯标准库。
"""

from __future__ import annotations

import hashlib
import sqlite3


def news_hash(title: str, url: str) -> str:
    """对标题+URL 取 sha256，作为去重键。"""
    raw = f"{(title or '').strip()}|{(url or '').strip()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def is_seen(conn: sqlite3.Connection, title: str, url: str) -> bool:
    """该新闻是否已在缓存中（已处理过）。"""
    h = news_hash(title, url)
    row = conn.execute(
        "SELECT 1 FROM news_cache WHERE content_hash = ? LIMIT 1", (h,)
    ).fetchone()
    return row is not None


def record_source(
    conn: sqlite3.Connection,
    subject: str,
    title: str,
    url: str,
    source: str | None = None,
    published_at: str | None = None,
) -> bool:
    """记入一条新闻源（INSERT OR IGNORE，已存在则跳过）。

    返回 True 表示这是新记录，False 表示之前已见过。
    """
    h = news_hash(title, url)
    cur = conn.execute(
        """
        INSERT OR IGNORE INTO news_cache
            (content_hash, subject, title, url, source, published_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (h, subject, title, url, source, published_at),
    )
    return cur.rowcount > 0


def recent_for_subject(
    conn: sqlite3.Connection, subject: str, limit: int = 15
) -> list[sqlite3.Row]:
    """查某 ticker/theme 最近已缓存的新闻，供跑报告前参考、避免重复覆盖。"""
    return conn.execute(
        """
        SELECT title, url, source, published_at, fetched_at
        FROM news_cache
        WHERE subject = ?
        ORDER BY fetched_at DESC
        LIMIT ?
        """,
        (subject, limit),
    ).fetchall()
