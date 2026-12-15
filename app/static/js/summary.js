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

/* จอแคบกว่า A4 (มือถือ): ย่อทั้งแผ่นให้พอดีจอ แทนการตัดขอบ — ตอนพิมพ์กลับเป็นขนาดจริง (CSS) */
(function () {
  "use strict";
  var box = document.querySelector("[data-fit-sheet]");
  var sheet = box && box.querySelector(".doc-sheet");
  if (!sheet) return;
  function fit() {
    sheet.style.zoom = "";
    var natural = sheet.offsetWidth, room = box.clientWidth;
    var scale = natural > room ? room / natural : 1;
    box.classList.toggle("is-scaled", scale < 1);
    if (scale < 1) sheet.style.zoom = String(Math.floor(scale * 1000) / 1000);
  }
  window.addEventListener("resize", fit);
  window.addEventListener("beforeprint", function () { sheet.style.zoom = ""; });
  window.addEventListener("afterprint", fit);
  fit();
})();
