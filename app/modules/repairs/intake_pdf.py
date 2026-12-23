"""PDF A4 ใบตรวจรับและบันทึกสภาพเครื่อง — แบบเดียวกับหน้าเว็บ

- หน้าแรก: หัวเอกสาร (บริษัท ชื่อเอกสาร เลขล็อต ผู้ส่ง วันที่รับ จำนวนเครื่อง) + ตารางสรุป + ช่องลงชื่อ
- เครื่องละ 1 หน้า: แถบกรมท่า · 01 ข้อมูลจากผู้ส่ง · 02 ผลตรวจจากร้าน · 03 ภาพถ่าย 3 คอลัมน์ (ไม่เกิน 6 ภาพ)
- เครื่องเดียว: หัวเอกสาร + เครื่อง + ช่องลงชื่อ ในหน้าเดียว
"""
from __future__ import annotations

import io
from concurrent.futures import ThreadPoolExecutor

from fpdf.fonts import FontFace
from PIL import Image

from app.core.timeutil import format_thai_date
from app.modules.repairs.export import _Pdf
from app.modules.repairs.intake_report import Device, DocInfo, doc_info
from app.modules.repairs.intake_report import devices as load_devices
from app.modules.settings import companies as issuers
from app.services.storage import get_storage

PHOTOS = 6  # ภาพต่อเครื่องใน PDF (ที่เหลือดูได้ในลิงก์)
LEFT, WIDTH = 12, 186
NAVY, INK, GREY, LINE, SOFT, TILE = (31, 51, 82), (28, 43, 69), (95, 107, 122), (217, 221, 227), (244, 245, 247), (238, 240, 243)
COLS, GAP, TILE_H = 3, 4, 46
PAGE_END = 281  # ล่างสุดที่วาดได้ (เหนือท้ายกระดาษ)
TILE_W = (WIDTH - GAP * (COLS - 1)) / COLS
HEAD = FontFace(emphasis="BOLD", color=(255, 255, 255), fill_color=NAVY)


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


def _color(pdf: _Pdf, rgb: tuple) -> None:
    pdf.set_text_color(*rgb)


def _lines(pdf: _Pdf, text: str, w: float, most: int) -> list[str]:
    """ตัดข้อความเป็นบรรทัดตามความกว้าง (เกิน most บรรทัด → ตัดท้ายด้วย …)"""
    lines = pdf.multi_cell(w, 5, text or "-", dry_run=True, output="LINES") or ["-"]
    if len(lines) > most:
        lines = lines[:most]
        lines[-1] = lines[-1][:-2].rstrip() + "…"
    return lines


def _received(info: DocInfo) -> str:
    if not info.first:
        return "-"
    if info.first == info.last:
        return format_thai_date(info.first)
    return f"{format_thai_date(info.first)} – {format_thai_date(info.last)}"


