/* ใบตรวจรับเครื่อง: ติ๊กเลือกเครื่อง แบ่งหน้าตาราง (ทุกแถวส่งไปกับฟอร์ม) และคัดลอกลิงก์ */
(function () {
  "use strict";
  document.querySelectorAll("[data-auto-submit]").forEach(function (box) {
    box.addEventListener("change", function () {
      if (box.form.q) { box.form.q.value = ""; }  // เลือกล็อต = เลิกค้นหา
      box.form.submit();
    });
  });

  document.querySelectorAll("[data-copy-link]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var input = document.getElementById(btn.getAttribute("data-copy-link"));
      function done() {
        btn.textContent = t("คัดลอกแล้ว");
        setTimeout(function () { btn.textContent = t("คัดลอก"); }, 2000);
      }
      function fallback() { input.select(); if (document.execCommand("copy")) { done(); } }
      if (navigator.clipboard && window.isSecureContext) { navigator.clipboard.writeText(input.value).then(done, fallback); }
      else { fallback(); }
    });
  });

  var table = document.getElementById("report-table");
  if (!table) { return; }
  var rows = Array.prototype.slice.call(table.tBodies[0].rows);
  var size = parseInt(table.getAttribute("data-page-size"), 10), page = 1;
  var pager = document.getElementById("report-pager"), all = document.querySelector("[data-report-all]");
  var boxes = rows.map(function (tr) { return tr.querySelector("[name=ids]"); });

  function count() {
    var n = boxes.filter(function (b) { return b.checked; }).length;
    document.querySelector("[data-report-count]").textContent = n;
    document.querySelectorAll("[data-report-go]").forEach(function (b) { b.disabled = !n; });
    all.checked = n === boxes.length;
    all.indeterminate = n > 0 && n < boxes.length;
  }
  function render() {
    var pages = Math.max(1, Math.ceil(rows.length / size));
    page = Math.min(Math.max(page, 1), pages);
    rows.forEach(function (tr, i) { tr.hidden = Math.floor(i / size) !== page - 1; });
    pager.hidden = pages === 1;
    pager.querySelector("[data-pager-info]").textContent = t("{n} เครื่อง · หน้า {page} / {pages}", { n: rows.length, page: page, pages: pages });
    pager.querySelector("[data-pager-prev]").disabled = page <= 1;
    pager.querySelector("[data-pager-next]").disabled = page >= pages;
  }
  all.addEventListener("change", function () { boxes.forEach(function (b) { b.checked = all.checked; }); count(); });
  table.tBodies[0].addEventListener("change", count);
  pager.querySelector("[data-pager-prev]").addEventListener("click", function () { page--; render(); });
  pager.querySelector("[data-pager-next]").addEventListener("click", function () { page++; render(); });
  render();
  count();
})();
