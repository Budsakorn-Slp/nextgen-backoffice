from flask_wtf import FlaskForm
from wtforms import BooleanField, EmailField, PasswordField, SelectField, StringField
from wtforms.validators import DataRequired, Email, EqualTo, Length, Optional


class _UserBaseForm(FlaskForm):
    full_name = StringField("ชื่อ-นามสกุล", validators=[DataRequired("กรุณากรอกชื่อ-นามสกุล"), Length(max=150)])
    email = EmailField("อีเมล", validators=[Optional(), Email("รูปแบบอีเมลไม่ถูกต้อง"), Length(max=255)])
    phone = StringField("เบอร์โทรศัพท์", validators=[Optional(), Length(max=20)])
    role_id = SelectField("บทบาท", coerce=int, validators=[DataRequired("กรุณาเลือกบทบาท")])


class UserCreateForm(_UserBaseForm):
    username = StringField("ชื่อผู้ใช้ (Username)", validators=[DataRequired("กรุณากรอกชื่อผู้ใช้"), Length(min=3, max=50)])
    password = PasswordField("รหัสผ่านชั่วคราว", validators=[DataRequired("กรุณากรอกรหัสผ่าน"), Length(max=128)])
    confirm_password = PasswordField(
        "ยืนยันรหัสผ่าน", validators=[DataRequired("กรุณายืนยันรหัสผ่าน"), EqualTo("password", "รหัสผ่านยืนยันไม่ตรงกัน")]
    )


class UserEditForm(_UserBaseForm):
    pass


class ResetPasswordForm(FlaskForm):
    new_password = PasswordField("รหัสผ่านใหม่", validators=[DataRequired("กรุณากรอกรหัสผ่าน"), Length(max=128)])
    confirm_password = PasswordField(
        "ยืนยันรหัสผ่าน",
        validators=[DataRequired("กรุณายืนยันรหัสผ่าน"), EqualTo("new_password", "รหัสผ่านยืนยันไม่ตรงกัน")],
    )
    force_change = BooleanField("ให้ผู้ใช้ตั้งรหัสใหม่เองเมื่อเข้าระบบครั้งถัดไป", default=True)


class ConfirmForm(FlaskForm):
    """ฟอร์มเปล่าที่มีแค่ CSRF token สำหรับปุ่ม POST (เปิด/ปิด, ปลดล็อก)"""
