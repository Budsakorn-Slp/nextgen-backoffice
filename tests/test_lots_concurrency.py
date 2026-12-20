"""ล็อต: ปิดงานของ 2 บริษัทพร้อมกันในวันที่ยังไม่มีล็อต OUT → ลำดับล็อตของวัน (seq) ต้องไม่ชนกัน"""
import threading

from sqlalchemy import event, select

from app.extensions import db
from app.modules.master_data.models import RepairStatus
from app.modules.repairs import services as rs
from app.modules.repairs import stock
from app.modules.repairs.models import Lot
from tests.test_lots import _receive, day, world  # noqa: F401


def test_two_companies_close_at_the_same_moment(app, world, day):  # noqa: F811
    with app.app_context():
        ra, rb = _receive(world, "a", 1), _receive(world, "b", 1)
        jobs = [(ra.id, ra.version), (rb.id, rb.version)]
        closed = db.session.execute(select(RepairStatus).where(RepairStatus.is_closed.is_(True))).scalars().first().id
        for rid, version in jobs:
            rs.change_status(rid, closed, None, version, world["user"], True)
        db.session.remove()

    # บังคับจังหวะ: ทั้งสองคำขออ่านลำดับล็อตล่าสุดของวัน (max seq) ก่อน แล้วค่อยสร้างล็อตใหม่ — เหมือนกดพร้อมกัน
    gate = threading.Barrier(2, timeout=2)

    def after(conn, cursor, statement, params, context, executemany):
        if "max(lots.seq)" in statement.lower():
            try:
                gate.wait()
            except threading.BrokenBarrierError:
                pass

    with app.app_context():
        engine = db.engine
    event.listen(engine, "after_cursor_execute", after)
    errors = []

    def close(rid, _version):
        with app.app_context():
            try:
                stock.return_to_company([rid], None, world["user"])
            except Exception as e:  # noqa: BLE001
                errors.append(type(e).__name__)
            finally:
                db.session.remove()

    threads = [threading.Thread(target=close, args=j) for j in jobs]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    event.remove(engine, "after_cursor_execute", after)
    with app.app_context():
        out = db.session.execute(select(Lot).where(Lot.direction == "OUT")).scalars().all()
        assert errors == [] and len(out) == 2, (errors, [(x.customer_id, x.seq) for x in out])
