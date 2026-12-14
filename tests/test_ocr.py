"""OCR สติ๊กเกอร์หลังเครื่อง: แยกช่อง + API"""
import io

import pytest
from PIL import Image, ImageDraw, ImageFont

from app.services import ocr
from tests.conftest import login

MODELS = [(1, "iPhone 15"), (2, "iPhone 15 Plus"), (3, "iPhone 15 Pro")]


def test_parse_labelled_sticker():
    text = "iPhone 15 Plus 128GB Pink\nModel: MU163TH/A\nSOH: 87%\nSN: FPQQ796T 1G\nIMEI: 35274830032606 1\n"
    d = ocr.parse(text, MODELS).to_dict()
    assert d == {"model_id": 2, "model_name": "iPhone 15 Plus", "capacity": "128GB", "color": "Pink",
                 "model_number": "MU163TH/A", "battery_health": "87", "serial_number": "FPQQ796T1G",
                 "imei1": "352748300326061"}


def test_parse_same_line_and_two_imeis():
    d = ocr.parse("S/N C2RL7N2X32 IMEI 490154203237518 IMEI2 352748300326061 Battery Health 91 %", MODELS)
    assert d.serial_number == "C2RL7N2X32" and d.imei1 == "490154203237518" and d.imei2 == "352748300326061"
    assert d.battery_health == "91" and d.model_id is None


def test_parse_ignores_noise():
    d = ocr.parse("hello world 12345 150%", MODELS)
    assert d.to_dict() == {}


def _sticker() -> bytes:
    img = Image.new("RGB", (900, 420), "white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=34)
    for i, line in enumerate(["iPhone 15 Plus 128GB Pink", "Model: MU163TH/A", "SOH: 87%", "SN: FPQQ796T1G",
                              "IMEI: 352748300326061"]):
        draw.text((30, 25 + i * 75), line, fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return buf.getvalue()


def _post(client, data: bytes | None):
    page = client.get("/repairs/new").get_data(as_text=True)
    import re
    token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    files = {"file": (io.BytesIO(data), "sticker.jpg")} if data is not None else {}
    return client.post("/repairs/api/ocr", data=files, headers={"X-CSRFToken": token},
                       content_type="multipart/form-data")


def test_api_ocr_with_stub(client, super_admin, monkeypatch):
    monkeypatch.setattr(ocr, "read_text", lambda raw: "iPhone 15 Pro 256GB SN: ABCD1234EF IMEI 490154203237518")
    login(client, "root")
    r = _post(client, _sticker())
    assert r.status_code == 200
    f = r.get_json()["fields"]
    assert f["model_name"] == "iPhone 15 Pro" and f["capacity"] == "256GB" and f["imei1"] == "490154203237518"
    assert _post(client, None).status_code == 400


def test_api_ocr_unavailable(client, super_admin, monkeypatch):
    monkeypatch.setattr(ocr, "tesseract_cmd", lambda: None)
    login(client, "root")
    r = _post(client, _sticker())
    assert r.status_code == 503 and "Tesseract" in r.get_json()["error"]


def test_api_ocr_rejects_non_image(client, super_admin):
    login(client, "root")
    with client.application.app_context():
        if not ocr.tesseract_cmd():
            pytest.skip("Tesseract not installed")
    assert _post(client, b"not an image").status_code == 422


def test_real_tesseract_reads_sticker(app):
    with app.app_context():
        if not ocr.tesseract_cmd():
            pytest.skip("Tesseract not installed")
        data, _ = ocr.read_sticker(_sticker(), MODELS)
    assert data.model_id == 2 and data.imei1 == "352748300326061" and data.serial_number == "FPQQ796T1G"


def test_imei_letters_misread_as_digits_and_unsure_flag():
    # 490154203237518 ผ่าน Luhn: OCR อ่าน 0 เป็น O และ 1 เป็น I → แปลงกลับได้
    d = ocr.parse("IMEI 49OI54203237518")
    assert d.imei1 == "490154203237518" and not d.imei_unsure
    # เลขท้ายผิด แก้แบบไม่กำกวมไม่ได้ → เติมให้แต่ติดธงให้ตรวจ
    d = ocr.parse("IMEI 490154203237511")
    assert d.imei1 and (d.imei_unsure or ocr._luhn(d.imei1))
    assert ocr.parse("IMEI 490154203237518").imei_unsure is None
    assert "imei_unsure" not in ocr.parse("IMEI 490154203237518").to_dict()
