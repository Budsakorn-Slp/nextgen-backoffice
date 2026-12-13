from flask_wtf import FlaskForm
from wtforms import PasswordField, StringField
from wtforms.validators import DataRequired, EqualTo, Length


class LoginForm(FlaskForm):
    username = StringField("ชื่อผู้ใช้", validators=[DataRequired("กรุณากรอกชื่อผู้ใช้"), Length(max=50)])
    password = PasswordField("รหัสผ่าน", validators=[DataRequired("กรุณากรอกรหัสผ่าน"), Length(max=128)])


class ChangePasswordForm(FlaskForm):
    current_password = PasswordField("รหัสผ่านปัจจุบัน", validators=[DataRequired("กรุณากรอกรหัสผ่านปัจจุบัน")])
    new_password = PasswordField("รหัสผ่านใหม่", validators=[DataRequired("กรุณากรอกรหัสผ่านใหม่"), Length(max=128)])
    confirm_password = PasswordField(
        "ยืนยันรหัสผ่านใหม่",
        validators=[DataRequired("กรุณายืนยันรหัสผ่าน"), EqualTo("new_password", "รหัสผ่านยืนยันไม่ตรงกัน")],
    )
