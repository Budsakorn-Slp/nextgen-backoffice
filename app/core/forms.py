"""Helper สำหรับแปลง ServiceError เป็น error ของฟอร์ม"""
from __future__ import annotations

from flask import flash
from flask_wtf import FlaskForm

from app.core.exceptions import ServiceError


def apply_service_error(form: FlaskForm, error: ServiceError) -> None:
    field = getattr(form, error.field, None) if error.field else None
    if field is not None and hasattr(field, "errors"):
        if isinstance(field.errors, tuple):
            field.errors = list(field.errors)
        field.errors.append(error.message)
    else:
        flash(error.message, "danger")
