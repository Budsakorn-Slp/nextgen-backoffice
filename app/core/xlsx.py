"""ไฟล์ Excel แบบตารางธรรมดา — ทุกช่องเป็นข้อความ ยกเว้นคอลัมน์ตัวเลขที่ระบุ

CSV บอก Excel ไม่ได้ว่าช่องไหนเป็นข้อความ → IMEI กลายเป็น 3.56789E+14 และวันที่ 14-11-69 กลายเป็นปี 1969
เขียน XML เอง (แบบเดียวกับ summary_xlsx) เพราะ openpyxl ช้าเมื่อมีหลายพันงาน
"""
from __future__ import annotations

import io
import re
import zipfile
from xml.sax.saxutils import escape

MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_BAD = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG = "http://schemas.openxmlformats.org/package/2006"
_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_TEXT, _WRAP, _BOLD, _FIRST_NUMBER = 1, 2, 3, 4  # ลำดับรูปแบบใน cellXfs


def _letter(c: int) -> str:
    out = ""
    while c:
        c, r = divmod(c - 1, 26)
        out = chr(65 + r) + out
    return out


def _styles(formats: list[str]) -> str:
    fmts = "".join(f'<numFmt numFmtId="{164 + i}" formatCode="{escape(f, {chr(34): "&quot;"})}"/>' for i, f in enumerate(formats))
    top = '<alignment vertical="top" wrapText="1"/>'
    text = 'numFmtId="49" borderId="0" xfId="0" applyNumberFormat="1"'
    xfs = ['<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>', f'<xf {text} fontId="0" fillId="0"/>',
           f'<xf {text} fontId="0" fillId="0" applyAlignment="1">{top}</xf>',
           f'<xf {text} fontId="1" fillId="2" applyFont="1" applyFill="1"/>']
    xfs += [f'<xf numFmtId="{164 + i}" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
            for i in range(len(formats))]
    return (f'{_HEAD}<styleSheet xmlns="{_NS}">' + (f'<numFmts count="{len(formats)}">{fmts}</numFmts>' if fmts else "")
            + '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
            '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
            '<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
            '<fill><patternFill patternType="solid"><fgColor rgb="FFEEF0F6"/></patternFill></fill></fills>'
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            f'<cellXfs count="{len(xfs)}">{"".join(xfs)}</cellXfs></styleSheet>')


def table(rows: list[list], widths: list[int], title: str, head: int = 1, numbers: dict[int, str] | None = None,
          blank_rows: int = 0) -> bytes:
    """rows รวมหัวตาราง (แถวที่ head) · numbers = {คอลัมน์ (เริ่ม 1): รูปแบบตัวเลข}
    blank_rows = แถวว่างท้ายตารางที่ตั้งเป็นข้อความไว้ให้พิมพ์ / วางต่อ"""
    numbers = numbers or {}
    formats = list(dict.fromkeys(numbers.values()))
    style = {c: _FIRST_NUMBER + formats.index(f) for c, f in numbers.items()}
    letters = [_letter(c) for c in range(1, len(widths) + 1)]
    total, xml = len(rows) + blank_rows, []
    for r in range(1, total + 1):
        row = rows[r - 1] if r <= len(rows) else []
        xml.append(f'<row r="{r}">')
        for c, col in enumerate(letters, start=1):
            value = row[c - 1] if c <= len(row) else None
            value = "" if value is None else _BAD.sub("", str(value))
            if r > head and c in style:
                xml.append(f'<c r="{col}{r}" s="{style[c]}"><v>{float(value)!r}</v></c>' if value
                           else f'<c r="{col}{r}" s="{style[c]}"/>')
                continue
            s = _BOLD if r == head else _WRAP if "\n" in value else _TEXT
            xml.append(f'<c r="{col}{r}" s="{s}" t="inlineStr"><is><t xml:space="preserve">{escape(value)}</t></is></c>'
                       if value else f'<c r="{col}{r}" s="{s}"/>')
        xml.append("</row>")
    last = letters[-1]
    sheet = (f'{_HEAD}<worksheet xmlns="{_NS}"><dimension ref="A1:{last}{total}"/>'
             f'<sheetViews><sheetView workbookViewId="0"><pane ySplit="{head}" topLeftCell="A{head + 1}" '
             'activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><cols>'
             # style ของคอลัมน์ = ข้อความ → พิมพ์เลยแถวที่เตรียมไว้ก็ยังเป็นข้อความ
             + "".join(f'<col min="{c}" max="{c}" width="{w}" style="{style.get(c, _TEXT)}" customWidth="1"/>'
                       for c, w in enumerate(widths, start=1))
             + f'</cols><sheetData>{"".join(xml)}</sheetData>'
             # ปิดสามเหลี่ยมเขียว "ตัวเลขเก็บเป็นข้อความ"
             f'<ignoredErrors><ignoredError sqref="A1:{last}{max(total, 1000)}" numberStoredAsText="1"/></ignoredErrors></worksheet>')
    parts = {
        "[Content_Types].xml": f'{_HEAD}<Types xmlns="{_PKG}/content-types"><Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>',
        "_rels/.rels": f'{_HEAD}<Relationships xmlns="{_PKG}/relationships"><Relationship Id="rId1" '
        f'Type="{_REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": f'{_HEAD}<workbook xmlns="{_NS}" xmlns:r="{_REL}"><sheets>'
        f'<sheet name="{escape(title)}" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": f'{_HEAD}<Relationships xmlns="{_PKG}/relationships">'
        f'<Relationship Id="rId1" Type="{_REL}/worksheet" Target="worksheets/sheet1.xml"/>'
        f'<Relationship Id="rId2" Type="{_REL}/styles" Target="styles.xml"/></Relationships>',
        "xl/styles.xml": _styles(formats),
        "xl/worksheets/sheet1.xml": sheet,
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, body in parts.items():
            z.writestr(name, body)
    return out.getvalue()
