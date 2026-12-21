/* ใบปะหน้ากล่อง: ติ๊ก / แก้ข้อความ แล้วตัวอย่างเปลี่ยนทันที (ไม่ต้องโหลดหน้าใหม่) · เตือนเมื่อข้อมูลล้นสติกเกอร์ */
(function () {
  "use strict";
  var form = document.querySelector("[data-lbl-form]");
  if (!form) return;
  var body = document.querySelector("[data-lbl-body]");
  var warn = document.querySelector("[data-lbl-overflow]");

  function line(key) { return document.querySelector('[data-lbl-line="' + key + '"]'); }
  function input(key) { return form.querySelector('[data-lbl-input="' + key + '"]'); }
  function toggle(key) { return form.querySelector('[data-lbl-toggle="' + key + '"]'); }

  function refresh(key) {
    var el = line(key), inp = input(key);
    if (!el || !inp) return;
    var text = inp.value.replace(/\s+/g, " ").trim();
    var box = el.querySelector('[data-lbl-value="' + key + '"]');
    if (box) box.textContent = text;
    var on = key === "note" ? true : !!(toggle(key) && toggle(key).checked);
    el.classList.toggle("d-none", !on || !text);
  }

  function checkOverflow() {
    if (!body || !warn) return;
    var label = body.closest(".lbl");
    warn.classList.toggle("d-none", label.scrollHeight <= label.clientHeight + 1 && body.scrollHeight <= body.clientHeight + 1);
  }

  form.addEventListener("input", function (e) {
    var key = e.target.getAttribute("data-lbl-input");
    if (!key) return;
    if (key !== "note" && toggle(key) && e.target.value.trim()) toggle(key).checked = true;  // พิมพ์แล้ว = เลือกช่องนั้น
    refresh(key);
    checkOverflow();
  });
  form.addEventListener("change", function (e) {
    var key = e.target.getAttribute("data-lbl-toggle");
    if (!key) return;
    refresh(key);
    checkOverflow();
  });
  window.addEventListener("load", checkOverflow);
  checkOverflow();
})();
