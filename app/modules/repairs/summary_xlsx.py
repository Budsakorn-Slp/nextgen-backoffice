"""ใบสรุปรายการซ่อมเป็นไฟล์ Excel (.xlsx) จัดหน้าแบบแผ่น A4 เดียวกับหน้าตัวอย่าง

เขียนไฟล์ .xlsx เอง (zip + XML) ไม่ต้องพึ่งไลบรารีเพิ่ม:
หัวกระดาษ (กิจการ / ชื่อเอกสาร / เลขที่) → ลูกค้า + สถานะงาน → ตารางตามคอลัมน์ที่เลือก
→ ยอดรวม + จำนวนเงินตัวอักษร + หมายเหตุ → ช่องลงชื่อ 3 ช่อง
ตั้งค่าพิมพ์ A4 แนวตั้ง ย่อให้พอดีความกว้างหน้า หัวตารางซ้ำทุกหน้า ไม่แสดงเส้นตาราง
"""
from __future__ import annotations

import io
import math
import zipfile
from datetime import date
from decimal import Decimal
from xml.sax.saxutils import escape

from app.core.timeutil import format_thai_date
from app.modules.repairs import summary as sm

SHEET_NAME = "ใบสรุปรายการซ่อม"
FONT = "Tahoma"
INK, MUTED, LINE = "FF1F2333", "FF6B7085", "FFD9DBE5"

# ---------------------------------------------------------------- styles.xml (ลำดับ = เลข style ที่ใช้ในเซลล์)
_FONTS = [  # (ขนาด, ตัวหนา, สี, ชื่อฟอนต์)
    (10, False, INK, FONT),        # 0 ปกติ
    (10, True, INK, FONT),         # 1 ตัวหนา
    (18, True, INK, FONT),         # 2 ชื่อเอกสาร
    (9, False, MUTED, FONT),       # 3 ตัวเล็กสีเทา
    (8, True, MUTED, FONT),        # 4 ป้ายหัวข้อ
    (12, True, "FFFFFFFF", FONT),  # 5 โลโก้
    (8, False, INK, "Consolas"),   # 6 SN / IMEI
    (11, True, INK, FONT),         # 7 ยอดสุทธิ
    (12, True, INK, FONT),         # 8 ชื่อกิจการ
]
_FILLS = [None, "gray125", "FFEEF0F6", "FFF4F5F9", INK]  # 0-1 ค่าบังคับของ Excel
_BORDERS = [  # {ด้าน: (แบบเส้น, สี)}
    {},                                                         # 0
    {"top": ("thin", "FFC9CCD9"), "bottom": ("thin", "FFC9CCD9")},  # 1 หัวตาราง
    {"bottom": ("thin", "FFE4E6EE")},                           # 2 แถวข้อมูล
    {"top": ("thin", INK), "bottom": ("double", INK)},          # 3 ยอดสุทธิ
    {"bottom": ("medium", INK)},                                # 4 เส้นใต้หัวกระดาษ
    {"top": ("dotted", "FF444A5E")},                            # 5 เส้นลงชื่อ
    {"bottom": ("thin", LINE)},                                 # 6 เส้นคั่นบาง
]
MONEY = 164  # numFmtId ของ #,##0.00
_XF = {  # ชื่อ: (font, fill, border, numFmt, แนวนอน, แนวตั้ง, ตัดบรรทัด)
    "text": (0, 0, 0, 0, None, "top", True),
    "bold": (1, 0, 0, 0, None, "top", True),
    "company": (8, 0, 0, 0, None, "top", True),
    "title": (2, 0, 0, 0, "right", "top", False),
    "muted": (3, 0, 0, 0, None, "top", True),
    "muted_r": (3, 0, 0, 0, "right", "top", False),
    "meta_v": (1, 0, 0, 0, "right", "top", False),
    "label": (4, 0, 0, 0, None, "bottom", False),
    "head": (1, 2, 1, 0, None, "center", True),
    "head_c": (1, 2, 1, 0, "center", "center", True),
    "head_r": (1, 2, 1, 0, "right", "center", True),
    "cell": (0, 0, 2, 0, None, "top", True),
    "cell_c": (0, 0, 2, 0, "center", "top", True),
    "cell_r": (0, 0, 2, 0, "right", "top", True),
    "cell_mono": (6, 0, 2, 49, None, "top", True),
    "cell_money": (0, 0, 2, MONEY, "right", "top", False),
    "tot_l": (0, 0, 0, 0, None, "center", False),
    "tot_v": (0, 0, 0, MONEY, "right", "center", False),
    "grand_l": (7, 0, 3, 0, None, "center", False),
    "grand_v": (7, 0, 3, MONEY, "right", "center", False),
    "words": (1, 3, 0, 0, None, "center", True),
    "rule": (0, 0, 4, 0, None, None, False),
    "rule_thin": (0, 0, 6, 0, None, None, False),
    "sign": (0, 0, 5, 0, "center", "top", False),
    "muted_c": (3, 0, 0, 0, "center", "top", False),
    "logo": (5, 4, 0, 0, "center", "center", False),
    "empty": (3, 0, 2, 0, "center", "center", False),
}
_XF_ID = {name: i + 1 for i, name in enumerate(_XF)}  # 0 = ค่าเริ่มต้นของ Excel


