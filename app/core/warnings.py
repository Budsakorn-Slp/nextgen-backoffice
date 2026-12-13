"""คำเตือนที่ต้องให้ผู้ใช้ยืนยันก่อนบันทึก (เช่น เบอร์ซ้ำ, IMEI ซ้ำ)

แต่ละคำเตือนมี key เฉพาะ ผู้ใช้ยืนยันได้เฉพาะคำเตือนที่ "เห็นแล้ว" เท่านั้น
ถ้าแก้ข้อมูลแล้วเกิดคำเตือนใหม่ จะต้องยืนยันใหม่
"""
from __future__ import annotations

from dataclasses import dataclass

from app.core.exceptions import ServiceError


@dataclass(frozen=True)
class Warn:
    key: str
    message: str
    url: str | None = None


class NeedsConfirmation(ServiceError):
    def __init__(self, warnings: list[Warn]):
        super().__init__("กรุณาตรวจสอบคำเตือนและยืนยันก่อนบันทึก")
        self.warnings = warnings

    @property
    def ack_value(self) -> str:
        return ",".join(w.key for w in self.warnings)


def require_ack(warnings: list[Warn], acked: set[str]) -> None:
    if any(w.key not in acked for w in warnings):
        raise NeedsConfirmation(warnings)


def parse_ack(values: list[str]) -> set[str]:
    return {k for v in values for k in v.split(",") if k}
