"""รอบ 6: soft delete ด้วย is_active · ช่างที่รับงานต่อ · แก้ไขตัวอย่างก่อนนำเข้า · แม่แบบสิทธิ์ · แบ่งหน้า + ตัวกรอง"""
from __future__ import annotations

import html as htmllib
import re

import pytest
from sqlalchemy import func, select, update

from app.extensions import db
from app.modules.audit.models import AuditLog
from app.modules.devices import services as ds
from app.modules.devices.services import DeviceData
from app.modules.repairs import services as rs
from app.modules.repairs.models import Repair
from app.modules.repairs.services import RepairData
from tests.conftest import csrf_token, login, make_closer, post
from tests.test_round4 import two  # noqa: F401


def _text(client, url):
    r = client.get(url)
    assert r.status_code == 200, url
    return r.get_data(as_text=True)


def _code(app, rid):
    with app.app_context():
        return db.session.get(Repair, rid).repair_code


def _more_jobs(two, n, problem="จอแตก"):  # noqa: F811
    """งานเปิดเพิ่มของบริษัท B (ต้องอยู่ใน app context)"""
    out = []
    for i in range(n):
        d = ds.create_device(two["b"], DeviceData(brand_id=two["brand"], model_id=two["m15"],
                                                  serial_number=f"SNPAGE{i:04d}"), two["user"])
        out.append(rs.create_repair(two["b"], d.id, RepairData(problem_description=problem), two["user"]).id)
    return out


# ================================================================ 1-2. is_active
def test_delete_sets_is_active_false(app, two):  # noqa: F811
    with app.app_context():
        jid = two["jobs"][0]
        assert db.session.get(Repair, jid).is_active is True
        rs.delete_repair(jid, two["user"])
        rep = db.session.get(Repair, jid)
        assert rep.is_active is False and rep.is_deleted and rep.deleted_at and rep.deleted_by_id == two["user"]
        log = db.session.execute(select(AuditLog).where(AuditLog.action == "DELETE")
                                 .order_by(AuditLog.id.desc())).scalars().first()
        assert log.after_data["is_active"] is False


def test_is_active_alone_hides_job_everywhere(app, client, two):  # noqa: F811
    """is_active คือค่าที่ใช้ตัดสิน — ทุกหน้าสถานะแสดงเฉพาะงานที่ใช้งานอยู่"""
    jid = two["jobs"][0]
    code = _code(app, jid)
    with app.app_context():
        device_id = db.session.get(Repair, jid).device_id
        db.session.execute(update(Repair).where(Repair.id == jid).values(is_active=False))
        db.session.commit()
    login(client, "root")
    for url in ("/", "/?tab=waiting", f"/?q={code}", "/repairs", "/repairs?state=all", f"/customers/{two['a']}",
                f"/devices/{device_id}", "/repairs/intake-history", "/repairs/summary?status=all"):
        assert f'href="/repairs/{jid}"' not in _text(client, url), url
    for url in ("/", "/repairs?state=all", "/repairs/summary?status=all"):
        assert code not in _text(client, url), url
    assert '<div class="ov-stat-num">2</div>' in _text(client, "/")
    assert f'href="/repairs/{jid}"' not in _text(client, f"/repairs?q={code}&state=all")  # ค้นหาก็ไม่เจอ


# ================================================================ 3. ช่างที่รับงานต่อ
def test_assign_technician_from_job_page(app, client, make_user, two):  # noqa: F811
    tech = make_closer(app, "ช่างทดสอบ")
    gone = make_closer(app, "ช่างลาออก", active=False)
    jid = two["jobs"][0]
    login(client, "staff1")
    page = _text(client, f"/repairs/{jid}")
    assert "ช่างที่รับงานต่อ" in page and "ช่างทดสอบ" in page and "ช่างลาออก" not in page
    box = re.search(r'name="technician_id".*?</select>', page, re.S).group(0)
    assert "Root" not in box and box.count("<option") == 2  # รายชื่อช่าง ไม่ใช่บัญชีเข้าระบบ
    url = f"/repairs/{jid}/technician"
    assert post(client, url, {"technician_id": tech, "version": 1}).status_code == 302
    with app.app_context():
        rep = db.session.get(Repair, jid)
        assert rep.technician_id == tech and rep.version == 2
        log = db.session.execute(select(AuditLog).where(AuditLog.entity_type == "repair", AuditLog.entity_id == str(jid))
                                 .order_by(AuditLog.id.desc())).scalars().first()
        assert "ยังไม่ระบุ → ช่างทดสอบ" in log.summary
    assert re.search(rf'<option value="{tech}" selected>ช่างทดสอบ', _text(client, f"/repairs/{jid}"))
    post(client, url, {"technician_id": "", "version": 1})  # version เก่า → ไม่ทับ
    post(client, url, {"technician_id": gone, "version": 2})  # ปิดใช้งานแล้ว → ไม่รับ
    with app.app_context():
        assert db.session.get(Repair, jid).technician_id == tech
    post(client, url, {"technician_id": "", "version": 2})
    with app.app_context():
        assert db.session.get(Repair, jid).technician_id is None


