"""时区与"今天"的解析（纯函数，零 SDK 依赖）。

1.5.0 起周期功能移除，原 ``core/cycle.py`` 里与周期无关、仍被统计/日记/预算
等链路使用的时区工具搬到这里；``[tide].timezone`` 配置键沿用不变。
"""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo


def _resolve_tz(timezone_name: str | None):
    """时区解析：空/"auto" 用系统本地时区，否则按 IANA 名称。"""
    name = str(timezone_name or "").strip()
    if not name or name == "auto":
        return None  # None = 系统本地
    return ZoneInfo(name)


def resolve_today(timezone_name: str, now: datetime | None = None) -> date:
    tz = _resolve_tz(timezone_name)
    if tz is None:
        current = datetime.now().astimezone()  # 本地时区
    else:
        current = now.astimezone(tz) if now is not None else datetime.now(tz)
    return current.date()
