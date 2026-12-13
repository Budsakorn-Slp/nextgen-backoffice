from __future__ import annotations

import re
from abc import ABC, abstractmethod

_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-/]{0,511}$")


def validate_key(key: str) -> str:
    """กัน path traversal / key แปลก ๆ"""
    if not key or not _KEY_RE.match(key) or ".." in key or "//" in key:
        raise ValueError("invalid storage key")
    return key


class Storage(ABC):
    backend: str

    @abstractmethod
    def save(self, key: str, data: bytes, content_type: str) -> None: ...

    @abstractmethod
    def open(self, key: str) -> bytes: ...

    @abstractmethod
    def delete(self, key: str) -> None: ...

    @abstractmethod
    def exists(self, key: str) -> bool: ...
