"""PERFORMANCE — ความเร็วหน้าเว็บและจำนวน query เมื่อมีข้อมูลมาก (pytest -m perf)

ข้อมูลทดสอบ: PERF_JOBS งาน (ค่าเริ่มต้น 2,000) ใน 5 บริษัท ปิดแล้ว 1/3 พร้อมรายการซ่อมและคนปิดงาน
- PERF-01 ทุกหน้าหลักตอบภายในงบเวลา (median 3 ครั้ง)
- PERF-02 ไม่มี N+1: แสดง 100 แถวต่อหน้า ใช้ query ไม่มากกว่า 10 แถวต่อหน้าเกินกำหนด
- PERF-03 โหลดพร้อมกัน: 10 คนกดพร้อมกันรวม 300 คำขอ ไม่มี error และ p95 อยู่ในงบ
ผลทุกครั้งเขียนลง PERF_REPORT (ถ้าตั้งไว้) เป็น JSON
"""
from __future__ import annotations

import http.cookiejar
import json
import os
import re
import statistics
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import event, select, update

from app.core.timeutil import utcnow
from app.extensions import db
from tests.conftest import PASSWORD, login, make_closer, reset_db
from tests.perf.conftest import PERF_JOBS

BUDGET_S = float(os.getenv("PERF_BUDGET_S", "1.5"))        # เวลาต่อหน้า (median)
P95_BUDGET_S = float(os.getenv("PERF_P95_BUDGET_S", "2.5"))  # p95 ตอนโหลดพร้อมกัน
MAX_QUERIES = 60                                             # query ต่อหน้า
RESULTS: dict = {"jobs": PERF_JOBS, "pages": {}, "n_plus_1": {}, "load": {}}


def _imei(n: int) -> str:
    from app.core.normalize import luhn_ok
    head = f"35{n:012d}"
    return next(head + d for d in "0123456789" if luhn_ok(head + d))


@pytest.fixture(scope="module")
def seeded(app):
    from app.modules.customers import services as cs
    from app.modules.customers.services import CustomerData
    from app.modules.devices import services as ds
    from app.modules.devices.services import DeviceData
    from app.modules.master_data import services as ms
    from app.modules.master_data.models import Brand, DeviceModel, FaultType, RepairStatus
    from app.modules.repairs import services as rs
    from app.modules.repairs.models import Repair
    from app.modules.repairs.services import ItemData, RepairData
    from app.modules.rbac.models import Role
    from app.modules.users.models import User
    from app.core.passwords import hash_password

    reset_db(app)
    started = time.perf_counter()
    with app.app_context():
        role = db.session.execute(select(Role).where(Role.code == "SUPER_ADMIN")).scalar_one()
        root = User(username="root", full_name="Root", role_id=role.id, password_hash=hash_password(PASSWORD),
                    must_change_password=False)
        db.session.add(root)
        db.session.commit()
        uid = root.id
        brand = db.session.execute(select(Brand.id).where(Brand.name == "Apple")).scalar_one()
        models = db.session.execute(select(DeviceModel.id).where(DeviceModel.brand_id == brand)).scalars().all()[:8]
        faults = [tuple(r) for r in db.session.execute(select(FaultType.id, FaultType.name)).all()[:4]]
        companies = [cs.create_customer(CustomerData(full_name=f"บริษัททดสอบ {i}", customer_type="CORPORATE",
                                                     phone=f"02{i:07d}"), uid).id for i in range(1, 6)]
        for co in companies:
            for f in faults:
                ms.save_prices(f[0], {m: str(1000 + 100 * f[0]) for m in models}, uid, co)
    closer = make_closer(app, "ช่างทดสอบโหลด")
    with app.app_context():
        for n in range(PERF_JOBS):
            co, m = companies[n % 5], models[n % len(models)]
            d = ds.create_device(co, DeviceData(brand_id=brand, model_id=m, imei1=_imei(n),
                                                serial_number=f"SN{n:08d}"), uid)
            f = faults[n % len(faults)]
            items = [ItemData(description=f[1], fault_type_id=f[0])]
            rs.create_repair(co, d.id, RepairData(problem_description=f"จอแตก เครื่องที่ {n}", items=items), uid)
            if n % 200 == 0:
                db.session.expire_all()
        done = db.session.execute(select(RepairStatus).where(RepairStatus.code == "CLOSED_PASS")).scalar_one()
        ids = db.session.execute(select(Repair.id).order_by(Repair.id)).scalars().all()[::3]
        db.session.execute(update(Repair).where(Repair.id.in_(ids)).values(
            status_id=done.id, closed_at=utcnow() - timedelta(days=3), closer_id=closer))
        db.session.commit()
        first = db.session.execute(select(Repair.id).order_by(Repair.id)).scalar()
        still_open = db.session.execute(select(Repair.id).where(Repair.closed_at.is_(None)).order_by(Repair.id)).scalar()
        from app.modules.repairs.models import Lot
        lot = db.session.execute(select(Lot.id).order_by(Lot.id)).scalar()
    RESULTS["seed_seconds"] = round(time.perf_counter() - started, 1)
    yield {"user": uid, "company": companies[0], "repair": first, "open": still_open, "lot": lot, "closer": closer}
    report = os.getenv("PERF_REPORT")
    if report:
        with open(report, "w", encoding="utf-8") as fh:
            json.dump(RESULTS, fh, ensure_ascii=False, indent=2)
    reset_db(app)


