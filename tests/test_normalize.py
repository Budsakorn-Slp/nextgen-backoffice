from app.core.normalize import (
    imei_problem,
    is_valid_phone,
    luhn_ok,
    normalize_imei,
    normalize_phone,
    normalize_serial,
    thai_tax_id_ok,
)


def test_phone_normalization():
    assert normalize_phone("081-234-5678") == "0812345678"
    assert normalize_phone("+66 81 234 5678") == "0812345678"
    assert normalize_phone("66812345678") == "0812345678"
    assert is_valid_phone("0812345678") and is_valid_phone("021234567")
    assert not is_valid_phone("12345")


def test_imei_checks():
    assert luhn_ok("490154203237518")
    assert imei_problem("490154203237518") is None
    assert imei_problem("490154203237519")  # เลขท้ายผิด
    assert imei_problem("12345")            # สั้นเกินไป
    assert normalize_imei("49-015420-323751-8") == "490154203237518"


def test_serial_and_tax_id():
    assert normalize_serial(" f2l-xk1 23 ") == "F2LXK123"
    assert thai_tax_id_ok("0105536092641")
    assert not thai_tax_id_ok("0105536092640")
