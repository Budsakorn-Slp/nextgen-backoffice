"""ดึงข้อมูลจากลิงก์ Google Sheet ที่แชร์ไว้ (ทุกคนที่มีลิงก์ดูได้ หรือ เผยแพร่ทางเว็บ) เป็นข้อความ CSV

- รับเฉพาะลิงก์ docs.google.com/spreadsheets — ระบบสร้าง URL export เอง ไม่เปิด URL ที่ผู้ใช้ส่งมาตรง ๆ
- ตาม redirect ได้เฉพาะโดเมนของ Google ที่ใช้ส่งไฟล์ ถ้าถูกพาไปหน้าล็อกอิน = ชีตยังไม่ได้แชร์
"""
from __future__ import annotations

import re
import urllib.error
import urllib.request
from urllib.parse import parse_qs, urlparse

from app.core.exceptions import ServiceError

MAX_BYTES = 2 * 1024 * 1024
TIMEOUT = 15
_ID = re.compile(r"^/spreadsheets/d/([A-Za-z0-9_-]{20,})")
_PUB = re.compile(r"^/spreadsheets/d/e/([A-Za-z0-9_-]{20,})")
_GID = re.compile(r"gid=(\d+)")
NOT_SHARED = ("เปิดชีตไม่ได้ — ตั้งค่าแชร์ของชีตเป็น \"ทุกคนที่มีลิงก์\" (ผู้มีสิทธิ์อ่าน) ก่อน "
              "หรือดาวน์โหลดชีตเป็น Excel แล้วอัปโหลดไฟล์แทน")


def export_url(link: str) -> str:
    """ลิงก์ที่ผู้ใช้คัดลอกจากแถบที่อยู่ / ปุ่มแชร์ → URL ดาวน์โหลด CSV ของแท็บนั้น"""
    u = urlparse((link or "").strip())
    if u.scheme != "https" or u.hostname != "docs.google.com":
        raise ServiceError("ลิงก์ต้องเป็น Google Sheet (https://docs.google.com/spreadsheets/...)", field="sheet_url")
    m = _GID.search(u.query) or _GID.search(u.fragment)
    gid = f"&gid={m.group(1)}" if m else ""
    pub = _PUB.match(u.path)
    if pub:
        return f"https://docs.google.com/spreadsheets/d/e/{pub.group(1)}/pub?output=csv{gid}"
    sid = _ID.match(u.path)
    if not sid:
        raise ServiceError("ลิงก์ต้องเป็น Google Sheet (https://docs.google.com/spreadsheets/...)", field="sheet_url")
    return f"https://docs.google.com/spreadsheets/d/{sid.group(1)}/export?format=csv{gid}"


def _google_host(host: str | None) -> bool:
    host = (host or "").lower()
    return host == "docs.google.com" or host.endswith(".googleusercontent.com")


class _OnlyGoogle(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _google_host(urlparse(newurl).hostname):
            raise ServiceError(NOT_SHARED, field="sheet_url")  # เช่น ถูกพาไปหน้าล็อกอิน accounts.google.com
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download(url: str) -> tuple[str, bytes]:
    opener = urllib.request.build_opener(_OnlyGoogle)
    req = urllib.request.Request(url, headers={"User-Agent": "repair-backoffice/1.0"})
    with opener.open(req, timeout=TIMEOUT) as resp:  # noqa: S310 — URL สร้างเองจากรูปแบบที่ตรวจแล้ว
        body = resp.read(MAX_BYTES + 1)
        return resp.headers.get("Content-Type", ""), body


def fetch(link: str) -> str:
    url = export_url(link)
    try:
        ctype, body = _download(url)
    except ServiceError:
        raise
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 404):
            raise ServiceError(NOT_SHARED, field="sheet_url") from None
        raise ServiceError("ดึงข้อมูลจาก Google Sheet ไม่สำเร็จ ลองใหม่อีกครั้ง", field="sheet_url") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise ServiceError("ดึงข้อมูลจาก Google Sheet ไม่สำเร็จ ลองใหม่อีกครั้ง", field="sheet_url") from None
    if len(body) > MAX_BYTES:
        raise ServiceError("ชีตมีข้อมูลมากเกินไป — แบ่งเป็นหลายชุด", field="sheet_url")
    if "text/html" in ctype.lower():
        raise ServiceError(NOT_SHARED, field="sheet_url")
    return body.decode("utf-8-sig", errors="replace")
