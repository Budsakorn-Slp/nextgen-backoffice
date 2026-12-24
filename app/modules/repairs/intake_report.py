"""ใบตรวจรับเครื่อง: สิ่งที่บริษัทแจ้งมา (ต้นฉบับ) เทียบกับที่ร้านตรวจเช็ก (อาการที่ติ๊ก หมายเหตุ รูป)

- แสดงได้ทุกเครื่อง ไม่เกี่ยวกับสถานะงาน ช่องไหนไม่มีข้อมูลแสดงเป็น "-"
- เอกสาร / ลิงก์ 1 ใบ = บริษัทเดียว (ข้อมูลไม่ข้ามบริษัท)
- ไม่มีราคา · รูปเฉพาะตอนรับเครื่องและระหว่างงาน (ไม่รวมสติ๊กเกอร์ เอกสารต้นทาง และรูปตอนปิดงาน)
"""
from __future__ import annotations

import re
import secrets
from dataclasses import dataclass, field
from datetime import date, timedelta

from flask import current_app
from itsdangerous import BadSignature, URLSafeSerializer
from sqlalchemy import select, update

from app.core import audit
from app.core.audit import AuditAction
from app.core.db import transaction
from app.core.exceptions import NotFound, ValidationError
from app.core.timeutil import to_local, utcnow
from app.extensions import db
from app.modules.repairs import import_lots
from app.modules.repairs.filters import RepairFilter, base_stmt, parse_picks
from app.modules.repairs.models import LOT_ORDER, Repair, RepairAttachment, RepairNote, ShareLink

MAX_DEVICES = 200
LINK_DAYS = 30
LINK_DAY_CHOICES = (1, 3, 7, 30)  # อายุลิงก์ที่ให้เลือกตอนสร้าง
MEDIA_KINDS = ("PHOTO", "REF", "VIDEO")
MEDIA_STAGES = ("INTAKE", "WORK")


@dataclass
class Selection:
    """เลือกเครื่อง: ทั้งล็อต · ค้นหา (ทุกล็อต) · เครื่องเดียว (repair_id) · เลือกเองหลายล็อต (picks) — เปิดหน้าครั้งแรก = ล็อตล่าสุด"""
    batch_id: int | None = None
    q: str = ""
    repair_id: int | None = None
    picks: tuple[int, ...] = ()

    @classmethod
    def from_args(cls, args) -> Selection:
        picks = parse_picks(args.get("picks"), MAX_DEVICES)
        if picks:
            return cls(picks=picks)
        f = RepairFilter.from_args(args, default_state="all")
        one = args.get("repair_id", "")
        if one.isascii() and one.isdigit() and len(one) < 19:
            return cls(repair_id=int(one))
        if f.q:
            return cls(q=f.q)  # ค้นหาเครื่อง = หาจากทุกล็อต
        if "batch_id" in args:
            return cls(batch_id=f.batch_id)
        latest = import_lots.choices()[:1]
        return cls(batch_id=latest[0].id if latest else None)

    @property
    def ready(self) -> bool:
        return bool(self.batch_id or self.q or self.repair_id or self.picks)

    def to_args(self) -> dict:
        if self.picks:
            return {"picks": ".".join(map(str, self.picks))}
        if self.repair_id:
            return {"repair_id": self.repair_id}
        return {"q": self.q} if self.q else {"batch_id": self.batch_id or ""}


@dataclass
class Device:
    repair: Repair
    symptom: str | None  # ที่บริษัทแจ้ง (ต้นฉบับ)
    told_note: str | None
    found: list[str] = field(default_factory=list)  # ที่ร้านตรวจ
    notes: list[str] = field(default_factory=list)
    media: list[RepairAttachment] = field(default_factory=list)

    @property
    def photos(self) -> list[RepairAttachment]:
        return [m for m in self.media if not m.is_video]


def find(sel: Selection) -> tuple[list[Repair], bool]:
    if not sel.ready:
        return [], False
    if sel.repair_id:
        stmt = base_stmt().where(Repair.id == sel.repair_id)
    elif sel.picks:
        stmt = base_stmt().where(Repair.id.in_(sel.picks))
    else:
        stmt = RepairFilter(q=sel.q, batch_id=sel.batch_id, state="all").apply(base_stmt(), None, 0)
    stmt = stmt.where(Repair.is_active.is_(True)).order_by(None).order_by(*LOT_ORDER).limit(MAX_DEVICES + 1)
    rows = list(db.session.execute(stmt).unique().scalars())
    return rows[:MAX_DEVICES], len(rows) > MAX_DEVICES


