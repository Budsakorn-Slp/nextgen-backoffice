"""ไฟล์แนบรูป / วิดีโอ: ตรวจวิดีโอ (ชนิด ขนาด ความยาว), ย่อรูปใหญ่, บังคับแนบตอนรับเครื่องและปิดงาน"""
import io

import pytest
from PIL import Image
from sqlalchemy import select

from app.core.exceptions import ValidationError
from app.extensions import db
from app.modules.master_data.models import RepairStatus
from app.modules.repairs import images, media
from app.modules.repairs import services as rs
from app.modules.repairs.models import Repair, RepairAttachment
from tests.conftest import login, media_file, mp4_bytes, post
from tests.test_repairs import _create, setup  # noqa: F401  (fixture)


def test_inspect_video_type_size_and_duration():
    info = media.inspect(io.BytesIO(mp4_bytes(42.5)), 10_000_000)
    assert (info.content_type, info.extension, info.duration_ms) == ("video/mp4", "mp4", 42500)
    mov = media.inspect(io.BytesIO(mp4_bytes(5, brand=b"qt  ")), 10_000_000)
    assert (mov.content_type, mov.extension) == ("video/quicktime", "mov")
    assert media.inspect(io.BytesIO(mp4_bytes(90.3)), 10_000_000).duration_ms == 90300  # เผื่อเศษจากกล้อง
    with pytest.raises(ValidationError, match="ยาวเกิน 1 นาที 30 วินาที"):
        media.inspect(io.BytesIO(mp4_bytes(91.5)), 10_000_000)
    with pytest.raises(ValidationError, match="ใหญ่เกิน"):
        media.inspect(io.BytesIO(mp4_bytes(5, mdat=2000)), 1000)
    with pytest.raises(ValidationError, match="MP4 / MOV"):
        media.inspect(io.BytesIO(b"\x1aE\xdf\xa3" + bytes(40)), 10_000_000)  # WebM
    with pytest.raises(ValidationError, match="อ่านความยาว"):
        media.inspect(io.BytesIO(mp4_bytes(5)[:40]), 10_000_000)  # ไม่มี moov


def test_big_photo_is_resized_under_6mb(monkeypatch):
    monkeypatch.setattr(images, "STORED_MAX_BYTES", 20_000)
    buf = io.BytesIO()
    Image.effect_noise((1600, 1200), 90).convert("RGB").save(buf, "PNG")
    out = images.process(buf.getvalue())
    assert len(out.data) <= 20_000 and out.width < 1600


def test_video_saved_with_stage_and_duration(ctx, setup):
    r = _create(setup)
    rs.add_attachments(r.id, [("clip.mp4", mp4_bytes(12)), ("p.png", media_file()[0].getvalue())], setup["user"],
                       stage="CLOSE")
    vids = [a for a in rs.attachments(r.id) if a.is_video]
    assert len(vids) == 1 and vids[0].duration_ms == 12000 and vids[0].stage == "CLOSE"
    assert vids[0].content_type == "video/mp4" and vids[0].thumb_key is None
    assert rs.media_count(r.id, "CLOSE") == 2 and rs.media_count(r.id, "INTAKE") == 0
    with pytest.raises(ValidationError, match="ยาวเกิน 1 นาที 30 วินาที"):
        rs.add_attachments(r.id, [("long.mp4", mp4_bytes(120))], setup["user"])
    assert len(rs.attachments(r.id)) == 2  # ไฟล์ผิด → ไม่บันทึกเลย


