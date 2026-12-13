from flask_wtf import FlaskForm
from wtforms import EmailField, SelectField, StringField, TextAreaField
from wtforms.validators import DataRequired, Email, Length, Optional

from app.modules.customers.services import TYPES


def _opt(label, length):
    return StringField(label, validators=[Optional(), Length(max=length)])


class CustomerForm(FlaskForm):
    customer_type = SelectField("ประเภทลูกค้า", choices=list(TYPES.items()), default="INDIVIDUAL")
    full_name = StringField("ชื่อ-นามสกุล / ชื่อบริษัท",
                            validators=[DataRequired("กรุณากรอกชื่อลูกค้า"), Length(max=200)])
    phone = StringField("เบอร์โทรศัพท์", validators=[DataRequired("กรุณากรอกเบอร์โทรศัพท์"), Length(max=30)])
    alt_phone = _opt("เบอร์สำรอง", 30)
    email = EmailField("อีเมล", validators=[Optional(), Email("รูปแบบอีเมลไม่ถูกต้อง"), Length(max=255)])
    line_id = _opt("LINE ID", 100)
    tax_id = _opt("เลขประจำตัวผู้เสียภาษี (13 หลัก)", 20)
    branch_code = _opt("รหัสสาขา (00000 = สำนักงานใหญ่)", 5)
    address = _opt("ที่อยู่", 500)
    subdistrict = _opt("ตำบล / แขวง", 100)
    district = _opt("อำเภอ / เขต", 100)
    province = _opt("จังหวัด", 100)
    postal_code = _opt("รหัสไปรษณีย์", 10)
    note = TextAreaField("หมายเหตุ", validators=[Optional(), Length(max=2000)])
