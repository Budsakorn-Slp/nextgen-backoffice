"""กล้อง: ช่องถ่ายรูป / วิดีโอทุกหน้า, กล้องคอมพิวเตอร์ (webcam.js), ไฟล์ที่ webcam สร้าง (JPEG / MP4 แบบ fragmented)

ส่วนที่ต้องใช้เบราว์เซอร์จริง (หน้าต่างกล้อง, เลือกกล้อง, อัดวิดีโอ, OCR จากภาพกล้อง) ทดสอบด้วยมือ — ดู docs/test-cases.md หมวด CAM
"""
import io
import json
import re
import struct
from pathlib import Path

import pytest
from PIL import Image
from sqlalchemy import select

from app.core.exceptions import ValidationError
from app.extensions import db
from app.modules.master_data.models import RepairStatus
from app.modules.repairs import media
from app.modules.repairs.models import Repair, RepairAttachment
from tests.conftest import login, make_closer, media_file, post
from tests.test_repairs import setup  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parent.parent
WEBCAM_JS = ROOT / "app" / "static" / "js" / "webcam.js"


def _box(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body) + 8) + kind + body


def webcam_mp4(duration_ms: int, timescale: int = 1000) -> bytes:
    """MP4 แบบที่ Chrome MediaRecorder สร้าง: ftyp + moov(mvhd v1) + moof + mdat + mfra (fragmented)"""
    mvhd = _box(b"mvhd", b"\x01\x00\x00\x00" + bytes(16) + struct.pack(">IQ", timescale, duration_ms) + bytes(80))
    moov = _box(b"moov", mvhd + _box(b"mvex", _box(b"trex", bytes(24))))
    moof = _box(b"moof", _box(b"mfhd", bytes(8)))
    return (_box(b"ftyp", b"isom" + bytes(4) + b"isomiso2avc1mp41") + moov + moof
            + _box(b"mdat", bytes(512)) + _box(b"mfra", _box(b"mfro", bytes(8))))


def webcam_jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (1280, 720), (240, 240, 250)).save(buf, "JPEG", quality=90)
    return buf.getvalue()


def _caps(html: str) -> list[tuple[str, str]]:
    """(name, accept) ของทุก input[type=file] ที่มี capture="environment" """
    out = []
    for tag in re.findall(r"<input[^>]*type=\"file\"[^>]*>", html):
        if 'capture="environment"' in tag:
            name = re.search(r'name="([^"]*)"', tag)
            out.append((name.group(1) if name else "", re.search(r'accept="([^"]*)"', tag).group(1)))
    return out


# ---------------------------------------------------------------- CAM-01 ช่องกล้องทุกหน้า
def test_cam_01_capture_inputs_on_every_camera_page(app, client, setup):
    login(client, "root")
    page = client.get("/repairs/new").get_data(as_text=True)
    caps = _caps(page)
    assert ("", "image/*") in caps                                  # ค้นหาด้วยรูปที่แถบด้านบน
    assert {("sticker_photos", "image/*"), ("photos", "image/*"), ("videos", "video/*")} <= set(caps)
    # ปุ่ม "เลือกไฟล์" ข้างช่องถ่ายรูปไม่มี capture (เลือกจากเครื่องได้หลายไฟล์)
    assert re.search(r'<input[^>]*name="sticker_photos"[^>]*multiple', page)

    r = post(client, "/repairs/new", {"customer_id": setup["customer"], "device_id": setup["device"],
                                      "model_id": setup["model"], "problem_description": "จอแตก", "then": "view"},
             token_page="/repairs")
    assert r.status_code == 302
    detail = client.get(r.headers["Location"]).get_data(as_text=True)
    assert {("files", "image/*"), ("files", "video/*"), ("close_files", "image/*"),
            ("close_files", "video/*")} <= set(_caps(detail))
    # webcam.js โหลดหลัง bootstrap ทุกหน้า (ใช้ bootstrap.Modal)
    for html in (page, detail, client.get("/").get_data(as_text=True)):
        assert html.index("bootstrap.bundle.min.js") < html.index("js/webcam.js")
    js = client.get("/static/js/webcam.js")
    assert js.status_code == 200 and "getUserMedia" in js.get_data(as_text=True)


def test_cam_01b_login_page_has_no_camera(client):
    assert _caps(client.get("/login").get_data(as_text=True)) == []


# ---------------------------------------------------------------- CAM-02 ข้อความในหน้าต่างกล้องแปลครบ
def test_cam_02_webcam_messages_translated():
    src = WEBCAM_JS.read_text(encoding="utf-8")
    keys = set(re.findall(r'\bt\("([^"]+)"', src))
    assert len(keys) >= 15
    catalog = json.loads((ROOT / "app" / "i18n" / "messages.json").read_text(encoding="utf-8"))
    missing = [k for k in keys if not (catalog.get(k, {}).get("en") and catalog.get(k, {}).get("zh"))]
    assert missing == []


def test_cam_02b_webcam_rules_in_script():
    """กฎที่หน้าต่างกล้องใช้ต้องตรงกับเซิร์ฟเวอร์: วิดีโอไม่เกิน 90 วินาที, MP4, ไม่อัดเสียง, มือถือใช้กล้องระบบ"""
    src = WEBCAM_JS.read_text(encoding="utf-8")
    assert re.search(r"VIDEO_SECONDS\s*=\s*(\d+)", src).group(1) == str(media.VIDEO_MAX_SECONDS)
    assert "audio: false" in src and '"video/mp4' in src
    assert "(pointer: coarse)" in src and 'input[type=file][capture]' in src