def _styles_xml() -> str:
    fonts = "".join(
        f'<font>{"<b/>" if bold else ""}<sz val="{size}"/><color rgb="{color}"/><name val="{name}"/></font>'
        for size, bold, color, name in _FONTS)
    fills = "".join(
        '<fill><patternFill patternType="none"/></fill>' if f is None
        else '<fill><patternFill patternType="gray125"/></fill>' if f == "gray125"
        else f'<fill><patternFill patternType="solid"><fgColor rgb="{f}"/><bgColor indexed="64"/></patternFill></fill>'
        for f in _FILLS)

    def side(b, name):
        if name not in b:
            return f"<{name}/>"
        style, color = b[name]
        return f'<{name} style="{style}"><color rgb="{color}"/></{name}>'
    borders = "".join(f"<border>{side(b, 'left')}{side(b, 'right')}{side(b, 'top')}{side(b, 'bottom')}<diagonal/></border>"
                      for b in _BORDERS)
    xfs = ['<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>']
    for font, fill, border, fmt, h, v, wrap in _XF.values():
        attrs = "".join(f' {k}="{val}"' for k, val in (("horizontal", h), ("vertical", v)) if val)
        align = f'<alignment{attrs}{" wrapText=\"1\"" if wrap else ""}/>'
        xfs.append(f'<xf numFmtId="{fmt}" fontId="{font}" fillId="{fill}" borderId="{border}" xfId="0" '
                   f'applyFont="1" applyFill="1" applyBorder="1" applyNumberFormat="1" applyAlignment="1">{align}</xf>')
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<numFmts count="1"><numFmt numFmtId="{MONEY}" formatCode="#,##0.00"/></numFmts>'
            f'<fonts count="{len(_FONTS)}">{fonts}</fonts><fills count="{len(_FILLS)}">{fills}</fills>'
            f'<borders count="{len(_BORDERS)}">{borders}</borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            f'<cellXfs count="{len(xfs)}">{"".join(xfs)}</cellXfs>'
            '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
            '</styleSheet>')


# ---------------------------------------------------------------- แผ่นงาน
def _col(c: int) -> str:
    s = ""
    c += 1
    while c:
        c, r = divmod(c - 1, 26)
        s = chr(65 + r) + s
    return s