def test_assign_technician_needs_edit_permission(app, client, make_user, two):  # noqa: F811
    from tests.test_core_cases import _role
    with app.app_context():
        _role("VIEW_ONLY", ("repairs", "view"))
    make_user("viewer1", "VIEW_ONLY")
    login(client, "viewer1")
    jid = two["jobs"][0]
    page = _text(client, f"/repairs/{jid}")
    assert "ยังไม่ระบุช่าง" in page and f"/repairs/{jid}/technician" not in page
    assert post(client, f"/repairs/{jid}/technician", {"technician_id": "1", "version": 1}).status_code == 403


# ================================================================ 4. แก้ไขตัวอย่างก่อนนำเข้า
SHEET = "\n".join([
    "Lot\t7\tวันที่\t07-12-69",
    "ลำดับ\tรุ่น\tความจุ\tสี\tSN\tIMEI\tอาการ\tORI/NON\tร้านซ่อม\tหมายเหตุ",
    "1\t15 Plus\t128GB\tBlack\tSNEDIT0001\t\tจอแตก\tNON\tส่งไป YB\t",
    "2\tGalaxy S99\t128GB\tBlack\tSNEDIT0002\t\tค้างโลโก้\tNON\tส่งไป YB\t",
    "3\t15 Plus\t128GB\tBlack\tSNEDIT0003\t\t\tNON\tร้านไม่รู้จัก\t",
])


def _fields(page):
    """ค่าทุกช่องของฟอร์มนำเข้าตามที่เบราว์เซอร์จะส่ง → [(name, value)]"""
    form = page[page.index('id="import-form"'):]
    form = form[:form.index("</form>")]
    form = re.sub(r"<template.*?</template>|<datalist.*?</datalist>", "", form, flags=re.S)
    out = []
    for m in re.finditer(r"<input\b([^>]*)>|<select\b([^>]*)>(.*?)</select>|<textarea\b([^>]*)>(.*?)</textarea>", form, re.S):
        attrs = m.group(1) or m.group(2) or m.group(4) or ""
        name = re.search(r'\bname="([^"]+)"', attrs)
        if not name or 'type="file"' in attrs:
            continue
        if m.group(2) is not None:
            opt = re.search(r"<option\b([^>]*\bselected\b[^>]*)>([^<]*)", m.group(3))
            value = "" if opt is None else (re.search(r'value="([^"]*)"', opt.group(1)) or [None, opt.group(2)])[1]
        elif m.group(4) is not None:
            value = m.group(5)
        else:
            v = re.search(r'\bvalue="([^"]*)"', attrs)
            value = v.group(1) if v else ""
        out.append((name.group(1), htmllib.unescape(value)))
    return out


def _submit(client, fields, action, **cells):
    """cells: {"model": {1: "15 Plus"}} = แก้ช่อง model ของแถวที่ 2 (นับจาก 0)"""
    data, seen = {}, {}
    for name, value in fields:
        i = seen[name] = seen.get(name, -1) + 1
        value = cells.get(name.removeprefix("cell_"), {}).get(i, value) if name.startswith("cell_") else value
        data.setdefault(name, []).append(value)
    return client.post("/repairs/import", data={**data, "action": action})


@pytest.fixture
def preview(client, two):  # noqa: F811
    login(client, "root")
    r = client.post("/repairs/import", data={"csrf_token": csrf_token(client, "/repairs/import"), "sheet_text": SHEET,
                                             "customer_id": two["a"], "action": "preview"})
    return r.get_data(as_text=True)


