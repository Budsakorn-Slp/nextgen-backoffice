"""หลายภาษา (ไทย / English / 中文) แบบเบา ๆ ไม่ต้องคอมไพล์ไฟล์

- ข้อความต้นฉบับเป็นภาษาไทย ใช้เป็น key ใน app/i18n/messages.json: {"ข้อความไทย": {"en": "...", "zh": "..."}}
- ข้อความที่มีค่าแทรก ใช้ {ชื่อ} เป็นตัวแทน เช่น "รับเครื่องแล้ว เลขที่งาน {code}"
  ข้อความจาก service (ไม่ได้ส่งค่าแทรกมา) จะจับคู่กับรูปแบบนี้ให้อัตโนมัติ
- ไม่มีคำแปล → แสดงภาษาไทยเดิม (ไม่พัง)
- ภาษาที่เลือกเก็บใน cookie "lang"
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from flask import Flask, g, has_request_context, redirect, request, url_for

LANGS = {"th": "ไทย", "en": "English", "zh": "中文"}
DEFAULT_LANG = "th"
COOKIE = "lang"
CATALOG_PATH = Path(__file__).resolve().parent.parent / "i18n" / "messages.json"
_PLACEHOLDER = re.compile(r"\{(\w*)\}")


@lru_cache(maxsize=1)
def _catalog() -> tuple[dict[str, dict[str, str]], list[tuple[re.Pattern, str, list[str]]]]:
    data = json.loads(CATALOG_PATH.read_text(encoding="utf-8")) if CATALOG_PATH.exists() else {}
    patterns = []
    for key in data:
        if _PLACEHOLDER.search(key):
            names, parts, pos = [], [], 0
            for m in _PLACEHOLDER.finditer(key):
                parts.append(re.escape(key[pos:m.start()]))
                parts.append("(.+?)")
                names.append(m.group(1))
                pos = m.end()
            parts.append(re.escape(key[pos:]))
            patterns.append((re.compile("^" + "".join(parts) + "$", re.S), key, names))
    patterns.sort(key=lambda p: -len(p[1]))  # รูปแบบที่ยาว/เจาะจงกว่าก่อน
    return data, patterns


def reload_catalog() -> None:
    _catalog.cache_clear()


def current_lang() -> str:
    if not has_request_context():
        return DEFAULT_LANG
    lang = getattr(g, "lang", None)
    if lang is None:
        lang = request.cookies.get(COOKIE, DEFAULT_LANG)
        g.lang = lang if lang in LANGS else DEFAULT_LANG
    return g.lang


def _fill(template: str, values: dict) -> str:
    return _PLACEHOLDER.sub(lambda m: str(values.get(m.group(1), m.group(0))), template)


def translate(text, lang: str | None = None, **values) -> str:
    """แปลข้อความไทย → ภาษาที่เลือก; ส่งค่าแทรกด้วย keyword เช่น translate("แถว {n}", n=3)"""
    if text is None:
        return ""
    text = str(text)
    lang = lang or current_lang()
    core = text.strip()
    if not core:
        return text
    lead, trail = text[: len(text) - len(text.lstrip())], text[len(text.rstrip()):]
    if lang == DEFAULT_LANG:
        return lead + (_fill(core, values) if values else core) + trail
    data, patterns = _catalog()
    entry = data.get(core)
    if entry is not None:
        out = entry.get(lang) or core
        return lead + (_fill(out, values) if values else out) + trail
    # ข้อความที่ประกอบค่าแล้ว (เช่นจาก f-string ใน service) → หารูปแบบที่ตรง
    for rx, key, names in patterns:
        m = rx.match(core)
        if m:
            out = data[key].get(lang) or key
            found = dict(zip(names, (translate(v, lang) for v in m.groups())))
            return lead + _fill(out, found) + trail
    return text


def js_catalog(lang: str) -> dict[str, str]:
    data, _ = _catalog()
    return {k: v[lang] for k, v in data.items() if v.get(lang)} if lang != DEFAULT_LANG else {}


def init_i18n(app: Flask) -> None:
    app.jinja_env.globals.update(_=translate, LANGS=LANGS, current_lang=current_lang)

    @app.get("/lang/<code>")
    def set_language(code: str):
        from app.core.security import safe_next  # /\\evil.com เคยหลุดไปเว็บอื่นได้
        nxt = safe_next(request.args.get("next")) or url_for("home.index")
        resp = redirect(nxt)
        if code in LANGS:
            resp.set_cookie(COOKIE, code, max_age=365 * 24 * 3600, samesite="Lax", httponly=True)
        return resp

    @app.get("/i18n.js")
    def i18n_js():
        lang = current_lang()
        body = ("window.I18N_LANG=" + json.dumps(lang) + ";window.I18N=" + json.dumps(js_catalog(lang), ensure_ascii=False)
                + ";window.t=function(s,v){var r=(window.I18N[s]||s);if(v){for(var k in v){r=r.split('{'+k+'}').join(v[k]);}}"
                + "return r;};")
        resp = app.response_class(body, mimetype="application/javascript")
        resp.headers["Cache-Control"] = "private, max-age=300"
        resp.headers["Vary"] = "Cookie"
        return resp
