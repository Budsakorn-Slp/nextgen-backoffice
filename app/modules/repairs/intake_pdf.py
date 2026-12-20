"""PDF A4 ใบตรวจรับเครื่อง: หน้าสรุปรายการ + หน้าละ 2 เครื่อง (กรอบบน = ที่แจ้งมา, กรอบล่าง = ที่ร้านตรวจ)"""
from __future__ import annotations

import io
from concurrent.futures import ThreadPoolExecutor

from PIL import Image

from app.core.timeutil import format_thai_date
from app.modules.repairs.export import HEAD, _Pdf
from app.modules.repairs.intake_report import Device, lot_title
from app.modules.repairs.intake_report import devices as load_devices
from app.modules.settings import companies as issuers
from app.services.storage import get_storage

PHOTOS = 4  # รูปต่อเครื่องใน PDF (รูปที่เหลือดูได้ในลิงก์)
LEFT, WIDTH, BLOCK, BOX = 12, 186, 133, 38
BLUE, BLUE_LINE, LINE = (234, 244, 255), (170, 208, 245), (138, 144, 173)


def _jpeg(raw: bytes) -> tuple[io.BytesIO, int, int] | None:
    """ย่อรูปเป็น JPEG (fpdf ฝังตรง ๆ ไฟล์เล็ก) — พื้นโปร่งใสเป็นสีขาว"""
    try:
        with Image.open(io.BytesIO(raw)) as src:
            img = src.convert("RGBA")
            img.thumbnail((480, 480))
            flat = Image.new("RGB", img.size, "white")
            flat.paste(img, mask=img.getchannel("A"))
            out = io.BytesIO()
            flat.save(out, "JPEG", quality=78)
            out.seek(0)
            return out, flat.width, flat.height
    except Exception:  # noqa: BLE001 — รูปเสีย → ข้าม ไม่ให้ทั้งเอกสารพัง
        return None


def _photos(items: list[Device]) -> dict[int, tuple]:
    storage = get_storage()
    wanted = [(m.id, m.thumb_key or m.storage_key) for d in items for m in d.photos[:PHOTOS]]

    def load(one):
        try:
            return one[0], _jpeg(storage.open(one[1]))
        except Exception:  # noqa: BLE001 — ไฟล์หาย → ข้าม
            return one[0], None

    with ThreadPoolExecutor(max_workers=8) as pool:
        return {k: v for k, v in pool.map(load, wanted) if v}


def _field(pdf: _Pdf, label: str, text: str | None, most: int) -> None:
    """ป้ายตัวหนา + ข้อความหลายบรรทัด (เกิน most บรรทัด → ตัดด้วย …)"""
    x, label_w, w = LEFT + 7, 29, WIDTH - 14 - 29
    pdf.set_x(x)
    pdf.set_font("Sarabun", "B", 10)
    pdf.cell(label_w, 5, label)
    pdf.set_font("Sarabun", size=10)
    lines = pdf.multi_cell(w, 5, text or "-", dry_run=True, output="LINES") or ["-"]
    if len(lines) > most:
        lines = lines[:most]
        lines[-1] = lines[-1][:-2].rstrip() + "…"
    for line in lines:
        pdf.set_x(x + label_w)
        pdf.cell(w, 5, line, new_x="LMARGIN", new_y="NEXT")


def _box_title(pdf: _Pdf, y: float, text: str) -> None:
    pdf.set_xy(LEFT + 7, y + 2)
    pdf.set_font("Sarabun", "B", 11)
    pdf.cell(0, 6, text, new_x="LMARGIN", new_y="NEXT")


