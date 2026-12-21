/* โหลดใน <head> ก่อนเนื้อหา — หน้าก่อนหน้าโชว์ Skeleton ไปแล้ว (app.js จดเวลาไว้ใน sessionStorage)
   → ค้าง Skeleton แบบเดียวกันต่อจนครบ 400ms นับจากที่ขึ้น แล้วค่อย Fade-in เนื้อหาจริง (ไม่ติด ๆ ดับ ๆ)
   ไม่มี Skeleton มาก่อน (หน้ามาเร็วกว่า 250ms) → ไม่ทำอะไร เนื้อหาขึ้นทันที */
(function () {
  "use strict";
  var MIN_SHOWN = 400, FADE = 200;
  var root = document.documentElement, at = 0, kind = "list";
  try {
    at = Number(sessionStorage.getItem("skAt")) || 0;
    kind = sessionStorage.getItem("skKind") || kind;
    sessionStorage.removeItem("skAt");
  } catch (e) { return; }
  var waited = Date.now() - at;
  if (!at || waited < 0 || waited > 60000) { return; }  // ค่าเก่าค้าง (ปิดแท็บไปนาน) ไม่ต้องสนใจ
  var left = Math.max(0, MIN_SHOWN - waited);
  root.setAttribute("data-sk", kind);
  if (left) { root.classList.add("sk-hold"); }
  setTimeout(function () {
    root.classList.remove("sk-hold");
    root.classList.add("sk-reveal");
    setTimeout(function () { root.classList.remove("sk-reveal"); }, FADE + 50);
  }, left);
})();
