from flask_wtf import FlaskForm
from wtforms import BooleanField, SelectField, StringField, TextAreaField
from wtforms.validators import DataRequired, Length, Optional


class RoleCreateForm(FlaskForm):
    # กรอกแค่ชื่อตำแหน่ง รหัสระบบตั้งให้เอง · template = สิทธิ์เริ่มต้น (ว่าง = เริ่มจากไม่มีสิทธิ์)
    template = SelectField("สิทธิ์เริ่มต้น", choices=[], validate_choice=False, validators=[Optional()])
    name = StringField("ชื่อตำแหน่ง", validators=[DataRequired("กรุณากรอกชื่อตำแหน่ง"), Length(max=100)])
    description = TextAreaField("บทบาทนี้ทำอะไร (ไม่บังคับ)", validators=[Optional(), Length(max=255)])


class RoleEditForm(FlaskForm):
    name = StringField("ชื่อบทบาท", validators=[DataRequired("กรุณากรอกชื่อบทบาท"), Length(max=100)])
    description = TextAreaField("คำอธิบาย", validators=[Optional(), Length(max=255)])
    is_active = BooleanField("ใช้งานอยู่")