def _load(ids: list[int]) -> list[Repair]:
    return list(db.session.execute(base_stmt().where(Repair.id.in_(ids), Repair.is_active.is_(True))
                                   .order_by(None).order_by(*LOT_ORDER)).unique().scalars())


def pick(ids: list[int]) -> list[Repair]:
    """งานที่เลือก (ตัดงานที่ลบแล้ว) — ต้องเป็นของบริษัทเดียวกันทั้งหมด"""
    ids = list(dict.fromkeys(ids))
    if len(ids) > MAX_DEVICES:
        raise ValidationError(f"เลือกได้ครั้งละไม่เกิน {MAX_DEVICES} เครื่อง")
    rows = _load(ids) if ids else []
    if not rows:
        raise ValidationError("ยังไม่ได้เลือกเครื่อง")
    if len({r.customer_id for r in rows}) > 1:
        raise ValidationError("เครื่องที่เลือกมาจากหลายบริษัท — เลือกได้ครั้งละ 1 บริษัท")
    return rows


def _media_stmt(ids: list[int]):
    return (select(RepairAttachment).where(
        RepairAttachment.repair_id.in_(ids), RepairAttachment.deleted_at.is_(None),
        RepairAttachment.kind.in_(MEDIA_KINDS), RepairAttachment.stage.in_(MEDIA_STAGES)).order_by(RepairAttachment.id))


def devices(repairs: list[Repair]) -> list[Device]:
    if not repairs:
        return []
    ids = [r.id for r in repairs]
    media: dict[int, list] = {}
    for m in db.session.execute(_media_stmt(ids)).unique().scalars():
        media.setdefault(m.repair_id, []).append(m)
    notes: dict[int, list] = {}
    for n in db.session.execute(select(RepairNote).where(RepairNote.repair_id.in_(ids), RepairNote.deleted_at.is_(None))
                                .order_by(RepairNote.id)).unique().scalars():
        notes.setdefault(n.repair_id, []).append(n.body)
    out = []
    for r in repairs:
        told = r.reported or {"symptom": r.problem_description, "note": None}
        mine = ([r.condition_note] if r.condition_note else []) + notes.get(r.id, [])
        out.append(Device(
            repair=r, symptom=told.get("symptom"), told_note=told.get("note"),
            found=list(dict.fromkeys([i.description for i in r.items] + list(r.conditions or []))),
            notes=[n for n in mine if n != told.get("note")],  # หมายเหตุจากชีตอยู่กรอบบนแล้ว
            media=media.get(r.id, [])))
    return out


def lot_title(repairs: list[Repair]) -> str | None:
    """ชื่อล็อตของบริษัท (ถ้าทุกเครื่องมาจากล็อตเดียวกัน) — ไม่แสดงรหัสล็อตภายใน"""
    refs = {r.import_batch.lot_ref if r.import_batch else None for r in repairs}
    return refs.pop() if len(refs) == 1 else None


@dataclass
class DocInfo:
    """หัวเอกสาร: ล็อตของผู้ส่ง วันที่รับเครื่อง จำนวนเครื่อง"""
    lot_ref: str | None
    lot_no: str | None  # เลขท้ายชื่อล็อต เช่น "ส่งซ่อม YB ล็อต 70" → "70"
    first: date | None
    last: date | None
    total: int


def doc_info(repairs: list[Repair]) -> DocInfo:
    ref = lot_title(repairs)
    hit = re.search(r"(\d+)\D*$", ref or "")
    days = sorted({to_local(r.received_at).date() for r in repairs if r.received_at})
    return DocInfo(lot_ref=ref, lot_no=hit.group(1) if hit else None, first=days[0] if days else None,
                   last=days[-1] if days else None, total=len(repairs))


# ---------------------------------------------------------------- ลิงก์
def _signer() -> URLSafeSerializer:
    return URLSafeSerializer(current_app.config["SECRET_KEY"], salt="intake-report-link")


def token(link: ShareLink) -> str:
    return _signer().dumps([link.id, link.nonce])


