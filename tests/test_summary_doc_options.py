"""ใบสรุปรายการซ่อม: เลือกหัวเอกสาร (รับ / ส่งเครื่อง / ตั้งเอง) · เปิดปิดราคา · แนบรูปเครื่อง
ใบตรวจรับเครื่อง: สร้างลิงก์เลือกอายุ 1 / 3 / 7 / 30 วัน"""
import csv
import io
from datetime import timedelta

from sqlalchemy import update

from app.core.timeutil import utcnow
from app.extensions import db
from app.modules.repairs import intake_report as ir
from app.modules.repairs.filters import local_today
from app.modules.repairs.models import Repair, ShareLink
from tests.conftest import login
from tests.test_dashboard import jobs  # noqa: F401  (fixture)
from tests.test_intake_report import PAGE, _photo
from tests.test_round4 import post, two  # noqa: F401


def _base():
    start = local_today().replace(day=1).replace(year=local_today().year - 1).isoformat()
    return f"/repairs/summary?date_from={start}&date_to={local_today().isoformat()}"


def _sheet(html):
    return html[html.index('<article class="doc-sheet"'):html.index("</article>")]


def test_doc_type_title_and_signers(client, jobs, super_admin):  # noqa: F811
    login(client, "root")
    page = client.get(_base()).get_data(as_text=True)
    assert 'name="doc_type"' in page and 'name="shots"' in page and 'value="price"' in page
    sheet = _sheet(client.get(_base() + "&doc_type=receive").get_data(as_text=True))
    assert "เอกสารรับเครื่อง" in sheet and "Device Receiving Note" in sheet and "ผู้ส่งเครื่อง (ลูกค้า)" in sheet
    assert "ใบสรุปรายการซ่อม" not in sheet
    deliver = client.get(_base().replace("/summary?", "/summary/print?") + "&doc_type=deliver").get_data(as_text=True)
    assert "<title>เอกสารส่งเครื่อง" in deliver and "ผู้รับเครื่อง (ลูกค้า)" in deliver
    custom = client.get(_base() + "&doc_type=custom&custom_title=ใบส่งคืน  <b>").get_data(as_text=True)
    assert 'name="custom_title"' in custom and "ใบส่งคืน &lt;b&gt;" in _sheet(custom)
    blank = _sheet(client.get(_base() + "&doc_type=custom").get_data(as_text=True))
    assert "ใบสรุปรายการซ่อม" in blank  # ตั้งเองแต่เว้นว่าง = ชื่อเดิม
    bogus = _sheet(client.get(_base() + "&doc_type=xx").get_data(as_text=True))
    assert "ใบสรุปรายการซ่อม" in bogus
    r = client.get(_base().replace("/summary?", "/summary.csv?") + "&doc_type=receive")
    assert list(csv.reader(io.StringIO(r.data.decode("utf-8").lstrip("\ufeff"))))[0][0] == "เอกสารรับเครื่อง"
    x = client.get(_base().replace("/summary?", "/summary.xlsx?") + "&doc_type=deliver")
    import zipfile
    with zipfile.ZipFile(io.BytesIO(x.data)) as z:
        sheet = z.read("xl/worksheets/sheet1.xml").decode("utf-8")
    assert "เอกสารส่งเครื่อง" in sheet and "DEVICE DELIVERY NOTE" in sheet