def _count(app):
    with app.app_context():
        return db.session.execute(select(func.count(Repair.id))).scalar_one()


def test_preview_is_editable_and_fixed_rows_are_imported(app, client, two, preview):  # noqa: F811
    from app.modules.repairs.models import ImportBatch, RepairNote

    assert 'name="cell_model"' in preview and "นำเข้า 1 เครื่อง" in preview and 'value="Galaxy S99"' in preview
    before = _count(app)
    # แก้แล้วกดนำเข้าเลย → ตรวจใหม่ให้ดูก่อน ยังไม่บันทึก
    fix = {"model": {1: "15 Plus"}, "symptom": {2: "เปลี่ยนแบต"}, "shop": {2: "YB"}, "note": {2: "ขอเร่ง"},
           "sn": {0: "SNEDIT0009"}, "date": {0: "05/12/69"}}
    r = _submit(client, _fields(preview), "import", **fix)
    page = r.get_data(as_text=True)
    assert r.status_code == 200 and _count(app) == before
    assert "กดนำเข้าอีกครั้ง" in page and "นำเข้า 3 เครื่อง" in page and 'value="Lot 7"' in page
    # ตรวจแล้วไม่แก้เพิ่ม → นำเข้าจริง ได้ค่าที่แก้
    r = _submit(client, _fields(page), "import")
    assert r.status_code == 302 and _count(app) == before + 3
    with app.app_context():
        batch = db.session.execute(select(ImportBatch)).scalar_one()
        a, b, c = db.session.execute(select(Repair).where(Repair.import_batch_id == batch.id)
                                     .order_by(Repair.id)).unique().scalars()
        assert (a.device.serial_number, a.received_at.date().isoformat()) == ("SNEDIT0009", "2026-12-05")
        assert b.device.model_name == "iPhone 15 Plus" and b.received_at.date().isoformat() == "2026-12-07"
        assert c.problem_description == "เปลี่ยนแบต" and c.repair_shop.name == "YB"
        assert db.session.execute(select(RepairNote.body)).scalars().all() == ["ขอเร่ง"]
        assert batch.lot_ref == "Lot 7" and batch.sheet_title == "Lot 7 วันที่ 07-12-69"


def test_unchanged_preview_imports_without_second_check(app, client, two, preview):  # noqa: F811
    before = _count(app)
    r = _submit(client, _fields(preview), "import")
    assert r.status_code == 302 and _count(app) == before + 1  # แถวที่ยังผิดถูกข้ามเหมือนเดิม


def test_unreadable_values_stay_visible_until_fixed(client, two, preview):  # noqa: F811
    page = _submit(client, _fields(preview), "recheck", date={0: "99/99/69"}).get_data(as_text=True)
    assert 'value="99/99/69"' in page and "อ่านวันที่" in page  # วันที่ผิดไม่ถูกเปลี่ยนเป็นวันนี้เงียบ ๆ
    again = _submit(client, _fields(page), "recheck").get_data(as_text=True)
    assert 'value="99/99/69"' in again and "<option selected>ร้านไม่รู้จัก</option>" in again


def test_edited_textarea_wins_over_old_table(app, client, two, preview):  # noqa: F811
    before = _count(app)
    fields = [(n, SHEET.replace("SNEDIT0001", "SNOTHER001") if n == "sheet_text" else v) for n, v in _fields(preview)]
    r = _submit(client, fields, "import")
    assert r.status_code == 200 and _count(app) == before and 'value="SNOTHER001"' in r.get_data(as_text=True)


def test_incomplete_table_is_rejected(app, client, two, preview):  # noqa: F811
    before = _count(app)
    fields = _fields(preview)
    fields.remove(next(f for f in fields if f[0] == "cell_sn"))
    assert _submit(client, fields, "import").status_code == 400 and _count(app) == before


def test_rebuild_keeps_rows_over_limit(ctx, monkeypatch):
    from app.modules.repairs import sheet_import as si

    monkeypatch.setattr(si, "MAX_ROWS", 2)
    p = si.parse(SHEET)
    assert p.too_many
    text = si.rebuild(SHEET, [si.edit_cells(r) for r in p.rows])
    assert text.splitlines()[0].startswith("Lot\t7") and "SNEDIT0003" in text and si.parse(text).too_many


