/* ตารางใบราคา: พิมพ์แก้หลายช่องแล้วบันทึกครั้งเดียว (ส่งเฉพาะช่องที่แก้) */
(function () {
  "use strict";
  var form = document.querySelector("[data-price-table]");
  if (!form) { return; }
  var inputs = Array.prototype.slice.call(form.querySelectorAll(".pm-input"));
  var count = form.querySelector("[data-price-count]"), reset = form.querySelector("[data-price-reset]");
  var sending = false;

  function clean(v) { return v.replace(/[,\s]/g, ""); }
  function changed(input) { return clean(input.value) !== input.getAttribute("data-saved"); }
  function valid(input) { return /^(\d{1,7}(\.\d{1,2})?)?$/.test(clean(input.value)); }
  function paint(input) {
    var on = changed(input), saved = input.getAttribute("data-saved");
    input.classList.toggle("is-changed", on);
    input.classList.toggle("is-invalid", on && !valid(input));
    input.title = on ? t("เดิม") + " " + (saved || "–") : "";
  }
  function summary() {
    var n = form.querySelectorAll(".pm-input.is-changed").length;
    count.textContent = n ? t("แก้ {n} ช่อง ยังไม่บันทึก", { n: n }) : "";
    reset.hidden = !n;
    return n;
  }
  function move(input, step) {  // ช่องเดียวกันในแถวบน / ล่าง
    var cell = input.closest("td"), row = cell.parentNode;
    row = step > 0 ? row.nextElementSibling : row.previousElementSibling;
    var next = row && row.cells[cell.cellIndex] && row.cells[cell.cellIndex].querySelector(".pm-input");
    if (next) { next.focus(); }
  }

  form.addEventListener("input", function (e) {
    if (e.target.classList.contains("pm-input")) { paint(e.target); summary(); }
  });
  form.addEventListener("focusin", function (e) { if (e.target.classList.contains("pm-input")) { e.target.select(); } });
  form.addEventListener("keydown", function (e) {  // Enter / ลูกศร = เลื่อนขึ้นลงในคอลัมน์, Tab = รุ่นถัดไป
    if (!e.target.classList.contains("pm-input")) { return; }
    if (e.key === "Enter" || e.key === "ArrowDown") { e.preventDefault(); move(e.target, 1); }
    if (e.key === "ArrowUp") { e.preventDefault(); move(e.target, -1); }
  });
  reset.addEventListener("click", function () {
    inputs.filter(changed).forEach(function (input) {
      var saved = input.getAttribute("data-saved"), p = saved.split(".");
      p[0] = p[0].replace(/\B(?=(\d{3})+$)/g, ",");
      input.value = p.join(".");
      paint(input);
    });
    summary();
  });
  form.addEventListener("submit", function (e) {
    var bad = inputs.filter(function (input) { return changed(input) && !valid(input); })[0];
    if (bad) {
      e.preventDefault();
      e.stopImmediatePropagation();
      bad.focus();
      count.textContent = t("ราคาต้องเป็นตัวเลข");
      return;
    }
    sending = true;
    inputs.forEach(function (input) { input.disabled = !changed(input); });
  }, true);
  window.addEventListener("pageshow", function () {
    sending = false;
    inputs.forEach(function (input) { input.disabled = false; paint(input); });
    summary();
  });
  window.addEventListener("beforeunload", function (e) { if (!sending && summary()) { e.preventDefault(); } });
})();
