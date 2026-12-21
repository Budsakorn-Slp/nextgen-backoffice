/* ข้อมูลหลัก โหมดแก้ไขทั้งหน้า: ไฮไลต์ช่องที่แก้ นับจำนวน ส่งเฉพาะแถวที่เปลี่ยน และเตือนก่อนออกจากหน้าถ้ายังไม่บันทึก */
(function () {
  "use strict";
  var form = document.querySelector("form[data-md-edit]");
  if (!form) { return; }
  var inputs = Array.prototype.slice.call(form.querySelectorAll(".md-input"));
  var counts = form.querySelectorAll("[data-md-count]");
  var sending = false;

  function changed(input) { return input.value.trim().replace(/\s+/g, " ") !== input.getAttribute("data-saved"); }
  function paint(input) {
    var on = changed(input);
    input.classList.toggle("is-changed", on);
    input.title = on ? t("เดิม") + " " + (input.tagName === "SELECT"
      ? (Array.prototype.filter.call(input.options, function (o) { return o.value === input.getAttribute("data-saved"); })[0] || {}).text || "–"
      : input.getAttribute("data-saved") || "–") : "";
  }
  function rows() {
    return Array.prototype.filter.call(form.querySelectorAll("[data-md-row]"), function (row) {
      return Array.prototype.some.call(row.querySelectorAll(".md-input"), changed);
    });
  }
  function summary() {
    var n = rows().length;
    Array.prototype.forEach.call(counts, function (c) { c.textContent = n ? t("แก้ {n} รายการ ยังไม่บันทึก", { n: n }) : ""; });
    return n;
  }

  inputs.forEach(paint);
  summary();
  form.addEventListener("input", function (e) { if (e.target.classList.contains("md-input")) { paint(e.target); summary(); } });
  form.addEventListener("change", function (e) { if (e.target.classList.contains("md-input")) { paint(e.target); summary(); } });
  form.addEventListener("submit", function () {
    sending = true;
    var dirty = rows();
    Array.prototype.forEach.call(form.querySelectorAll("[data-md-row]"), function (row) {  // ส่งเฉพาะแถวที่แก้ (ทั้งแถว)
      var keep = dirty.indexOf(row) >= 0;
      Array.prototype.forEach.call(row.querySelectorAll(".md-input"), function (el) { el.disabled = !keep; });
    });
  });
  window.addEventListener("pageshow", function () {
    sending = false;
    inputs.forEach(function (el) { el.disabled = false; });
  });
  window.addEventListener("beforeunload", function (e) { if (!sending && summary()) { e.preventDefault(); } });
})();