def test_full_size_preview_can_be_submitted(app, client, two):  # noqa: F811
    """300 เครื่อง ข้อความไทยยาว → ฟอร์มที่ส่งกลับต้องไม่ติดขนาดจำกัด"""
    login(client, "root")
    rows = [f"{i}\t15 Plus\t128GB\tBlack\tSNBIG{i:05d}\t\t{'จอแตกและเปิดไม่ติด ' * 12}\tNON\tYB\t{'หมายเหตุ ' * 10}"
            for i in range(1, 301)]
    r = client.post("/repairs/import", data={"csrf_token": csrf_token(client, "/repairs/import"), "action": "preview",
                                             "sheet_text": "\n".join([SHEET.splitlines()[1], *rows]), "customer_id": two["a"]})
    page = r.get_data(as_text=True)
    r = _submit(client, _fields(page), "recheck", symptom={0: "จอดับ"})
    assert r.status_code == 200 and 'value="จอดับ"' in r.get_data(as_text=True)


# ================================================================ 5. แม่แบบบทบาท
def _keys(app, code):
    from app.modules.rbac.models import Role
    from app.modules.rbac.services import role_permission_keys
    with app.app_context():
        role = db.session.execute(select(Role).where(Role.code == code)).scalar_one_or_none()
        return None if role is None else role_permission_keys(role)


def test_role_template_dropdown_creates_role_with_permissions(app, client, super_admin):
    from app.core.permissions_catalog import ROLE_TEMPLATES

    login(client, "root")
    page = _text(client, "/roles/new")
    assert 'name="template"' in page and all(f'value="{c}"' in page for c in ROLE_TEMPLATES)
    assert 'name="code"' not in page and "รหัสบทบาท" not in page  # กรอกแค่ชื่อตำแหน่ง
    r = post(client, "/roles/new", {"template": "TECHNICIAN", "name": "ช่างซ่อม", "description": ""})
    assert r.status_code == 302
    want = {f"{m}:{a}" for m, a in ROLE_TEMPLATES["TECHNICIAN"]["permissions"]}
    assert _keys(app, "TECHNICIAN") == want and "repairs:view_price" not in want
    r = post(client, "/roles/new", {"template": "TECHNICIAN", "name": "ช่างซ่อม"})
    assert r.status_code == 400 and "มีตำแหน่งชื่อนี้อยู่แล้ว" in r.get_data(as_text=True)
    assert post(client, "/roles/new", {"template": "TECHNICIAN", "name": "ช่างฝึกหัด"}).status_code == 302
    assert _keys(app, "ROLE01") == want  # รหัสแม่แบบถูกใช้แล้ว → เรียงเลขให้
    assert "data-perm-template" in _text(client, r"/roles/2")


def test_role_code_is_automatic_and_bad_template(app, client, super_admin):
    login(client, "root")
    assert post(client, "/roles/new", {"template": "", "code": "HACKED", "name": "ขาย"}).status_code == 302
    assert _keys(app, "ROLE01") == set() and _keys(app, "HACKED") is None
    assert post(client, "/roles/new", {"template": "", "name": "ขายส่ง"}).status_code == 302
    assert _keys(app, "ROLE02") == set()
    assert post(client, "/roles/new", {"template": "", "name": " "}).status_code == 400
    assert post(client, "/roles/new", {"template": "HACK", "name": "x"}).status_code == 400
    assert _keys(app, "HACK") is None


def test_template_permissions_need_role_edit(app, client, make_user, super_admin):
    """สร้างบทบาทได้แต่แก้สิทธิ์ไม่ได้ → แม่แบบต้องไม่กลายเป็นทางให้สิทธิ์"""
    from tests.test_core_cases import _role
    with app.app_context():
        _role("ROLE_MAKER", ("roles", "view"), ("roles", "create"))
    make_user("maker", "ROLE_MAKER")
    login(client, "maker")
    assert post(client, "/roles/new", {"template": "MANAGER", "name": "ผู้จัดการ"}).status_code == 302
    assert _keys(app, "MANAGER") == set()