class _Sheet:
    def __init__(self, ncols: int, widths: list[float]):
        self.ncols, self.widths = ncols, widths
        self.cells: dict[tuple[int, int], tuple[object, str]] = {}
        self.merges: list[str] = []
        self.heights: dict[int, float] = {}
        self.row = 0

    def put(self, r: int, c: int, value, style: str = "text", span: int = 1):
        self.cells[(r, c)] = (value, style)
        for extra in range(c + 1, c + span):  # เซลล์ที่ถูกรวม ใส่ style เดียวกันให้เส้นขอบต่อเนื่อง
            self.cells.setdefault((r, extra), (None, style))
        if span > 1:
            self.merges.append(f"{_col(c)}{r + 1}:{_col(c + span - 1)}{r + 1}")

    def fit(self, r: int, texts: list[tuple[str, float]], line: float = 13.5, minimum: float = 15):
        """ประมาณความสูงแถวจากข้อความที่ตัดบรรทัด (Excel ไม่คำนวณให้เองตอนเปิดไฟล์)"""
        lines = 1
        for text, width in texts:
            per_line = max(4, int(width * 0.85))  # ภาษาไทยกว้างกว่าที่ Excel นับ
            lines = max(lines, sum(max(1, math.ceil(len(part) / per_line)) for part in str(text).split("\n")))
        self.heights[r] = max(self.heights.get(r, 0), minimum, lines * line + 3)

    def xml(self, header_row: int, drawing: bool = False) -> str:
        rows: dict[int, list[str]] = {}
        for (r, c), (value, style) in sorted(self.cells.items()):
            ref, s = f"{_col(c)}{r + 1}", _XF_ID[style]
            if value is None or value == "":
                cell = f'<c r="{ref}" s="{s}"/>'
            elif isinstance(value, (int, float, Decimal)):
                cell = f'<c r="{ref}" s="{s}"><v>{value}</v></c>'
            else:
                text = escape(str(value)).replace("\n", "&#10;")
                cell = f'<c r="{ref}" s="{s}" t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>'
            rows.setdefault(r, []).append(cell)
        for r in self.heights:
            rows.setdefault(r, [])
        data = "".join(
            f'<row r="{r + 1}"' + (f' ht="{self.heights[r]:.1f}" customHeight="1"' if r in self.heights else "")
            + f'>{"".join(cells)}</row>' for r, cells in sorted(rows.items()))
        cols = "".join(f'<col min="{i + 1}" max="{i + 1}" width="{w:.2f}" customWidth="1"/>'
                       for i, w in enumerate(self.widths))
        merges = (f'<mergeCells count="{len(self.merges)}">'
                  + "".join(f'<mergeCell ref="{m}"/>' for m in self.merges) + "</mergeCells>") if self.merges else ""
        return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                '<sheetPr><pageSetUpPr fitToPage="1"/></sheetPr>'
                '<sheetViews><sheetView workbookViewId="0" showGridLines="0" view="pageLayout"/></sheetViews>'
                '<sheetFormatPr defaultRowHeight="15"/>'
                f'<cols>{cols}</cols><sheetData>{data}</sheetData>{merges}'
                '<printOptions horizontalCentered="1"/>'
                '<pageMargins left="0.45" right="0.45" top="0.55" bottom="0.6" header="0.3" footer="0.3"/>'
                '<pageSetup paperSize="9" orientation="portrait" fitToWidth="1" fitToHeight="0"/>'
                '<headerFooter><oddFooter>&amp;R&amp;8หน้า &amp;P/&amp;N</oddFooter></headerFooter>'
                + ('<drawing r:id="rId1"/>' if drawing else '')
                + 
                '</worksheet>')


def _logo_size(png: bytes) -> tuple[int, int] | None:
    """ขนาดโลโก้ในแผ่นงาน (พิกเซล) — สูงไม่เกิน 52 กว้างไม่เกิน 190; อ่านรูปไม่ได้ = ไม่ฝัง"""
    from PIL import Image
    try:
        with Image.open(io.BytesIO(png)) as img:
            w, h = img.size
    except Exception:  # noqa: BLE001
        return None
    scale = min(52 / h, 190 / w, 1.0)
    return max(1, int(w * scale)), max(1, int(h * scale))


