"""ใบราคาซ่อมสำหรับพิมพ์: ใส่ / ไม่ใส่ราคา · A4 / A3"""
from __future__ import annotations

from markupsafe import escape
from sqlalchemy import select

from app.extensions import db
from app.modules.audit.models import AuditLog
from app.modules.master_data import services as master
from tests.conftest import login
from tests.test_round4 import two  # noqa: F401 — fixture


def test_price_list_print(app, client, two):  # noqa: F811
    with app.app_context():
        models = master.models()
        first, last = models[0], models[-1]
        fault, other = master.named_list("fault", active_only=True)[:2]
        fault_name, other_name = fault.name, other.name
        for m in models[:14]:
            master.save_price_table({(fault.id, m.id): "1234.50"}, two["user"], two["a"])
        names = (first.name.replace("iPhone ", ""), last.name.replace("iPhone ", ""))
    login(client, "root")
    assert "/master-data/price-list/print?" in client.get(f"/master-data/price-list?customer_id={two['a']}").get_data(as_text=True)
    page = client.get(f"/master-data/price-list/print?customer_id={two['a']}").get_data(as_text=True)
    assert "Alpha Co" in page and "Beta Co" not in page and 'style="' not in page and "data-print-now" in page
    with app.app_context():
        assert db.session.execute(select(AuditLog).where(AuditLog.action == "EXPORT", AuditLog.entity_type == "price_list")).scalar_one()
        priced = master.price_matrix(two["a"])
    assert page.count('class="price-sheet"') == -(-len(priced) // 12) and "1,234.50" in page
    assert f">{names[0]}</th>" in page and fault_name in page
    url = f"/master-data/price-list/print?customer_id={two['a']}"
    blank = client.get(url + "&blank=1").get_data(as_text=True)  # เว้นช่องราคาว่าง: ไม่มีราคาหลุดออกมา ราคาในระบบไม่หาย
    assert "1,234.50" not in blank and fault_name in blank and "–</td>" not in blank
    with app.app_context():  # รายการที่ยังไม่มีราคาต้องอยู่ในใบด้วย
        every = [f.name for f in master.named_list("fault", active_only=True)]
    for text in (page, blank):
        assert not [n for n in every if escape(n) not in text]
    a3 = client.get(url + "&size=a3").get_data(as_text=True)
    assert a3.count('class="price-sheet is-a3') == 1 and "1,234.50" in a3
    with app.app_context():
        from app.modules.customers.services import CustomerData, create_customer
        new = create_customer(CustomerData(full_name="Gamma Co", customer_type="CORPORATE", phone="023333333"), two["user"]).id
    empty = client.get(f"/master-data/price-list/print?customer_id={new}&blank=1").get_data(as_text=True)  # ยังไม่เคยใส่ราคา
    assert fault_name in empty and 'class="price-sheet' in empty
    with app.app_context():
        assert master.price_matrix(two["a"]) == priced
    for bad in ("", "?customer_id=999999"):
        assert client.get(f"/master-data/price-list/print{bad}").status_code == 404


def test_price_list_print_a3_fits_25_models(app, client, two):  # noqa: F811
    """25 รุ่น = A3 แผ่นเดียว (ไม่เหลือรุ่นเดียวค้างอยู่แผ่นที่สอง) · 26 รุ่น = สองแผ่น"""
    with app.app_context():
        brand_id = master.brands()[0].id
        fault_id = master.named_list("fault", active_only=True)[0].id
        for i in range(26 - len(master.models(brand_id))):
            master.create_model(brand_id, f"Extra {i}")
        ids = [m.id for m in master.models(brand_id)][:26]
        master.save_price_table({(fault_id, m): "100" for m in ids[:25]}, two["user"], two["a"])
    login(client, "root")
    url = f"/master-data/price-list/print?customer_id={two['a']}&brand_id={brand_id}&size=a3"
    for sheets, extra in ((1, None), (2, ids[25])):
        if extra:
            with app.app_context():
                master.save_price_table({(fault_id, extra): "100"}, two["user"], two["a"])
        assert client.get(url).get_data(as_text=True).count('class="price-sheet is-a3') == sheets


def test_price_list_print_splits_long_item_list(app, client, two):  # noqa: F811
    """รายการเกินที่ A4 ใส่ได้ → แบ่งแผ่นเท่า ๆ กัน ทุกรายการออกครบ ไม่ซ้ำ"""
    with app.app_context():
        for i in range(40 - len(master.named_list("fault", active_only=True))):
            master.create_fault(f"Extra item {i}", None)
        every = [f.name for f in master.named_list("fault", active_only=True)]
        sheets = -(-len(master.price_matrix(two["a"])) // 12)
    login(client, "root")
    page = client.get(f"/master-data/price-list/print?customer_id={two['a']}").get_data(as_text=True)
    parts = page.split("<article")[1:]
    assert len(every) == 40 and len(parts) == sheets * 2
    assert {p.count('<th scope="row">') for p in parts} == {20}
    assert all(page.count(f'<th scope="row">{escape(n)}</th>') == sheets for n in every)