def test_templates_only_use_known_permissions():
    from app.core.permissions_catalog import ROLE_TEMPLATES, all_permission_keys
    for code, spec in ROLE_TEMPLATES.items():
        assert set(spec["permissions"]) <= set(all_permission_keys()), code
        assert len(spec["permissions"]) == len(set(spec["permissions"])), code


# ================================================================ 6. แบ่งหน้า + ตัวกรอง
def _rows(page):
    return len(set(re.findall(r'href="/repairs/(\d+)"', page)))


def test_lists_show_ten_per_page(app, client, two):  # noqa: F811
    with app.app_context():
        _more_jobs(two, 12)  # รวม 15 งาน · บริษัท B 13 งาน
    login(client, "root")
    for url, rest in (("/?view=list", 5), ("/repairs", 5), (f"/customers/{two['b']}", 3), ("/repairs/intake-history", 5),
                      (f"/repairs?customer_id={two['b']}", 3)):
        join = "&" if "?" in url else "?"
        assert _rows(_text(client, url)) == 10, url
        assert _rows(_text(client, f"{url}{join}page=2")) == rest, url
        assert _rows(_text(client, f"{url}{join}page=99")) == rest, url  # เลขหน้าเกิน → หน้าสุดท้าย
    page = _text(client, f"/customers/{two['b']}?devices_page=2")  # ตารางเครื่องเลื่อนหน้าแยกจากตารางงาน
    devices = page[page.index('id="devices"'):]
    assert len(set(re.findall(r'href="/devices/(\d+)"', devices))) == 3 and _rows(page) == 10


def test_company_filter_on_list_and_overview(app, client, two):  # noqa: F811
    login(client, "root")
    for url in ("/repairs", "/"):
        page = _text(client, f"{url}?customer_id={two['a']}")
        assert _rows(page) == 2 and f'value="{two["a"]}" selected' in page, url
    assert '<div class="ov-stat-num">2</div>' in _text(client, f"/?customer_id={two['a']}")


def test_intake_history_filters(app, client, two):  # noqa: F811
    from app.modules.repairs import sheet_import as si
    with app.app_context():
        rows = "\n".join(f"{i}\t15 Plus\t\t\tSNLOT{i:05d}\t\tจอแตก" for i in range(1, 13))
        assert len(si.run("ลำดับ\tรุ่น\tความจุ\tสี\tSN\tIMEI\tอาการ\n" + rows, two["a"], None, None, two["user"]).created) == 12
    login(client, "root")
    page = _text(client, "/repairs/intake-history")
    assert 'รวม <b class="text-body">15</b>' in page and "ดูอีก 2 เครื่อง" in page
    assert _rows(_text(client, "/repairs/intake-history?kind=single")) == 3
    assert _rows(_text(client, "/repairs/intake-history?kind=batch")) == 10
    assert _rows(_text(client, f"/repairs/intake-history?kind=single&customer_id={two['b']}")) == 1


def test_master_data_and_companies_filter_and_page(client, super_admin, two):  # noqa: F811
    login(client, "root")
    page = _text(client, f"/master-data?brand_id={two['brand']}&per_page=10&edit=1")
    assert page.count('name="name_') == 10 and "page=2" in page
    assert _text(client, f"/master-data?brand_id={two['brand']}&q=15plus&edit=1").count('name="name_') == 1
    page = _text(client, "/companies?q=Alpha")
    assert "Alpha Co" in page and "Beta Co" not in page
    assert "Alpha Co" not in _text(client, "/companies?status=inactive")


def test_list_query_count_does_not_grow_with_rows(app, client, two):  # noqa: F811
    """หน้ารายการยิงคำสั่งฐานข้อมูลจำนวนคงที่ ไม่ว่าจะมีกี่งาน"""
    from sqlalchemy import event
    login(client, "root")

    def queries(url):
        n = []
        with app.app_context():
            engine = db.engine
        hook = lambda *a: n.append(1)  # noqa: E731
        event.listen(engine, "before_cursor_execute", hook)
        try:
            _text(client, url)
        finally:
            event.remove(engine, "before_cursor_execute", hook)
        return len(n)

    urls = ("/", "/repairs", f"/customers/{two['b']}")
    few = [queries(u) for u in urls]
    with app.app_context():
        _more_jobs(two, 12)
    many = [queries(u) for u in urls]
    assert all(b <= a + 1 for a, b in zip(few, many)), (few, many)