class QueryCounter:
    def __init__(self, engine):
        self.engine, self.count = engine, 0

    def _hit(self, *_):
        self.count += 1

    def __enter__(self):
        event.listen(self.engine, "before_cursor_execute", self._hit)
        return self

    def __exit__(self, *_):
        event.remove(self.engine, "before_cursor_execute", self._hit)


def _measure(app, client, url: str, runs: int = 3) -> tuple[float, int, int]:
    client.get(url)  # warm-up (template cache / connection pool)
    times, queries, status = [], 0, 0
    with app.app_context():
        engine = db.engine
    for _ in range(runs):
        with QueryCounter(engine) as qc:
            t = time.perf_counter()
            resp = client.get(url)
            times.append(time.perf_counter() - t)
        queries, status = qc.count, resp.status_code
    return statistics.median(times), queries, status


def _pages(s) -> list[str]:
    return ["/", "/repairs", "/repairs?state=all&per_page=100", "/repairs?q=SN0000123", "/repairs?tab=overdue",
            f"/repairs/{s['repair']}", f"/repairs/{s['open']}/edit", "/repairs/new", "/customers", "/devices",
            "/devices?q=SN000019", "/companies", f"/customers/{s['company']}", "/stock", f"/stock/lots/{s['lot']}",
            "/stock/log", "/repairs/extra-items", "/wages", "/repairs/summary", f"/repairs/intake-report?customer_id={s['company']}",
            "/repairs/intake-history", "/master-data/price-list", "/audit",
            "/api/customers/search?q=บริษัท", "/api/devices/search?q=SN00001", "/repairs/export.csv?state=all",
            "/repairs/summary.csv", "/repairs/summary.xlsx", f"/repairs/{s['repair']}/export.pdf",
            # หน้าใหม่: ใบปะหน้ากล่อง เอกสารรับ-ส่ง / รายละเอียดรายเครื่อง ค่าช่าง ค้นหาล็อต/ลำดับ
            "/?view=board", "/?view=cards", "/repairs?q=70/3", "/repairs/box-labels",
            f"/repairs/{s['repair']}/box-label", "/repairs/box-labels/batch?" + "&".join(f"ids={i}" for i in range(1, 301)),
            "/repairs/export.xlsx?state=all", "/repairs/import/template.xlsx",
            "/repairs/summary/print", "/repairs/summary/print?doc_type=receive", "/repairs/summary/print?details=all&status=all",
            f"/wages/{s['closer']}", "/wages/export.xlsx", "/master-data", "/master-data/shop?edit=1"]


def test_perf01_pages_within_budget(app, client, seeded):
    login(client, "root")
    slow = []
    for url in _pages(seeded):
        sec, queries, status = _measure(app, client, url)
        RESULTS["pages"][url] = {"ms": round(sec * 1000), "queries": queries, "status": status}
        if status != 200 or sec > BUDGET_S or queries > MAX_QUERIES:
            slow.append((url, status, round(sec, 3), queries))
    assert not slow, f"หน้าที่ช้า / query มากเกิน / error: {slow}"


@pytest.mark.parametrize("url", ["/repairs?state=all", "/customers", "/devices", "/audit", "/stock/log"])
def test_perf02_no_n_plus_1_on_lists(app, client, seeded, url):
    login(client, "root")
    _, q10, s10 = _measure(app, client, url + ("&" if "?" in url else "?") + "per_page=10", runs=1)
    _, q100, s100 = _measure(app, client, url + ("&" if "?" in url else "?") + "per_page=100", runs=1)
    assert s10 == s100 == 200
    RESULTS["n_plus_1"][url] = {"queries_10_rows": q10, "queries_100_rows": q100}
    assert q100 - q10 <= 5, f"{url}: 10 แถว {q10} query → 100 แถว {q100} query (N+1)"


def _session(base: str) -> urllib.request.OpenerDirector:
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    html = opener.open(base + "/login").read().decode()
    token = re.search(r'name="csrf-token" content="([^"]+)"', html).group(1)
    data = urllib.parse.urlencode({"username": "root", "password": PASSWORD, "csrf_token": token}).encode()
    opener.open(base + "/login", data)
    return opener


def test_perf03_concurrent_load(live_server, seeded):
    users, per_user = 10, 30
    urls = [u for u in _pages(seeded) if "export" not in u]
    openers = [_session(live_server) for _ in range(users)]
    times, errors, lock = [], [], threading.Lock()

    def work(i: int):
        for k in range(per_user):
            url = urls[(i * 7 + k) % len(urls)]
            t = time.perf_counter()
            try:
                with openers[i].open(live_server + urllib.parse.quote(url, safe="/?=&"), timeout=30) as resp:
                    resp.read()
                    ok = resp.status == 200 and "/login" not in resp.url and "/account/" not in resp.url
            except Exception as e:  # noqa: BLE001 — นับเป็น error
                ok = False
                url = f"{url} ({e})"
            with lock:
                times.append(time.perf_counter() - t)
                if not ok:
                    errors.append(url)

    started = time.perf_counter()
    with ThreadPoolExecutor(users) as pool:
        list(pool.map(work, range(users)))
    wall = time.perf_counter() - started
    times.sort()
    p95 = times[int(len(times) * 0.95) - 1]
    RESULTS["load"] = {"users": users, "requests": len(times), "errors": len(errors), "wall_s": round(wall, 1),
                       "rps": round(len(times) / wall, 1), "p50_ms": round(statistics.median(times) * 1000),
                       "p95_ms": round(p95 * 1000), "max_ms": round(times[-1] * 1000)}
    assert not errors, f"error ระหว่างโหลด: {errors[:10]}"
    assert p95 <= P95_BUDGET_S, RESULTS["load"]