def test_video_only_intake_and_close_needs_media(app, client, setup):
    login(client, "root")
    with app.app_context():
        closed = db.session.execute(select(RepairStatus).where(RepairStatus.code == "CLOSED_PASS")).scalar_one().id
    data = {"customer_id": setup["customer"], "device_id": setup["device"], "model_id": setup["model"],
            "problem_description": "จอแตก", "then": "view"}
    r = post(client, "/repairs/new", {**data, "videos": (io.BytesIO(mp4_bytes(20)), "in.mp4")}, token_page="/repairs")
    assert r.status_code == 302, r.get_data(as_text=True)[:400]
    rid = int(r.headers["Location"].rsplit("/", 1)[1])
    with app.app_context():
        att = db.session.execute(select(RepairAttachment).where(RepairAttachment.repair_id == rid)).scalar_one()
        assert att.kind == "VIDEO" and att.stage == "INTAKE"
    html = client.get(f"/repairs/{rid}").get_data(as_text=True)
    assert "<video" in html and "close_files" in html
    video = client.get(f"/repairs/{rid}/attachments/{att.id}")
    assert video.status_code == 200 and video.mimetype == "video/mp4" and video.accept_ranges == "bytes"

    # ปิดงานไม่แนบไฟล์ → ไม่ผ่าน · แนบวิดีโอ → ปิดได้
    post(client, f"/repairs/{rid}/status", {"status_id": closed, "version": 1}, token_page=f"/repairs/{rid}")
    with app.app_context():
        assert not db.session.get(Repair, rid).is_closed
    r = post(client, f"/repairs/{rid}/status", {"status_id": closed, "version": 1,
                                                 "close_files": (io.BytesIO(mp4_bytes(8)), "done.mp4")},
             token_page=f"/repairs/{rid}")
    assert r.status_code == 302
    with app.app_context():
        assert db.session.get(Repair, rid).is_closed and rs.media_count(rid, "CLOSE") == 1


def test_detail_page_saves_ticked_faults_and_estimate(app, client, setup):
    """ติ๊กอาการ + ราคาประเมิน จากหน้ารายละเอียด: ข้อมูลอื่นของงานไม่เปลี่ยน"""
    from app.modules.master_data.models import FaultType
    with app.app_context():
        r = _create(setup, problem="จอแตก", accessories="สายชาร์จ")
        rid, fid = r.id, db.session.execute(select(FaultType.id).limit(1)).scalar_one()
    login(client, "root")
    page = client.get(f"/repairs/{rid}").get_data(as_text=True)
    assert 'id="panel-status"' in page and 'id="panel-close"' in page and 'style="' not in page
    r = post(client, f"/repairs/{rid}/items", {"version": 1, "fault_ids": [str(fid)], "estimated_price": "1,250"},
             token_page=f"/repairs/{rid}")
    assert r.status_code == 302
    with app.app_context():
        job = db.session.get(Repair, rid)
        assert [i.fault_type_id for i in job.items] == [fid] and str(job.estimated_price) == "1250.00"
        assert job.accessories == "สายชาร์จ" and job.problem_description == "จอแตก" and job.version == 2


def test_sticker_photo_alone_is_accepted(app, client, setup):
    """รูป / วิดีโอตอนรับเครื่องไม่บังคับ — แนบแค่รูปสติ๊กเกอร์ก็บันทึกได้ (เก็บเป็น STICKER อย่างเดียว)"""
    login(client, "root")
    data = {"customer_id": setup["customer"], "device_id": setup["device"], "model_id": setup["model"],
            "problem_description": "จอแตก", "then": "view"}
    r = post(client, "/repairs/new", {**data, "sticker_photos": media_file("sticker.png")}, token_page="/repairs")
    assert r.status_code == 302, r.get_data(as_text=True)[:500]
    with app.app_context():
        kinds = [a.kind for a in db.session.execute(select(RepairAttachment)).scalars()]
        assert kinds == ["STICKER"]
    page = client.get("/repairs/new").get_data(as_text=True)
    assert page.index('id="sticker-box"') < page.index('id="condition-grid"') < page.index('id="intake-media"')


def test_intake_choose_file_accepts_video_in_photos_field(app, client, setup):
    """ปุ่ม "เลือกไฟล์" ช่องเดียว รับได้ทั้งรูปและวิดีโอ"""
    login(client, "root")
    data = {"customer_id": setup["customer"], "device_id": setup["device"], "model_id": setup["model"],
            "problem_description": "จอแตก", "then": "view"}
    r = post(client, "/repairs/new", {**data, "photos": (io.BytesIO(mp4_bytes(10)), "clip.mov")}, token_page="/repairs")
    assert r.status_code == 302
    rid = int(r.headers["Location"].rsplit("/", 1)[1])
    with app.app_context():
        assert [a.kind for a in rs.attachments(rid)] == ["VIDEO"]
