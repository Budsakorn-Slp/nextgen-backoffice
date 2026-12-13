from flask_wtf import FlaskForm
from wtforms import HiddenField, SelectField, StringField, TextAreaField
from wtforms.validators import DataRequired, Length, Optional


def _int_or_none(value):
    return int(value) if value not in (None, "", "None") else None


class RepairForm(FlaskForm):
    received_at = StringField("วันเวลารับเครื่อง", validators=[Optional()])
    problem_description = TextAreaField("อาการเสีย / รายละเอียดปัญหา",
                                        validators=[DataRequired("กรุณากรอกอาการเสีย"), Length(max=5000)])
    accessories_other = StringField("อื่น ๆ", validators=[Optional(), Length(max=200)])
    condition_note = TextAreaField("สภาพเครื่องก่อนรับซ่อม", validators=[Optional(), Length(max=5000)])
    repair_shop_id = SelectField("ร้านซ่อม", coerce=_int_or_none, validate_choice=False, choices=[])
    technician_id = SelectField("ผู้ดูแลงาน / ช่าง", coerce=_int_or_none, validate_choice=False, choices=[])
    qc_id = SelectField("QC (ผู้ตรวจงาน)", coerce=_int_or_none, validate_choice=False, choices=[])
    battery_health = StringField("SOH (%)", validators=[Optional(), Length(max=4)])
    estimated_price = StringField("ราคาประเมิน (บาท)", validators=[Optional(), Length(max=20)])
    version = HiddenField()