def _head(pdf: _Pdf, company, customer, info: DocInfo, logo) -> None:
    """หัวเอกสารเต็ม (หน้าแรก)"""
    top = pdf.get_y()
    right = LEFT + WIDTH
    if info.lot_no:  # กล่องเลขล็อตมุมขวา
        right -= 24
        pdf.set_draw_color(197, 203, 211)
        pdf.rect(right + 2, top, 22, 16)
        pdf.set_xy(right + 2, top + 1.5)
        pdf.set_font("Sarabun", size=8)
        _color(pdf, GREY)
        pdf.cell(22, 4, "ล็อตที่", align="C")
        pdf.set_xy(right + 2, top + 6)
        pdf.set_font("Sarabun", "B", 15)
        _color(pdf, INK)
        pdf.cell(22, 8, info.lot_no[:6], align="C")
    if logo:
        data, w, h = logo
        scale = min(30 / w, 14 / h)
        pdf.image(data, x=right - w * scale, y=top + 1, w=w * scale, h=h * scale)
        right -= 32
    pdf.set_xy(LEFT, top)
    pdf.set_font("Sarabun", size=9)
    _color(pdf, GREY)
    pdf.cell(right - LEFT, 4.5, company.name or "", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Sarabun", "B", 17)
    _color(pdf, INK)
    pdf.cell(right - LEFT, 8.5, "ใบตรวจรับและบันทึกสภาพเครื่อง", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Sarabun", size=7.5)
    _color(pdf, GREY)
    pdf.cell(right - LEFT, 4, "DEVICE RECEIVING & INSPECTION REPORT", new_x="LMARGIN", new_y="NEXT")
    y = max(pdf.get_y(), top + 16) + 3
    pdf.set_draw_color(*NAVY)
    pdf.set_line_width(0.6)
    pdf.line(LEFT, y, LEFT + WIDTH, y)
    pdf.set_line_width(0.2)
    fields = (("ผู้ส่ง / Supplier", customer.full_name), ("วันที่รับเครื่อง", _received(info)),
              ("รายการอ้างอิง", info.lot_ref or "-"), ("จำนวนเครื่องที่รับ", f"{info.total} เครื่อง"))
    y += 3
    for i, (label, value) in enumerate(fields):
        x = LEFT + (i % 2) * (WIDTH / 2)
        row_y = y + (i // 2) * 11
        pdf.set_xy(x, row_y)
        pdf.set_font("Sarabun", size=8)
        _color(pdf, GREY)
        pdf.cell(WIDTH / 2 - 4, 4, label)
        pdf.set_xy(x, row_y + 4)
        pdf.set_font("Sarabun", "B", 10.5)
        _color(pdf, INK)
        pdf.cell(WIDTH / 2 - 4, 5.5, (value or "-")[:70])
    pdf.set_y(y + 24)


def _mini_head(pdf: _Pdf, company, info: DocInfo) -> None:
    """หัวกระดาษหน้าเครื่อง (ย่อ)"""
    pdf.set_font("Sarabun", size=8)
    _color(pdf, GREY)
    left = " · ".join(x for x in (company.name, "ใบตรวจรับและบันทึกสภาพเครื่อง") if x)
    pdf.cell(WIDTH * .7, 5, left[:90])
    pdf.cell(WIDTH * .3, 5, (info.lot_ref or "")[:40], align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.set_draw_color(*LINE)
    pdf.line(LEFT, pdf.get_y() + 1, LEFT + WIDTH, pdf.get_y() + 1)
    pdf.set_y(pdf.get_y() + 4)


def _section(pdf: _Pdf, no: str, title: str, right: str | None = None) -> None:
    pdf.set_y(pdf.get_y() + 3)
    pdf.set_font("Sarabun", "B", 11)
    _color(pdf, GREY)
    if no:
        pdf.cell(7, 6, no)
    _color(pdf, INK)
    pdf.cell(WIDTH - (7 if no else 0) - 30, 6, title)
    if right:
        pdf.set_font("Sarabun", size=8.5)
        _color(pdf, GREY)
        pdf.cell(30, 6, right, align="R")
    pdf.ln(7)


def _row(pdf: _Pdf, label: str, text: str | None, most: int) -> None:
    """ป้ายสีเทา + ข้อความ เส้นคั่นบาง ๆ ด้านล่าง"""
    label_w, w = 34, WIDTH - 34
    pdf.set_font("Sarabun", size=10)
    lines = _lines(pdf, text, w, most)
    y = pdf.get_y()
    pdf.set_xy(LEFT, y + 1)
    pdf.set_font("Sarabun", size=9)
    _color(pdf, GREY)
    pdf.cell(label_w, 5, label)
    pdf.set_font("Sarabun", size=10)
    _color(pdf, INK)
    for i, line in enumerate(lines):
        pdf.set_xy(LEFT + label_w, y + 1 + i * 5)
        pdf.cell(w, 5, line)
    y += len(lines) * 5 + 2.5
    pdf.set_draw_color(230, 233, 238)
    pdf.line(LEFT, y, LEFT + WIDTH, y)
    pdf.set_y(y)


def _device(pdf: _Pdf, n: int, total: int, d: Device, photos: dict) -> None:
    r, dev = d.repair, d.repair.device
    # แถบกรมท่า
    y = pdf.get_y()
    pdf.set_fill_color(*NAVY)
    pdf.rect(LEFT, y, WIDTH, 9, style="F")
    pdf.set_xy(LEFT + 3, y + 1.5)
    pdf.set_font("Sarabun", "B", 11)
    _color(pdf, (255, 255, 255))
    name = " ".join(x for x in (dev.model_name, dev.capacity, dev.color) if x)
    pdf.cell(WIDTH - 30, 6, f"รายการที่ {n:02d} — {name}"[:80])
    pdf.set_font("Sarabun", size=9)
    pdf.cell(24, 6, f"{n:02d} / {total:02d}", align="R")
    pdf.set_xy(LEFT, y + 11)
    ids = [("รหัสอ้างอิงเครื่อง", r.repair_code), ("SN", dev.serial_number), ("IMEI", dev.imei1)]
    for label, value in ids:
        if not value:
            continue
        pdf.set_font("Sarabun", size=9)
        _color(pdf, GREY)
        pdf.cell(pdf.get_string_width(label) + 2, 5, label)
        pdf.set_font("Sarabun", "B", 10)
        _color(pdf, INK)
        pdf.cell(pdf.get_string_width(value) + 8, 5, value)
    pdf.ln(5)
    if r.lot_text:  # ล็อต + ลำดับตามชีตที่นำเข้า (บรรทัดของตัวเอง กันล้นบรรทัดเลขอ้างอิง)
        pdf.set_x(LEFT)
        pdf.set_font("Sarabun", size=9)
        _color(pdf, GREY)
        pdf.cell(pdf.get_string_width("ล็อต / ลำดับ") + 2, 5, "ล็อต / ลำดับ")
        pdf.set_font("Sarabun", "B", 10)
        _color(pdf, INK)
        pdf.cell(0, 5, r.lot_text[:80], new_x="LMARGIN", new_y="NEXT")

    _section(pdf, "01", "ข้อมูลที่ได้รับแจ้งจากผู้ส่ง")
    _row(pdf, "อาการที่แจ้ง", d.symptom, 3)
    _row(pdf, "หมายเหตุ", d.told_note, 2)

    _section(pdf, "02", "ผลการตรวจสอบจากร้าน")
    found = d.found[:8]
    if len(d.found) > 8:
        found[-1] = ", ".join(d.found[7:])
    pdf.set_draw_color(*LINE)
    if found:
        for i, text in enumerate(found, 1):
            pdf.set_font("Sarabun", size=10)
            lines = _lines(pdf, text, WIDTH - 14, 2)
            h = len(lines) * 5 + 2.5
            y = pdf.get_y()
            pdf.rect(LEFT, y, WIDTH, h)
            pdf.set_xy(LEFT + 2, y + 1.25)
            pdf.set_font("Sarabun", size=8)
            _color(pdf, (138, 147, 160))
            pdf.cell(9, 5, f"{i:02d}")
            pdf.set_font("Sarabun", size=10)
            _color(pdf, INK)
            for k, line in enumerate(lines):
                pdf.set_xy(LEFT + 12, y + 1.25 + k * 5)
                pdf.cell(WIDTH - 14, 5, line)
            pdf.set_y(y + h)
    else:
        pdf.set_font("Sarabun", size=10)
        _color(pdf, GREY)
        pdf.cell(WIDTH, 6, "ไม่พบรายการเพิ่มเติม", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Sarabun", size=10)
    note = _lines(pdf, " / ".join(d.notes), WIDTH - 8, 3)
    y = pdf.get_y() + 2.5
    pdf.set_fill_color(*SOFT)
    pdf.rect(LEFT, y, WIDTH, 6.5 + len(note) * 5, style="F")
    pdf.set_xy(LEFT + 4, y + 1.2)
    pdf.set_font("Sarabun", size=8)
    _color(pdf, GREY)
    pdf.cell(WIDTH - 8, 4.5, "หมายเหตุเพิ่มเติมจากผู้ตรวจสอบ")
    pdf.set_font("Sarabun", size=10)
    _color(pdf, INK)
    for k, line in enumerate(note):
        pdf.set_xy(LEFT + 4, y + 5.5 + k * 5)
        pdf.cell(WIDTH - 8, 5, line)
    pdf.set_y(y + 6.5 + len(note) * 5)

    videos = len(d.media) - len(d.photos)
    count = " · ".join(x for x in (f"{len(d.photos)} ภาพ" if d.photos else "", f"วิดีโอ {videos}" if videos else "") if x)
    _section(pdf, "03", "ภาพถ่ายประกอบการตรวจรับ", count or None)
    shown = [(i, photos.get(m.id)) for i, m in enumerate(d.photos[:PHOTOS], 1)]
    if not shown:
        pdf.set_font("Sarabun", size=10)
        _color(pdf, GREY)
        pdf.cell(WIDTH, 6, "ไม่มีภาพถ่าย", new_x="LMARGIN", new_y="NEXT")
        return
    pdf.set_draw_color(*LINE)
    pdf.line(LEFT, pdf.get_y() - 0.5, LEFT + WIDTH, pdf.get_y() - 0.5)
    top = pdf.get_y() + 1.5
    fit = int((PAGE_END - top) // (TILE_H + 8))  # ข้อความยาว → ภาพเหลือแถวเดียว / ไม่พอเลยก็ขึ้นหน้าใหม่
    if fit < 1:
        pdf.add_page()
        top, fit = pdf.get_y(), 2
    cut = len(shown) > fit * COLS
    shown = shown[:fit * COLS]
    for k, (no, photo) in enumerate(shown):
        x = LEFT + (k % COLS) * (TILE_W + GAP)
        y = top + (k // COLS) * (TILE_H + 8)
        pdf.set_fill_color(*TILE)
        pdf.set_draw_color(225, 228, 232)
        pdf.rect(x, y, TILE_W, TILE_H, style="DF")
        if photo:
            data, w, h = photo
            scale = min(TILE_W / w, TILE_H / h)
            pdf.image(data, x=x + (TILE_W - w * scale) / 2, y=y + (TILE_H - h * scale) / 2, w=w * scale, h=h * scale)
        pdf.set_xy(x, y + TILE_H + 0.5)
        pdf.set_font("Sarabun", size=8)
        _color(pdf, GREY)
        pdf.cell(TILE_W, 4.5, f"ภาพที่ {no}", align="C")
    rows = (len(shown) + COLS - 1) // COLS
    pdf.set_y(top + rows * (TILE_H + 8))
    if cut or len(d.photos) > PHOTOS or videos:
        pdf.set_font("Sarabun", size=8.5)
        _color(pdf, GREY)
        pdf.cell(WIDTH, 5, "ภาพและวิดีโอทั้งหมดดูได้ในลิงก์เอกสาร", new_x="LMARGIN", new_y="NEXT")


def _signs(pdf: _Pdf, bottom: bool = False) -> None:
    """ช่องลงชื่อผู้ตรวจรับ / ผู้รับทราบ (bottom = ชิดท้ายหน้า)"""
    y = max(pdf.get_y() + 10, 262) if bottom else pdf.get_y() + 16
    if y > 268:
        pdf.add_page()
        y = 40
    _color(pdf, INK)
    for i, label in enumerate(("ผู้ตรวจรับ", "ผู้รับทราบ")):
        x = LEFT + 10 + i * (WIDTH / 2)
        w = WIDTH / 2 - 20
        pdf.set_draw_color(*GREY)
        pdf.set_dash_pattern(dash=0.6, gap=0.8)
        pdf.line(x, y + 8, x + w, y + 8)
        pdf.set_dash_pattern()
        pdf.set_xy(x, y + 9)
        pdf.set_font("Sarabun", size=10)
        pdf.cell(w, 5, label, align="C")
        pdf.set_xy(x, y + 14)
        pdf.set_font("Sarabun", size=8.5)
        _color(pdf, GREY)
        pdf.cell(w, 4.5, "วันที่ ......../......../........", align="C")
        _color(pdf, INK)


def build(repairs: list) -> bytes:
    """repairs ต้องไม่ว่าง และเป็นบริษัทเดียวกัน (intake_report.pick / link_repairs)"""
    items, info = load_devices(repairs), doc_info(repairs)
    company, customer = issuers.for_document(None), repairs[0].customer
    photos = _photos(items)
    logo = _jpeg(issuers.logo_bytes(company.logo_key) or b"")
    pdf = _Pdf("ใบตรวจรับและบันทึกสภาพเครื่อง" + (f" {info.lot_ref}" if info.lot_ref else ""))
    pdf.add_page()
    _head(pdf, company, customer, info, logo)
    if len(items) == 1:
        pdf.set_auto_page_break(False)
        _device(pdf, 1, 1, items[0], photos)
        _signs(pdf, bottom=True)
        return bytes(pdf.output())

    _section(pdf, "", "สรุปรายการเครื่อง")
    pdf.set_font("Sarabun", size=9)
    _color(pdf, INK)
    pdf.set_draw_color(*LINE)
    with pdf.table(width=WIDTH, col_widths=(9, 37, 37, 45, 45, 13), headings_style=HEAD, line_height=4.8, padding=1,
                   borders_layout="HORIZONTAL_LINES", text_align=("CENTER", "LEFT", "LEFT", "LEFT", "LEFT", "CENTER")) as t:
        t.row(("#", "รุ่น", "SN / IMEI", "อาการที่แจ้ง", "ร้านตรวจพบ", "ภาพ"))
        for n, d in enumerate(items, 1):
            dev = d.repair.device
            t.row((f"{n:02d}", " ".join(x for x in (dev.model_name, dev.capacity) if x),
                   dev.serial_number or dev.imei1 or "-", (d.symptom or "-")[:160], ", ".join(d.found)[:160] or "-",
                   str(len(d.photos) or "-")))
    _signs(pdf)
    pdf.set_auto_page_break(False)
    for n, d in enumerate(items, 1):
        pdf.add_page()
        _mini_head(pdf, company, info)
        _device(pdf, n, len(items), d, photos)
    return bytes(pdf.output())
