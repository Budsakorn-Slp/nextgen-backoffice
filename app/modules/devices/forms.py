from flask_wtf import FlaskForm
from wtforms import SelectField, StringField, TextAreaField
from wtforms.validators import Length, Optional


def _int_or_none(value):
    return int(value) if value not in (None, "", "None") else None


def _opt(label, length):
    return StringField(label, validators=[Optional(), Length(max=length)])


class DeviceForm(FlaskForm):
    # ตัวเลือกวาดเองใน template (กรองรุ่นตามยี่ห้อ) ความถูกต้องตรวจที่ service
    brand_id = SelectField("ยี่ห้อ", coerce=_int_or_none, validate_choice=False, choices=[])
    model_id = SelectField("รุ่น", coerce=_int_or_none, validate_choice=False, choices=[])
    model_text = _opt("รุ่นอื่น (กรณีไม่มีในรายการ)", 100)
    capacity = _opt("ความจุ", 20)
    model_number = _opt("Model Number", 30)
    color = _opt("สี", 50)
    imei1 = _opt("IMEI 1", 25)
    imei2 = _opt("IMEI 2", 25)
    serial_number = _opt("Serial Number", 50)
    tag_code = _opt("เลขสติกเกอร์ / โน้ตสำหรับสแกน", 50)
    note = TextAreaField("รายละเอียดอื่น ๆ", validators=[Optional(), Length(max=2000)])
