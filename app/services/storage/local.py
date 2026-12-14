"""เก็บไฟล์ในดิสก์ของเซิร์ฟเวอร์ (นอก static) — ส่งไฟล์ผ่าน route ที่ตรวจสิทธิ์เท่านั้น"""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from app.services.storage.base import Storage, validate_key


class LocalStorage(Storage):
    backend = "local"

    def __init__(self, root: str):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def path_for(self, key: str) -> Path:
        path = (self.root / validate_key(key)).resolve()
        if self.root not in path.parents:
            raise ValueError("invalid storage key")
        return path

    def save(self, key: str, data: bytes, content_type: str) -> None:
        path = self.path_for(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        # เขียนไฟล์ชั่วคราวก่อนแล้วค่อย rename — ไม่มีไฟล์ครึ่ง ๆ กลาง ๆ
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".upload-")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def save_stream(self, key: str, stream, content_type: str) -> None:
        path = self.path_for(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".upload-")
        try:
            stream.seek(0)
            with os.fdopen(fd, "wb") as f:
                shutil.copyfileobj(stream, f, 1024 * 1024)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def open(self, key: str) -> bytes:
        return self.path_for(key).read_bytes()

    def delete(self, key: str) -> None:
        self.path_for(key).unlink(missing_ok=True)

    def exists(self, key: str) -> bool:
        return self.path_for(key).is_file()
