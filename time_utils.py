"""Consistent Asia/Kolkata (IST) timestamp utilities.

All server-side timestamps are stored as ISO-8601 strings in UTC+05:30 or UTC
consistently without trusting client-supplied dates/times.
"""

from datetime import date, datetime, timedelta, timezone
from typing import Optional

try:
    from zoneinfo import ZoneInfo

    IST = ZoneInfo("Asia/Kolkata")
except Exception:
    # Windows Python without tzdata package falls back safely to fixed UTC+05:30 (IST has no DST).
    IST = timezone(timedelta(hours=5, minutes=30), name="IST")


def now_ist() -> datetime:
    """Return current timezone-aware datetime in Asia/Kolkata."""
    return datetime.now(IST)


def today_ist() -> date:
    """Return today's date in Asia/Kolkata."""
    return now_ist().date()


def now_ist_iso() -> str:
    """Return current server-side timestamp as 'YYYY-MM-DD HH:MM:SS' in IST."""
    return now_ist().strftime("%Y-%m-%d %H:%M:%S")


def parse_deadline_ist(deadline_date: str, deadline_time: Optional[str] = None) -> Optional[datetime]:
    """Parse date + optional HH:MM into a timezone-aware Asia/Kolkata datetime."""
    raw_date = (deadline_date or "").strip()
    if not raw_date:
        return None
    raw_time = (deadline_time or "23:59").strip() or "23:59"
    if len(raw_time) == 5:
        raw_time = f"{raw_time}:59"
    try:
        dt = datetime.strptime(f"{raw_date} {raw_time[:8]}", "%Y-%m-%d %H:%M:%S")
        return dt.replace(tzinfo=IST)
    except ValueError:
        return None


def parse_stored_ist(value: Optional[str]) -> Optional[datetime]:
    """Parse a stored 'YYYY-MM-DD HH:MM:SS' or ISO string as IST datetime."""
    if not value:
        return None
    cleaned = str(value).strip().replace("T", " ")
    # Strip trailing timezone offset if present
    if "+" in cleaned[10:]:
        cleaned = cleaned.split("+", 1)[0].strip()
    elif cleaned.endswith("Z"):
        cleaned = cleaned[:-1].strip()
        try:
            dt = datetime.fromisoformat(cleaned)
            return dt.replace(tzinfo=timezone.utc).astimezone(IST)
        except ValueError:
            pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(cleaned[:19], fmt)
            return dt.replace(tzinfo=IST)
        except ValueError:
            continue
    return None


def format_ist_display(value: Optional[str]) -> str:
    """Format a stored timestamp for readable display with IST label."""
    dt = parse_stored_ist(value)
    if dt is None:
        return str(value or "—")
    return dt.strftime("%d %b %Y, %I:%M %p IST")


def is_past_deadline(deadline_date: str, deadline_time: Optional[str] = None, reference: Optional[datetime] = None) -> bool:
    """Return True if reference time (default server now IST) is after the deadline."""
    dl = parse_deadline_ist(deadline_date, deadline_time)
    if dl is None:
        return False
    ref = reference or now_ist()
    return ref > dl


def time_remaining_label(deadline_date: str, deadline_time: Optional[str] = None) -> str:
    """Human-friendly countdown label relative to server IST time."""
    dl = parse_deadline_ist(deadline_date, deadline_time)
    if dl is None:
        return ""
    diff = dl - now_ist()
    total_sec = int(diff.total_seconds())
    if total_sec < 0:
        overdue_sec = abs(total_sec)
        days = overdue_sec // 86400
        hours = (overdue_sec % 86400) // 3600
        if days > 0:
            return f"{days}d {hours}h overdue"
        if hours > 0:
            return f"{hours}h overdue"
        mins = max(1, (overdue_sec % 3600) // 60)
        return f"{mins}m overdue"
    days = total_sec // 86400
    hours = (total_sec % 86400) // 3600
    if days > 0:
        return f"{days}d {hours}h left"
    if hours > 0:
        mins = (total_sec % 3600) // 60
        return f"{hours}h {mins}m left"
    mins = max(1, total_sec // 60)
    return f"{mins}m left"
