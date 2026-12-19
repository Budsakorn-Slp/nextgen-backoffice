from flask_wtf import FlaskForm
from wtforms import BooleanField, SelectField, StringField, TextAreaField
from wtforms.validators import DataRequired, Length, Optional


class RoleCreateForm(FlaskForm):
    # เลือกแม่แบบ → ใช้รหัสของแม่แบบ · ว่าง = กำหนดเอง (กรอกรหัสในช่อง code)
    template = SelectField("รหัสบทบาท", choices=[], validate_choice=False, validators=[Optional()])
    code = StringField("ตั้งรหัสเอง", validators=[Optional(), Length(max=50)])
    name = StringField("ชื่อที่แสดง", validators=[DataRequired("กรุณากรอกชื่อบทบาท"), Length(max=100)])
    description = TextAreaField("บทบาทนี้ทำอะไร (ไม่บังคับ)", validators=[Optional(), Length(max=255)])


class RoleEditForm(FlaskForm):
    name = StringField("ชื่อบทบาท", validators=[DataRequired("กรุณากรอกชื่อบทบาท"), Length(max=100)])
    description = TextAreaField("คำอธิบาย", validators=[Optional(), Length(max=255)])
    is_active = BooleanField("ใช้งานอยู่")