def test_price_toggle_hides_prices_and_totals(client, jobs, super_admin):  # noqa: F811
    from decimal import Decimal
    ids = jobs["ids"]
    with client.application.app_context():
        db.session.execute(update(Repair).where(Repair.id == ids[4]).values(actual_price=Decimal("1070")))
        db.session.commit()
    login(client, "root")
    on = _sheet(client.get(_base()).get_data(as_text=True))
    assert "ราคา (บาท)" in on and "1,070.00" in on and "จำนวนเงินรวมทั้งสิ้น" in on
    off_url = _base() + "&cols_set=1&cols=sn&cols=detail&cols=result"
    off = _sheet(client.get(off_url).get_data(as_text=True))
    assert "ราคา (บาท)" not in off and "1,070.00" not in off and "จำนวนเงิน" not in off and "SN-DASH-4" in off
    rows = list(csv.reader(io.StringIO(client.get(off_url.replace("/summary?", "/summary.csv?")).data.decode("utf-8").lstrip("\ufeff"))))
    head = next(x for x in rows if x and x[0] == "ลำดับ")
    assert "ราคา (บาท)" not in head and not any("จำนวนเงิน" in " ".join(x) for x in rows)
    x = client.get(off_url.replace("/summary?", "/summary.xlsx?") + "&note=ส่งคืนครบ")
    import zipfile
    with zipfile.ZipFile(io.BytesIO(x.data)) as z:
        sheet = z.read("xl/worksheets/sheet1.xml").decode("utf-8")
    assert x.status_code == 200 and "1070" not in sheet and "บาทถ้วน" not in sheet and "ส่งคืนครบ" in sheet


def test_photos_attached_to_document(client, jobs, super_admin):  # noqa: F811
    ids = jobs["ids"]
    base = _base() + "&status=all"
    with client.application.app_context():
        shots = [_photo(ids[0], super_admin, "INTAKE") for _ in range(7)]  # งานที่ยังเปิด (ปิดแล้วแนบรูปไม่ได้)
        closing = _photo(ids[0], super_admin, "CLOSE")
    login(client, "root")
    none = _sheet(client.get(base + "&shots=none").get_data(as_text=True))
    assert "attachments/" not in none
    receive = client.get(base + "&doc_type=receive").get_data(as_text=True)  # เอกสารรับเครื่อง: แนบเมื่อเลือกเท่านั้น
    assert "attachments/" not in receive.split("<article")[1]
    receive = client.get(base + "&doc_type=receive&photos=intake").get_data(as_text=True)
    assert receive.split("<article")[1].count('<img src="/repairs/') == 6
    intake = _sheet(client.get(base + "&photos=intake").get_data(as_text=True))
    assert intake.count("<img src=\"/repairs/") == 6  # เครื่องละไม่เกิน 6 รูป
    assert f"attachments/{shots[0]}" in intake and f"attachments/{closing}" not in intake
    close = _sheet(client.get(base + "&photos=close").get_data(as_text=True))
    assert f"attachments/{closing}" in close and f"attachments/{shots[0]}" not in close
    printed = client.get(base.replace("/summary?", "/summary/print?") + "&photos=close").get_data(as_text=True)
    assert f"attachments/{closing}" in printed and 'style="' not in printed


def test_link_lifetime_choice(app, client, two):  # noqa: F811
    login(client, "root")
    ids = two["jobs"][:1]
    page = client.get(f"{PAGE}/preview?ids={ids[0]}").get_data(as_text=True)
    assert 'id="link-modal"' in page and "สร้างลิงก์ส่งบริษัท" not in page
    assert all(f'name="days" form="link-form" value="{d}"' in page for d in (1, 3, 7, 30))
    post(client, f"{PAGE}/link", {"ids": ids, "days": "3"})
    with app.app_context():
        link = db.session.query(ShareLink).one()
        left = link.expires_at - utcnow()
        assert timedelta(days=2, hours=23) < left <= timedelta(days=3)
    post(client, f"{PAGE}/link", {"ids": ids, "days": "1"})  # ชุดเดิม = ลิงก์เดิม อายุนับใหม่ตามที่เลือก
    with app.app_context():
        link = db.session.query(ShareLink).one()
        assert link.expires_at - utcnow() <= timedelta(days=1)
    r = post(client, f"{PAGE}/link", {"ids": ids, "days": "5"})
    assert r.status_code == 302
    with app.app_context():
        assert db.session.query(ShareLink).one().expires_at - utcnow() <= timedelta(days=1)  # ค่าไม่ถูกต้อง ไม่เปลี่ยน
        try:
            ir.create_link(ids, two["user"], 14)
            raise AssertionError("ต้องไม่รับ 14 วัน")
        except Exception as e:  # noqa: BLE001
            assert "1, 3, 7" in str(getattr(e, "message", e))
