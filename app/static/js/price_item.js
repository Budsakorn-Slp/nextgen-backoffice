/* หน้าแก้ราคา: พิมพ์หลายรุ่นแล้วบันทึกครั้งเดียว (ส่งเฉพาะช่องที่แก้) */
(function () {
  "use strict";
  var form = document.querySelector("[data-price-form]");
  if (!form) { return; }
  var inputs = Array.prototype.slice.call(form.querySelectorAll(".price-edit"));
  var count = form.querySelector("[data-price-count]"), sending = false;
  var badges = document.querySelectorAll("[data-price-badge]");
  if (!inputs.length) { return; }

  function clean(v) { return v.replace(/[,\s]/g, ""); }
  function changed(input) { return clean(input.value) !== input.getAttribute("data-saved"); }
  function refresh() {
    var n = 0;
    inputs.forEach(function (input) {
      var row = input.closest(".price-row"), was = row.querySelector("[data-price-was]"), on = changed(input);
      var saved = input.getAttribute("data-saved");
      n += on ? 1 : 0;
      row.classList.toggle("is-changed", on);
      was.hidden = !on;
      was.textContent = !on ? "" : t("เดิม") + " " + (saved || "–");
      row.querySelector("[data-price-clear]").disabled = !input.value;
    });
    badges.forEach(function (b) { b.textContent = n ? " (" + n + ")" : ""; });
    count.textContent = n ? t("แก้ {n} รุ่น ยังไม่บันทึก", { n: n }) : "";
    return n;
  }

  function visibleSave() {  // จอใหญ่ = ปุ่มด้านบน, มือถือ = ปุ่มล่างจอ
    return Array.prototype.filter.call(document.querySelectorAll("[data-price-save]"), function (b) { return b.offsetParent; })[0];
  }

  form.addEventListener("input", refresh);
  form.addEventListener("focusin", function (e) { if (e.target.classList.contains("price-edit")) { e.target.select(); } });
  form.addEventListener("keydown", function (e) {  // Enter = ไปรุ่นถัดไป ไม่ส่งฟอร์มก่อนพิมพ์ครบ
    var i = inputs.indexOf(e.target);
    if (e.key !== "Enter" || i < 0) { return; }
    e.preventDefault();
    (inputs[i + 1] || visibleSave()).focus();
  });
  form.addEventListener("click", function (e) {  // ถังขยะ = ล้างช่อง (ลบจริงตอนกดบันทึก)
    var btn = e.target.closest("[data-price-clear]");
    if (!btn) { return; }
    var input = btn.closest(".price-row").querySelector(".price-edit");
    input.value = "";
    refresh();
    input.focus();
  });
  form.addEventListener("submit", function () {
    sending = true;
    inputs.forEach(function (input) { input.disabled = !changed(input); });
  });
  window.addEventListener("pageshow", function () {
    sending = false;
    inputs.forEach(function (input) { input.disabled = false; });
    refresh();
  });
  window.addEventListener("beforeunload", function (e) { if (!sending && refresh()) { e.preventDefault(); } });
  var del = document.getElementById("del-form");
  if (del) { del.addEventListener("submit", function () { sending = true; }); }
})();