# ---------------------------------------------------------------- CAM-03 ไฟล์จาก webcam
def test_cam_03_webcam_fragmented_mp4_accepted():
    info = media.inspect(io.BytesIO(webcam_mp4(4233)), 200 * 1024 * 1024)
    assert info.content_type == "video/mp4" and info.duration_ms == 4233
    # อัดจนครบ 90 วินาที (หยุดเอง) — ยังผ่าน · เกินไปมาก → ไม่ผ่าน
    assert media.inspect(io.BytesIO(webcam_mp4(90_400)), 200 * 1024 * 1024).duration_ms == 90_400
    with pytest.raises(ValidationError):
        media.inspect(io.BytesIO(webcam_mp4(95_000)), 200 * 1024 * 1024)
    # timescale อื่น (เช่น 90000 แบบกล้องบางรุ่น)
    assert media.inspect(io.BytesIO(webcam_mp4(90000 * 5, timescale=90000)), 10**9).duration_ms == 5000


def test_cam_03b_webcam_files_through_intake_and_close(app, client, setup):
    """รูป webcam-*.jpg และวิดีโอ webcam-*.mp4 ใช้ได้ทั้งตอนรับเครื่อง ระหว่างซ่อม และปิดงาน"""
    login(client, "root")
    data = {"customer_id": setup["customer"], "device_id": setup["device"], "model_id": setup["model"],
            "problem_description": "จอแตก", "then": "view",
            "photos": (io.BytesIO(webcam_jpeg()), "webcam-20261216-101032.jpg"),
            "videos": (io.BytesIO(webcam_mp4(3195)), "webcam-20261216-101038.mp4")}
    r = post(client, "/repairs/new", data, token_page="/repairs")
    assert r.status_code == 302, r.get_data(as_text=True)[:500]
    rid = int(r.headers["Location"].rsplit("/", 1)[1])
    r = post(client, f"/repairs/{rid}/attachments", {"files": (io.BytesIO(webcam_jpeg()), "webcam-2.jpg")},
             token_page=f"/repairs/{rid}")
    assert r.status_code == 302
    with app.app_context():
        closed = db.session.execute(select(RepairStatus).where(RepairStatus.code == "CLOSED_PASS")).scalar_one().id
        version = db.session.get(Repair, rid).version
    r = post(client, f"/repairs/{rid}/status", {"status_id": closed, "closer_id": make_closer(client.application), "version": version,
                                                 "close_files": (io.BytesIO(webcam_mp4(2430)), "webcam-3.mp4")},
             token_page=f"/repairs/{rid}")
    assert r.status_code == 302
    with app.app_context():
        rows = db.session.execute(select(RepairAttachment).where(RepairAttachment.repair_id == rid)
                                  .order_by(RepairAttachment.id)).scalars().all()
        got = [(a.kind, a.stage, a.duration_ms) for a in rows]
        assert got == [("PHOTO", "INTAKE", None), ("VIDEO", "INTAKE", 3195),
                       ("PHOTO", "WORK", None), ("VIDEO", "CLOSE", 2430)]
        assert rows[0].original_name == "webcam-20261216-101032.jpg"
        assert db.session.get(Repair, rid).is_closed


def test_cam_03c_too_long_webcam_video_rejected_at_intake(app, client, setup):
    login(client, "root")
    data = {"customer_id": setup["customer"], "device_id": setup["device"], "model_id": setup["model"],
            "problem_description": "จอแตก", "then": "view",
            "videos": (io.BytesIO(webcam_mp4(120_000)), "webcam-long.mp4")}
    r = post(client, "/repairs/new", data, token_page="/repairs")
    assert r.status_code == 400 and "1 นาที 30 วินาที" in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.execute(select(Repair)).first() is None


# ---------------------------------------------------------------- CAM-04 ค้นหาด้วยรูป / OCR สติ๊กเกอร์จากกล้อง
def test_cam_04_webcam_jpeg_to_ocr_and_photo_search(app, client, setup, monkeypatch):
    from app.services import ocr
    login(client, "root")
    monkeypatch.setattr(ocr, "read_text", lambda raw: "iPhone 15 Plus 128GB Pink\nSN: FPQQ796T1G\n"
                                                            "IMEI: 490154203237518\nSOH: 87%")
    token = re.search(r'name="csrf-token" content="([^"]+)"', client.get("/repairs/new").get_data(as_text=True)).group(1)
    r = client.post("/repairs/api/ocr", data={"file": (io.BytesIO(webcam_jpeg()), "webcam-1.jpg")},
                    headers={"X-CSRFToken": token}, content_type="multipart/form-data")
    assert r.status_code == 200
    fields = r.get_json()["fields"]
    assert fields["serial_number"] == "FPQQ796T1G" and fields["battery_health"] == "87"
    r = client.post("/repairs/api/photo-search", data={"file": (io.BytesIO(webcam_jpeg()), "webcam-2.jpg")},
                    headers={"X-CSRFToken": token}, content_type="multipart/form-data")
    assert r.status_code == 200 and r.get_json()["read"]