def build(s: sm.Summary, company, status_text: str, today: date, logo: bytes | None = None) -> bytes:
    o = s.options
    cols, rows = sm.table(s)
    n = len(cols)
    total_w = 92.0  # ความกว้างรวม (หน่วยตัวอักษรของ Excel) ≈ หน้า A4 แนวตั้ง
    scale = total_w / sum(c.width for c in cols)
    minimum = {"no": 6.5, "closed": 11.5, "received": 11.5, "price": 15.0, "sn": 17.0}  # ไม่ให้วันที่ / ยอดเงินถูกตัด
    widths = [max(minimum.get(c.key, 8.0), c.width * scale) for c in cols]
    sh = _Sheet(n, widths)
    left = max(1, math.ceil(n / 2))  # ครึ่งซ้าย = กิจการ / ลูกค้า, ครึ่งขวา = ชื่อเอกสาร / สถานะ
    right = n - left
    right_w = sum(widths[left:]) or widths[-1]

    # ---- หัวกระดาษ
    r = 0
    logo_px = _logo_size(logo) if logo else None
    if logo_px:  # โลโก้บริษัทลอยบนแถวแรก ชื่อบริษัทอยู่แถวถัดไป
        sh.put(r, 0, None, "text")
    else:
        sh.put(r, 0, "NG", "logo")  # ไม่มีโลโก้ = ตัวอักษร NG
        if company.get("name") and left > 1:
            sh.put(r, 1, company.get("name"), "company", left - 1)
    sh.put(r, left, o.title, "title", right) if right else None
    sh.heights[r] = max(30, logo_px[1] * 0.75 + 6) if logo_px else 30
    r += 1
    if logo_px and company.get("name"):
        sh.put(r, 0, company.get("name"), "company", left)
        sh.heights[r] = 18
    sh.put(r, left, o.subtitle.upper(), "muted_r", right) if right and o.subtitle else None
    info = [x for x in (company.get("address"), company.get("phone") and f"โทร {company.get('phone')}",
                        company.get("tax_id") and f"เลขประจำตัวผู้เสียภาษี {company.get('tax_id')}") if x]
    meta = [("เลขที่", o.doc_no), ("วันที่ออก", format_thai_date(today)), (sm.period_label(s), o.period()),
            ("จำนวนเครื่อง", f"{len(s.rows)} เครื่อง")]
    for i in range(max(len(info), len(meta))):
        rr = r + 1 + i
        if i < len(info):
            sh.put(rr, 0, info[i], "muted", left)
            sh.fit(rr, [(info[i], sum(widths[:left]))], line=12)
        if i < len(meta) and right:
            label, value = meta[i]
            if right >= 3:  # ค่า (เลขที่ / ช่วงวันที่) กว้าง 2 คอลัมน์ ไม่ถูกตัด
                sh.put(rr, left, label, "muted_r", right - 2)
                sh.put(rr, n - 2, value, "meta_v", 2)
            elif right == 2:
                sh.put(rr, left, label, "muted_r")
                sh.put(rr, n - 1, value, "meta_v")
            else:
                sh.put(rr, left, f"{label}  {value}", "meta_v")
            sh.fit(rr, [(value, right_w / 2)], line=12)
    r = r + 1 + max(len(info), len(meta))
    for c in range(n):
        sh.put(r, c, None, "rule")
    sh.heights[r] = 6
    r += 2

    # ---- ลูกค้า / สถานะงาน
    sh.put(r, 0, "ลูกค้า", "label", left)
    if right:
        sh.put(r, left, "สถานะงาน", "label", right)
    r += 1
    sh.put(r, 0, s.customer.full_name if s.customer else "ทุกบริษัท", "bold", left)
    if right:
        sh.put(r, left, status_text, "text", right)
    for line in sm.customer_lines(s.customer):
        r += 1
        sh.put(r, 0, line, "text", left)
        sh.fit(r, [(line, sum(widths[:left]))])
    r += 1
    for c in range(n):
        sh.put(r, c, None, "rule_thin")
    sh.heights[r] = 6
    r += 2

    # ---- ตาราง (หัวตารางซ้ำทุกหน้าตอนพิมพ์)
    header_row = r
    for i, c in enumerate(cols):
        sh.put(r, i, c.header, {"center": "head_c", "right": "head_r"}.get(c.align, "head"))
    sh.fit(r, [(c.header, widths[i]) for i, c in enumerate(cols)], minimum=20)
    r += 1
    for row, values in zip(s.rows, rows):
        for i, (c, v) in enumerate(zip(cols, values)):
            if c.key == "price":
                sh.put(r, i, row.price if row.price is not None else "-", "cell_money" if row.price is not None else "cell_r")
            elif c.key == "no":
                sh.put(r, i, int(v), "cell_c")
            else:
                sh.put(r, i, v, "cell_mono" if c.mono else {"center": "cell_c", "right": "cell_r"}.get(c.align, "cell"))
        sh.fit(r, [(v, widths[i]) for i, v in enumerate(values)])
        r += 1
    if not rows:
        sh.put(r, 0, "ไม่มีงานที่ปิดแล้วตามเงื่อนไขนี้" if o.closed_only else "ไม่มีงานตามเงื่อนไขนี้", "empty", n)
        sh.heights[r] = 30
        r += 1

    # ---- ยอดรวม (ขวา) · จำนวนเงินตัวอักษร + หมายเหตุ (ซ้าย)
    r += 1
    start = r
    tot_label_span = max(1, min(2, n - 1))
    label_col = n - 1 - tot_label_span
    for text, amount, grand in sm.totals(s):
        if label_col >= 0:
            sh.put(r, label_col, text, "grand_l" if grand else "tot_l", tot_label_span)
        sh.put(r, n - 1, amount, "grand_v" if grand else "tot_v")
        sh.heights[r] = 22 if grand else 17
        r += 1
    words_span = max(1, label_col - 1) if label_col > 1 else max(1, label_col)
    if not o.show_price:  # ปิดราคา: ไม่มียอดรวม / จำนวนเงินตัวอักษร — หมายเหตุขึ้นต่อจากตารางเลย
        note_row = start
    elif label_col >= 1:
        sh.put(start, 0, "จำนวนเงิน (ตัวอักษร)", "label", words_span)
        sh.put(start + 1, 0, f"({sm.baht_text(s.total)})", "words", words_span)
        sh.heights[start + 1] = max(sh.heights.get(start + 1, 0), 24)
        note_row = start + 2
    else:
        r += 1
        sh.put(r, 0, f"จำนวนเงิน (ตัวอักษร): ({sm.baht_text(s.total)})", "words", n)
        r += 1
        note_row = r
    if o.note:
        note_row = max(note_row, start + 2) if o.show_price else note_row
        sh.put(note_row, 0, "หมายเหตุ", "label", max(1, words_span))
        sh.put(note_row + 1, 0, o.note, "text", max(1, words_span) if label_col >= 1 else n)
        sh.fit(note_row + 1, [(o.note, sum(widths[:max(1, words_span)]))])
        r = max(r, note_row + 2)

    # ---- รายละเอียดการซ่อมรายเครื่อง (ชุดเดียวกับท้ายแผ่น A4)
    lab = max(1, n // 3)
    for no, repair, values in sm.details(s):
        r += 1
        sh.put(r, 0, f"เครื่องที่ {no} · {repair.device.title}", "bold", n)
        r += 1
        for key, label in sm.DETAIL_ROWS:
            if key in values["hide"] or not o.shows_detail(key):  # รูปอยู่ใน PDF / PNG เท่านั้น
                continue
            value = values.get(key) or "-"
            if n > lab:
                sh.put(r, 0, label, "cell", lab)
                sh.put(r, lab, value, "cell", n - lab)
                sh.fit(r, [(label, sum(widths[:lab])), (value, sum(widths[lab:]))])
            else:
                sh.put(r, 0, f"{label}: {value}", "cell")
                sh.fit(r, [(f"{label}: {value}", widths[0])])
            r += 1

    # ---- ช่องลงชื่อ 3 ช่อง
    r += 3
    groups = [(0, 1), (1, 1), (2, 1)] if n < 3 else None
    if groups is None:
        base, extra = divmod(n, 3)
        spans = [base + (1 if i < extra else 0) for i in range(3)]
        groups, c0 = [], 0
        for span in spans:
            groups.append((c0, span))
            c0 += span
    for i, ((c0, span), role) in enumerate(zip(groups, ["ผู้จัดทำ", "ผู้ตรวจสอบ", "ผู้รับรอง (ลูกค้า)"])):
        line = span - 1 if span > 1 and i < 2 else span  # เว้นช่องระหว่างเส้นลงชื่อแต่ละช่อง
        for c in range(c0, c0 + line):
            sh.put(r, c, None, "sign")
        sh.put(r, c0, role, "sign", line) if line > 1 else sh.put(r, c0, role, "sign")
        sh.put(r + 1, c0, "วันที่ ......../......../........", "muted_c", line)
    sh.heights[r - 1] = 28  # เว้นที่เซ็นชื่อเหนือเส้น

    return _package(sh.xml(header_row, drawing=bool(logo_px)), header_row, logo if logo_px else None, logo_px)


def _drawing_xml(px: tuple[int, int]) -> str:
    emu = 9525  # 1 พิกเซล = 9525 EMU
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<xdr:oneCellAnchor><xdr:from><xdr:col>0</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>0</xdr:row>'
            '<xdr:rowOff>19050</xdr:rowOff></xdr:from>'
            f'<xdr:ext cx="{px[0] * emu}" cy="{px[1] * emu}"/>'
            '<xdr:pic><xdr:nvPicPr><xdr:cNvPr id="2" name="Logo"/><xdr:cNvPicPr><a:picLocks noChangeAspect="1"/>'
            '</xdr:cNvPicPr></xdr:nvPicPr><xdr:blipFill><a:blip r:embed="rId1"/><a:stretch><a:fillRect/></a:stretch>'
            '</xdr:blipFill><xdr:spPr><a:xfrm><a:off x="0" y="0"/>'
            f'<a:ext cx="{px[0] * emu}" cy="{px[1] * emu}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
            '</xdr:spPr></xdr:pic><xdr:clientData/></xdr:oneCellAnchor></xdr:wsDr>')


