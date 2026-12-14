"""ตรวจและแปลงรูปก่อนเก็บ

- ตรวจชนิดจากเนื้อไฟล์จริง (เปิดด้วย Pillow) ไม่เชื่อนามสกุล/Content-Type ที่ส่งมา
- หมุนตาม EXIF แล้วบันทึกใหม่เป็น WebP โดยไม่มี EXIF (ลบพิกัด GPS / ข้อมูลกล้อง)
- ย่อรูปใหญ่ และทำรูปย่อสำหรับแสดงในหน้า
"""
from __future__ import annotations

import io
from dataclasses import dataclass

from PIL import Image, ImageOps, UnidentifiedImageError

from app.core.exceptions import ValidationError

ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP", "GIF", "BMP", "TIFF"}
MAX_PIXELS = 50_000_000  # กันไฟล์ระเบิดหน่วยความจำ (decompression bomb)
MAX_SIDE = 2560
STORED_MAX_BYTES = 6 * 1024 * 1024  # รูปที่เก็บไม่เกิน 6 MB — ใหญ่กว่านี้ลดคุณภาพ/ความละเอียดลงอัตโนมัติ
THUMB_SIDE = 480


@dataclass
class ProcessedImage:
    data: bytes
    thumb: bytes
    width: int
    height: int
    content_type: str = "image/webp"
    extension: str = "webp"


def _webp(img: Image.Image, quality: int) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "WEBP", quality=quality, method=4)
    return buf.getvalue()


def process(raw: bytes) -> ProcessedImage:
    if not raw:
        raise ValidationError("ไฟล์ว่างเปล่า")
    try:
        with Image.open(io.BytesIO(raw)) as probe:
            fmt = probe.format
            if fmt not in ALLOWED_FORMATS:
                raise ValidationError("รองรับเฉพาะรูป JPG, PNG, WebP (ถ้าเป็น HEIC ให้ตั้งกล้องเป็น 'เข้ากันได้มากที่สุด')")
            if probe.width * probe.height > MAX_PIXELS:
                raise ValidationError("รูปมีความละเอียดสูงเกินไป")
            probe.verify()
        with Image.open(io.BytesIO(raw)) as img:
            img.seek(0)
            img = ImageOps.exif_transpose(img)
            img = img.convert("RGBA" if img.mode in ("RGBA", "LA", "P") else "RGB")
            img.thumbnail((MAX_SIDE, MAX_SIDE))
            data = _webp(img, 82)
            # ยังใหญ่เกิน → ลดคุณภาพ แล้วค่อยลดความละเอียดทีละขั้น
            quality = 82
            while len(data) > STORED_MAX_BYTES and quality > 50:
                quality -= 12
                data = _webp(img, quality)
            while len(data) > STORED_MAX_BYTES and min(img.size) > 320:
                img = img.resize((int(img.width * 0.75), int(img.height * 0.75)))
                data = _webp(img, quality)
            width, height = img.size
            thumb_img = img.copy()
            thumb_img.thumbnail((THUMB_SIDE, THUMB_SIDE))
            thumb = _webp(thumb_img, 75)
    except ValidationError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as e:
        raise ValidationError("ไฟล์ไม่ใช่รูปภาพ หรือไฟล์เสีย") from e
    return ProcessedImage(data=data, thumb=thumb, width=width, height=height)
