"""Time on screen.

Inside the module everything is seconds from the start of the breach, as the data contract
requires. A person needs a wall clock, so a plan that knows when the breach happened also
carries the local time. Without a breach time the offset form is shown and never a fake clock.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo


def _missing(seconds) -> bool:
    """A time can arrive as None or, from a table, as NaN. Both mean "no limit"."""
    return seconds is None or (isinstance(seconds, float) and math.isnan(seconds))


def format_offset(seconds: float | None) -> str:
    """"T+1:49", the time since the breach."""
    if _missing(seconds):
        return "no limit"
    sign = "-" if seconds < 0 else "+"
    total = int(round(abs(float(seconds))))
    return f"T{sign}{total // 3600}:{(total % 3600) // 60:02d}"


def parse_breach_time(value: str) -> datetime:
    """Breach time as an ISO 8601 string. A naive string is read as UTC."""
    dt = datetime.fromisoformat(value)
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def local_time(breach_time: str | datetime, seconds: float, tz: str) -> datetime:
    """The wall clock of a deadline in the time zone of the dam."""
    start = parse_breach_time(breach_time) if isinstance(breach_time, str) else breach_time
    return (start + timedelta(seconds=float(seconds))).astimezone(ZoneInfo(tz))


def format_local(breach_time: str | datetime, seconds: float | None, tz: str) -> str:
    """"06.06 13:14" in the time zone of the dam."""
    if _missing(seconds):
        return "no limit"
    return local_time(breach_time, seconds, tz).strftime("%d.%m %H:%M")
