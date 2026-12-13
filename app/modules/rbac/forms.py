from flask_wtf import FlaskForm
from wtforms import BooleanField, StringField, TextAreaField
from wtforms.validators import DataRequired, Length, Optional


class RoleCreateForm(FlaskForm):
    code = StringField("รหัสบทบาท (เช่น TECHNICIAN)", validators=[DataRequired("กรุณากรอกรหัสบทบาท"), Length(max=50)])
    name = StringField("ชื่อบทบาท", validators=[DataRequired("กรุณากรอกชื่อบทบาท"), Length(max=100)])
    description = TextAreaField("คำอธิบาย", validators=[Optional(), Length(max=255)])


class RoleEditForm(FlaskForm):
    name = StringField("ชื่อบทบาท", validators=[DataRequired("กรุณากรอกชื่อบทบาท"), Length(max=100)])
    description = TextAreaField("คำอธิบาย", validators=[Optional(), Length(max=255)])
    is_active = BooleanField("ใช้งานอยู่")
