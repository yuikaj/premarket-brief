"""美股交易日判断（模块 6.2）。

算法生成 NYSE/Nasdaq 假日（不硬编码逐年表，便于长期维护）：
  · 跳过周末
  · 固定日假日：元旦、Juneteenth、独立日、圣诞 —— 落周六顺延到周五、落周日顺延到周一
  · 浮动假日：MLK 日(1月第3个周一)、总统日(2月第3个周一)、阵亡将士日(5月最后周一)、
              劳动节(9月第1个周一)、感恩节(11月第4个周四)
  · Good Friday：复活节前的周五（用 computus 算复活节）

注：半日提前收盘（如感恩节后）仍是交易日，这里不处理。
纯标准库。
"""

from __future__ import annotations

from datetime import date, timedelta

MON, TUE, WED, THU, FRI, SAT, SUN = range(7)


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """某月第 n 个 weekday（n 从 1 起）。"""
    d = date(year, month, 1)
    offset = (weekday - d.weekday()) % 7
    return d + timedelta(days=offset + (n - 1) * 7)


def _last_weekday(year: int, month: int, weekday: int) -> date:
    """某月最后一个 weekday。"""
    if month == 12:
        nxt = date(year + 1, 1, 1)
    else:
        nxt = date(year, month + 1, 1)
    last = nxt - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _easter(year: int) -> date:
    """复活节日期（匿名格里高利算法 / computus）。"""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _observed(d: date) -> date:
    """固定日假日落周末时的顺延规则：周六→前一周五，周日→后一周一。"""
    if d.weekday() == SAT:
        return d - timedelta(days=1)
    if d.weekday() == SUN:
        return d + timedelta(days=1)
    return d


def us_market_holidays(year: int) -> dict[date, str]:
    """返回该年 NYSE 休市日 -> 名称。"""
    h: dict[date, str] = {}
    h[_observed(date(year, 1, 1))] = "元旦"
    h[_nth_weekday(year, 1, MON, 3)] = "马丁·路德·金日"
    h[_nth_weekday(year, 2, MON, 3)] = "总统日"
    h[_easter(year) - timedelta(days=2)] = "耶稣受难日(Good Friday)"
    h[_last_weekday(year, 5, MON)] = "阵亡将士纪念日"
    h[_observed(date(year, 6, 19))] = "六月节(Juneteenth)"
    h[_observed(date(year, 7, 4))] = "独立日"
    h[_nth_weekday(year, 9, MON, 1)] = "劳动节"
    h[_nth_weekday(year, 11, THU, 4)] = "感恩节"
    h[_observed(date(year, 12, 25))] = "圣诞节"
    return h


def holiday_name(d: date) -> str | None:
    return us_market_holidays(d.year).get(d)


def is_trading_day(d: date) -> bool:
    return d.weekday() < SAT and d not in us_market_holidays(d.year)


def reason_not_trading(d: date) -> str | None:
    """非交易日返回原因（"周末"/假日名）；交易日返回 None。"""
    if d.weekday() >= SAT:
        return "周末"
    return us_market_holidays(d.year).get(d)


def previous_trading_day(d: date) -> date:
    p = d - timedelta(days=1)
    while not is_trading_day(p):
        p -= timedelta(days=1)
    return p


def next_trading_day(d: date) -> date:
    n = d + timedelta(days=1)
    while not is_trading_day(n):
        n += timedelta(days=1)
    return n


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1:
        d = date.fromisoformat(sys.argv[1])
        r = reason_not_trading(d)
        print(f"{d}（周{'一二三四五六日'[d.weekday()]}）：" + ("交易日 ✅" if not r else f"休市 — {r}"))
    else:
        print("2026 年美股休市日：")
        for day, name in sorted(us_market_holidays(2026).items()):
            print(f"  {day}（周{'一二三四五六日'[day.weekday()]}）  {name}")
