"""ตรวจวิดีโอก่อนเก็บ: ชนิด (MP4 / MOV จากเนื้อไฟล์จริง) ขนาด และความยาว

อ่านความยาวจากกล่อง moov/mvhd ของไฟล์ ISO-BMFF (MP4 / MOV ที่มือถือถ่าย) โดยไม่ต้องใช้ ffmpeg
และไม่โหลดทั้งไฟล์เข้าหน่วยความจำ (seek ข้ามกล่อง mdat)
"""
from __future__ import annotations

import io
import struct
from dataclasses import dataclass
from typing import BinaryIO

from app.core.exceptions import ValidationError

VIDEO_MAX_SECONDS = 90
_CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"udta"}


@dataclass
class VideoInfo:
    content_type: str
    extension: str
    duration_ms: int
    size: int


def is_video(head: bytes) -> bool:
    """ไฟล์ ISO-BMFF (MP4 / MOV) ขึ้นต้นด้วยกล่อง ftyp (หรือ wide/mdat/moov ใน MOV เก่า)"""
    return len(head) >= 8 and head[4:8] in (b"ftyp", b"wide", b"mdat", b"moov", b"free", b"skip")


def _size_of(stream: BinaryIO) -> int:
    pos = stream.tell()
    stream.seek(0, io.SEEK_END)
    size = stream.tell()
    stream.seek(pos)
    return size


def _boxes(stream: BinaryIO, start: int, end: int):
    """วนกล่อง (type, data_start, box_end) ในช่วง [start, end)"""
    pos = start
    while pos + 8 <= end:
        stream.seek(pos)
        head = stream.read(8)
        if len(head) < 8:
            return
        size, kind = struct.unpack(">I4s", head)
        data_start = pos + 8
        if size == 1:
            big = stream.read(8)
            if len(big) < 8:
                return
            size = struct.unpack(">Q", big)[0]
            data_start = pos + 16
        elif size == 0:
            size = end - pos
        if size < data_start - pos:
            return
        yield kind, data_start, min(pos + size, end)
        pos += size


def _duration_ms(stream: BinaryIO, start: int, end: int) -> int | None:
    for kind, data, box_end in _boxes(stream, start, end):
        if kind == b"mvhd":
            stream.seek(data)
            head = stream.read(32)
            if len(head) < 20:
                return None
            if head[0] == 1:
                if len(head) < 32:
                    return None
                timescale, duration = struct.unpack(">IQ", head[20:32])
            else:
                timescale, duration = struct.unpack(">II", head[12:20])
            return int(duration * 1000 / timescale) if timescale else None
        if kind == b"moov":
            return _duration_ms(stream, data, box_end)
    return None


def inspect(stream: BinaryIO, max_bytes: int) -> VideoInfo:
    """ตรวจวิดีโอ — ผิดเงื่อนไขโยน ValidationError (ข้อความภาษาไทยสำหรับผู้ใช้)"""
    stream.seek(0)
    size = _size_of(stream)
    if size == 0:
        raise ValidationError("ไฟล์ว่างเปล่า")
    if size > max_bytes:
        raise ValidationError(f"วิดีโอใหญ่เกิน {max_bytes // (1024 * 1024)} MB")
    head = stream.read(12)
    if not is_video(head):
        raise ValidationError("รองรับเฉพาะวิดีโอ MP4 / MOV (วิดีโอจากกล้องมือถือ)")
    brand = head[8:12] if head[4:8] == b"ftyp" else b"qt  "
    duration = _duration_ms(stream, 0, size)
    stream.seek(0)
    if duration is None:
        raise ValidationError("อ่านความยาววิดีโอไม่ได้ ไฟล์อาจเสีย")
    if duration > VIDEO_MAX_SECONDS * 1000 + 500:  # เผื่อเศษเสี้ยววินาทีจากกล้อง
        raise ValidationError(f"วิดีโอยาวเกิน 1 นาที 30 วินาที ({duration / 1000:.0f} วินาที)")
    if brand == b"qt  ":
        return VideoInfo("video/quicktime", "mov", duration, size)
    return VideoInfo("video/mp4", "mp4", duration, size)