def _device(pdf: _Pdf, n: int, d: Device, photos: dict, top: float) -> None:
    r, dev = d.repair, d.repair.device
    pdf.set_draw_color(215, 219, 232)
    pdf.rect(LEFT, top, WIDTH, BLOCK - 4)
    pdf.set_xy(LEFT + 4, top + 3)
    pdf.set_font("Sarabun", "B", 12)
    title = " · ".join(x for x in (dev.model_name, dev.capacity, dev.color) if x)
    pdf.cell(WIDTH - 45, 6, f"{n}. {title}"[:75])
    pdf.set_font("Sarabun", size=9)
    pdf.cell(37, 6, f"รับ {format_thai_date(r.received_at)}", align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.set_x(LEFT + 4)
    ids = [f"SN {dev.serial_number}" if dev.serial_number else "", f"IMEI {dev.imei1}" if dev.imei1 else "", r.repair_code]
    pdf.cell(WIDTH - 8, 5, " · ".join(x for x in ids if x))

    y = top + 16  # กรอบบน: ที่บริษัทแจ้งมา
    pdf.set_fill_color(*BLUE)
    pdf.set_draw_color(*BLUE_LINE)
    pdf.rect(LEFT + 4, y, WIDTH - 8, 34, style="DF")
    _box_title(pdf, y, "ข้อมูลที่แจ้งมา")
    _field(pdf, "อาการ", d.symptom, 3)
    _field(pdf, "หมายเหตุ", d.told_note, 2)

    y += 36  # กรอบล่าง: ที่ร้านตรวจ
    pdf.set_draw_color(*LINE)
    pdf.rect(LEFT + 4, y, WIDTH - 8, top + BLOCK - 8 - y)
    _box_title(pdf, y, "ร้านตรวจเช็กอีกครั้ง")
    _field(pdf, "อาการที่ตรวจพบ", ", ".join(d.found), 2)
    _field(pdf, "หมายเหตุ", " / ".join(d.notes), 2)
    shown = [photos[m.id] for m in d.photos[:PHOTOS] if m.id in photos]
    videos = len(d.media) - len(d.photos)
    total = " · ".join(x for x in (f"{len(d.photos)} รูป" if d.photos else "", f"วิดีโอ {videos} ไฟล์" if videos else "") if x)
    hidden = bool(videos) or len(d.photos) > len(shown)
    _field(pdf, "รูปภาพ", total + (" (ดูทั้งหมดได้ในลิงก์)" if hidden else ""), 1)
    y0 = pdf.get_y() + 0.5
    for i, (data, w, h) in enumerate(shown):
        scale = min(BOX / w, BOX / h)
        pdf.image(data, x=LEFT + 8 + i * (BOX + 4), y=y0, w=w * scale, h=h * scale)


def build(repairs: list) -> bytes:
    """repairs ต้องไม่ว่าง และเป็นบริษัทเดียวกัน (intake_report.pick / link_repairs)"""
    items, lot = load_devices(repairs), lot_title(repairs)
    company, customer = issuers.for_document(None), repairs[0].customer
    photos = _photos(items)
    pdf = _Pdf("ใบตรวจรับเครื่อง" + (f" {lot}" if lot else ""))
    pdf.add_page()
    logo = _jpeg(issuers.logo_bytes(company.logo_key) or b"")
    if logo:
        data, w, h = logo
        scale = min(34 / w, 16 / h)
        pdf.image(data, x=LEFT + WIDTH - w * scale, y=11, w=w * scale, h=h * scale)
    pdf.heading("ใบตรวจรับเครื่อง", "\n".join(x for x in (
        company.name, f"ถึง: {customer.full_name}", lot, f"จำนวน {len(items)} เครื่อง") if x))
    if len(items) == 1:
        pdf.set_auto_page_break(False)
        _device(pdf, 1, items[0], photos, pdf.get_y() + 2)
        return bytes(pdf.output())
    pdf.set_font("Sarabun", size=9)
    with pdf.table(width=WIDTH, col_widths=(9, 37, 37, 45, 45, 13), headings_style=HEAD, line_height=4.8, padding=1,
                   text_align=("CENTER", "LEFT", "LEFT", "LEFT", "LEFT", "CENTER")) as t:
        t.row(("#", "รุ่น", "SN / IMEI", "แจ้งมา", "ร้านตรวจพบ", "รูป"))
        for n, d in enumerate(items, 1):
            dev = d.repair.device
            t.row((str(n), " ".join(x for x in (dev.model_name, dev.capacity) if x), dev.serial_number or dev.imei1 or "-",
                   (d.symptom or "-")[:160], ", ".join(d.found)[:160] or "-", str(len(d.photos) or "-")))
    if pdf.get_y() > 255:
        pdf.add_page()
    pdf.set_y(pdf.get_y() + 18)
    pdf.set_font("Sarabun", size=10)
    for label in ("ผู้ตรวจรับ", "ผู้รับทราบ"):
        pdf.cell(WIDTH / 2, 6, f"ลงชื่อ ........................................ {label}", align="C")
    pdf.set_auto_page_break(False)
    for i, d in enumerate(items):
        if i % 2 == 0:
            pdf.add_page()
        _device(pdf, i + 1, d, photos, 12 + (i % 2) * BLOCK)
    return bytes(pdf.output())