def open_link(value: str) -> ShareLink | None:
    """ลิงก์ที่ยังใช้ได้ (ลายเซ็นถูก ไม่หมดอายุ ไม่ถูกยกเลิก)"""
    try:
        link_id, nonce = _signer().loads(value)
    except (BadSignature, ValueError, TypeError):
        return None
    link = db.session.get(ShareLink, link_id)
    if link is None or not secrets.compare_digest(link.nonce, str(nonce)):
        return None
    return link if link.revoked_at is None and link.expires_at > utcnow() else None


def link_repairs(link: ShareLink) -> list[Repair]:
    """งานที่ลิงก์นี้เห็นได้ตอนนี้ (ตัดงานที่ลบ หรือย้ายไปบริษัทอื่นแล้ว)"""
    return [r for r in _load(link.repair_ids) if r.customer_id == link.customer_id]


def links_stmt(customer_id: int):
    return (select(ShareLink).where(ShareLink.customer_id == customer_id, ShareLink.revoked_at.is_(None),
                                    ShareLink.expires_at > utcnow()).order_by(ShareLink.id.desc()))


def create_link(ids: list[int], actor_id: int, days: int = LINK_DAYS) -> ShareLink:
    """เลือกเครื่องชุดเดิมที่มีลิงก์อยู่แล้ว → ใช้ลิงก์เดิม อายุนับใหม่ตามที่เลือก (1 / 3 / 7 / 30 วัน)"""
    if days not in LINK_DAY_CHOICES:
        raise ValidationError("กรุณาเลือกอายุลิงก์ 1, 3, 7 หรือ 30 วัน", field="days")
    repairs = pick(ids)
    ids, customer_id = [r.id for r in repairs], repairs[0].customer_id
    with transaction():
        link = next((x for x in db.session.execute(links_stmt(customer_id)).unique().scalars() if x.repair_ids == ids), None)
        action = AuditAction.UPDATE if link else AuditAction.CREATE
        if link is None:
            link = ShareLink(nonce=secrets.token_urlsafe(16), customer_id=customer_id, repair_ids=ids, view_count=0,
                             title=lot_title(repairs), created_by_id=actor_id)
            db.session.add(link)
        link.expires_at = utcnow() + timedelta(days=days)
        db.session.flush()
        audit.log(action, "share_link", link.id, actor_id=actor_id, only_changes=False,
                  after={"customer_id": customer_id, "count": len(ids), "days": days,
                         "repair_codes": [r.repair_code for r in repairs]},
                  summary=f"สร้างลิงก์ใบตรวจรับเครื่อง {len(ids)} เครื่อง")
    return link


def revoke(link_id: int, actor_id: int) -> None:
    with transaction():
        link = db.session.get(ShareLink, link_id)
        if link is None:
            raise NotFound("ไม่พบลิงก์")
        if link.revoked_at is None:
            link.revoked_at = utcnow()
            audit.log(AuditAction.DELETE, "share_link", link.id, actor_id=actor_id, only_changes=False,
                      after={"count": len(link.repair_ids)},
                      summary=f"ยกเลิกลิงก์ใบตรวจรับเครื่อง {len(link.repair_ids)} เครื่อง")


def viewed(link: ShareLink) -> None:
    with transaction():
        db.session.execute(update(ShareLink).where(ShareLink.id == link.id)
                           .values(view_count=ShareLink.view_count + 1, last_viewed_at=utcnow())
                           .execution_options(synchronize_session=False))


def link_media(link: ShareLink, attachment_id: int) -> RepairAttachment | None:
    """ไฟล์ที่ลิงก์นี้เปิดดูได้: อยู่ในงานของลิงก์ บริษัทเดิม งานไม่ถูกลบ และเป็นรูปที่อนุญาตให้แสดง"""
    return db.session.execute(
        _media_stmt(link.repair_ids).join(Repair, Repair.id == RepairAttachment.repair_id)
        .where(RepairAttachment.id == attachment_id, Repair.customer_id == link.customer_id, Repair.is_active.is_(True))
    ).unique().scalar_one_or_none()


def search(repairs: list[Repair], q: str) -> list[Repair]:
    q = q.strip().lower()
    return [r for r in repairs if not q or any(q in (v or "").lower() for v in (
        r.device.model_name, r.device.serial_number, r.device.imei1, r.repair_code))]
