"""File storage abstraction

ฐานข้อมูลเก็บเฉพาะ storage_key (เช่น repairs/2026/12/<uuid>.webp) ไม่เก็บ URL
→ ย้ายจาก local ไป R2 (หรือกลับ) ได้โดยไม่ต้องแก้ข้อมูลเดิม

ใช้งาน:
    from app.services.storage import get_storage
    storage = get_storage()
    storage.save(key, data, "image/webp")
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from flask import current_app

from app.services.storage.base import Storage


def get_storage() -> Storage:
    ext = current_app.extensions
    if "storage" not in ext:
        cfg = current_app.config
        backend = (cfg.get("STORAGE_BACKEND") or "local").lower()
        if backend == "r2":
            from app.services.storage.r2 import R2Storage

            missing = [k for k in ("R2_ENDPOINT", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET") if not cfg.get(k)]
            if missing:
                raise RuntimeError(f"ตั้งค่า R2 ไม่ครบ: {', '.join(missing)}")
            ext["storage"] = R2Storage(
                endpoint=cfg["R2_ENDPOINT"],
                access_key=cfg["R2_ACCESS_KEY_ID"],
                secret_key=cfg["R2_SECRET_ACCESS_KEY"],
                bucket=cfg["R2_BUCKET"],
                presign_expires=cfg["R2_PRESIGN_EXPIRES"],
            )
        elif backend == "local":
            from app.services.storage.local import LocalStorage

            ext["storage"] = LocalStorage(cfg["LOCAL_STORAGE_PATH"])
        else:
            raise RuntimeError(f"STORAGE_BACKEND ไม่รู้จัก: {backend}")
    return ext["storage"]


def new_key(prefix: str, extension: str) -> str:
    """สร้าง key แบบสุ่ม ไม่มีข้อมูลส่วนบุคคล (IMEI/ชื่อลูกค้า) อยู่ใน key"""
    now = datetime.now(UTC)
    prefix = prefix.strip("/").replace("..", "")
    return f"{prefix}/{now:%Y}/{now:%m}/{uuid.uuid4().hex}.{extension.lstrip('.').lower()}"


__all__ = ["Storage", "get_storage", "new_key"]
