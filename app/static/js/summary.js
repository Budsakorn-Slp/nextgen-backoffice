/* ใบสรุปรายการซ่อม: พิมพ์ / บันทึก PDF จากเบราว์เซอร์ (บันทึกประวัติการพิมพ์ก่อน) */
(function () {
  "use strict";
  var btn = document.querySelector("[data-print-doc]");
  if (!btn) return;
  btn.addEventListener("click", function () {
    var meta = document.querySelector('meta[name="csrf-token"]');
    var body = new FormData();
    body.append("doc_no", btn.getAttribute("data-doc-no") || "");
    fetch(btn.getAttribute("data-log-url"), { method: "POST", body: body,
      headers: { "X-CSRFToken": meta ? meta.content : "", Accept: "application/json" } })
      .catch(function () { /* พิมพ์ได้แม้บันทึกประวัติไม่สำเร็จ */ })
      .finally(function () { window.print(); });
  });
})();
