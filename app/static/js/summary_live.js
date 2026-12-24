/* ใบสรุป / เอกสาร: ติ๊กหรือพิมพ์ฝั่งซ้าย → ตัวอย่าง A4 ฝั่งขวาเปลี่ยนทันที ไม่โหลดหน้าใหม่
   ขอหน้าเดิมด้วยเงื่อนไขใหม่เบื้องหลัง แล้วเปลี่ยนเฉพาะ: แผ่น A4 · ข้อความเตือน · ลิงก์ดาวน์โหลด · URL (รีเฟรช / ส่งลิงก์ต่อได้)
   ช่องฝั่งซ้ายคงเดิม (เคอร์เซอร์ไม่หลุด) ยกเว้นเปลี่ยนหัวเอกสาร / ล็อต / บริษัท / เลือกเครื่องเอง ที่ทำให้ตัวเลือกเปลี่ยนชุด */
(function () {
  "use strict";
  var form = document.querySelector("form[data-live-preview]");
  var pages = window.docPages;
  if (!form || !pages || !window.fetch || !window.DOMParser) { return; }
  var t = window.t || function (s) { return s; };
  var RESHAPE = ["doc_type", "batch_id", "customer_id", "picks"];
  var TICK = 120, TYPE = 350, IMG_WAIT = 1500;
  var timer = null, seq = 0, ctl = null, reshape = false;
  var preview = document.querySelector(".doc-preview"), error = document.querySelector("[data-live-error]");

  function typed(el) { return el.tagName === "TEXTAREA" || (el.tagName === "INPUT" && /^(text|search)$/.test(el.type)); }
  function waiting(on) {  // ระหว่างรอ: ลิงก์ดาวน์โหลดยังเป็นของเดิม → กดไม่ได้ชั่วครู่ กันได้ไฟล์ไม่ตรงกับที่เลือก
    preview.setAttribute("aria-busy", String(on));
    document.querySelector("[data-live-head]").classList.toggle("is-waiting", on);
  }
  function images(sheet) {  // รอรูป / โลโก้ก่อนวางแผ่นใหม่ (ไม่กระพริบ วัดความสูงถูก) — รอไม่เกิน 1.5 วินาที
    var all = Array.prototype.map.call(sheet.querySelectorAll("img"), function (img) {
      return img.decode().catch(function () { /* รูปเสีย: แสดงแผ่นต่อได้ */ });
    });
    return Promise.race([Promise.all(all), new Promise(function (ok) { setTimeout(ok, IMG_WAIT); })]);
  }
  function swap(now, next) { now.replaceChildren.apply(now, Array.prototype.slice.call(next.childNodes)); }

  function update() {
    clearTimeout(timer);
    var mine = ++seq, url = form.action.split("?")[0] + "?" + new URLSearchParams(new FormData(form)).toString();
    if (ctl) { ctl.abort(); }
    ctl = window.AbortController ? new AbortController() : null;
    waiting(true);
    fetch(url, { credentials: "same-origin", signal: ctl ? ctl.signal : undefined }).then(function (r) {
      if (!r.ok) { throw new Error(r.status); }
      return r.text();
    }).then(function (html) {
      var doc = document.importNode(new DOMParser().parseFromString(html, "text/html").documentElement, true);
      var sheet = doc.querySelector("[data-fit-sheet] .doc-sheet");
      if (!sheet) { window.location.assign(url); return; }  // หมดเวลาเข้าสู่ระบบ → ไปหน้าเข้าสู่ระบบตามปกติ
      return images(sheet).then(function () {
        if (mine !== seq) { return; }  // เลือกอย่างอื่นต่อแล้ว ใช้ผลของครั้งล่าสุด
        swap(document.querySelector("[data-live-head]"), doc.querySelector("[data-live-head]"));
        swap(document.querySelector("[data-live-alerts]"), doc.querySelector("[data-live-alerts]"));
        if (reshape) {
          var focus = document.activeElement && form.contains(document.activeElement) ? document.activeElement.id : "";
          swap(form, doc.querySelector("form[data-live-preview]"));
          if (focus && document.getElementById(focus)) { document.getElementById(focus).focus({ preventScroll: true }); }
          reshape = false;
        }
        pages.replace(sheet);
        document.dispatchEvent(new CustomEvent("doc:replaced", { detail: doc }));  // ช่องพิมพ์ทีละเครื่อง (summary_details.js)
        history.replaceState(history.state, "", url);
        error.hidden = true;
        waiting(false);
      });
    }).catch(function (e) {
      if (mine !== seq || (e && e.name === "AbortError")) { return; }
      error.textContent = t("อัปเดตตัวอย่างไม่สำเร็จ — ตัวอย่างและไฟล์ดาวน์โหลดยังเป็นของเดิม ลองเลือกใหม่อีกครั้ง");
      error.hidden = false;
      waiting(false);
    });
  }
  function later(ms) { clearTimeout(timer); waiting(true); timer = setTimeout(update, ms); }

  form.addEventListener("input", function (e) { if (typed(e.target)) { later(TYPE); } });
  form.addEventListener("change", function (e) {
    var el = e.target;
    if (typed(el)) { return; }  // อัปเดตไปแล้วตอนพิมพ์
    if (el.type === "date" && el.value && !/^[12]\d{3}-\d{2}-\d{2}$/.test(el.value)) { return; }  // ยังพิมพ์ปีไม่ครบ
    if (RESHAPE.indexOf(el.name) >= 0) { reshape = true; }
    later(TICK);
  });
  document.addEventListener("click", function (e) {  // ล็อตที่ยังไม่ปิดงานเลย: ปุ่มลัด "แสดงทุกสถานะ"
    var btn = e.target.closest("[data-live-status]");
    if (btn) { form.elements.status.value = btn.getAttribute("data-live-status"); later(0); }
  });
  form.addEventListener("submit", function (e) { e.preventDefault(); update(); });  // Enter = อัปเดตทันที
})();
