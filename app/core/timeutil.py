"""เวลา: เก็บ UTC ในฐานข้อมูล แสดงผลเป็นเวลาไทยและปี พ.ศ."""
from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

BE_OFFSET = 543
_DEFAULT_TZ = "Asia/Bangkok"


def utcnow() -> datetime:
    """เวลา UTC แบบ naive สำหรับบันทึกลง MySQL DATETIME"""
    return datetime.now(UTC).replace(tzinfo=None)


def to_local(dt: datetime | None, tz_name: str = _DEFAULT_TZ) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(ZoneInfo(tz_name))


def format_thai_date(value: date | datetime | None, tz_name: str = _DEFAULT_TZ) -> str:
    """13/12/2569"""
    if value is None:
        return "-"
    if isinstance(value, datetime):
        value = to_local(value, tz_name)
    return f"{value.day:02d}/{value.month:02d}/{value.year + BE_OFFSET}"


def format_thai_datetime(value: datetime | None, tz_name: str = _DEFAULT_TZ, seconds: bool = False) -> str:
    """13/12/2569 14:27"""
    if value is None:
        return "-"
    local = to_local(value, tz_name)
    time_part = local.strftime("%H:%M:%S" if seconds else "%H:%M")
    return f"{format_thai_date(local, tz_name)} {time_part}"


def parse_thai_date(text: str | None) -> date | None:
    """รับ dd/mm/yyyy (พ.ศ.) หรือ yyyy-mm-dd (ค.ศ. จาก <input type=date>) → date (ค.ศ.)

    คืน None ถ้าว่าง; ยก ValueError ถ้ารูปแบบผิด
    """
    if not text or not text.strip():
        return None
    text = text.strip()
    if "-" in text:
        return date.fromisoformat(text)
    day, month, year = (int(p) for p in text.split("/"))
    if year > 2400:  # ปี พ.ศ.
        year -= BE_OFFSET
    return date(year, month, day)