def _package(sheet_xml: str, header_row: int, logo: bytes | None = None, logo_px: tuple[int, int] | None = None) -> bytes:
    title_rows = f"'{SHEET_NAME}'!${header_row + 1}:${header_row + 1}"
    files = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Default Extension="png" ContentType="image/png"/>'
            + ('<Override PartName="/xl/drawings/drawing1.xml" '
               'ContentType="application/vnd.openxmlformats-officedocument.drawing+xml"/>' if logo else '')
            + 
            '<Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/styles.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            '</Types>'),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="xl/workbook.xml"/></Relationships>'),
        "xl/workbook.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets><sheet name="{SHEET_NAME}" sheetId="1" r:id="rId1"/></sheets>'
            f'<definedNames><definedName name="_xlnm.Print_Titles" localSheetId="0">{escape(title_rows)}'
            '</definedName></definedNames></workbook>'),
        "xl/_rels/workbook.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            'Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
            'Target="styles.xml"/></Relationships>'),
        "xl/styles.xml": _styles_xml(),
        "xl/worksheets/sheet1.xml": sheet_xml,
    }
    if logo and logo_px:
        rel = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
               '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
               '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/{t}" '
               'Target="{target}"/></Relationships>')
        files["xl/worksheets/_rels/sheet1.xml.rels"] = rel.format(t="drawing", target="../drawings/drawing1.xml")
        files["xl/drawings/drawing1.xml"] = _drawing_xml(logo_px)
        files["xl/drawings/_rels/drawing1.xml.rels"] = rel.format(t="image", target="../media/image1.png")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in files.items():
            z.writestr(name, content.encode("utf-8"))
        if logo and logo_px:
            z.writestr("xl/media/image1.png", logo)
    return buf.getvalue()
