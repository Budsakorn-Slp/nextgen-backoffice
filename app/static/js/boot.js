/* โหลดใน <head> ก่อนเนื้อหา — หน้าก่อนหน้าขึ้นหน้าโหลดไว้แล้ว (app.js จดเวลาไว้ใน sessionStorage) → ทำต่อให้จบที่หน้านี้
   page = เปลี่ยนเมนู: หน้าขาว "กำลังโหลด" ค้างจนหน้านี้ครบ (รูป ฟอนต์ ตาราง) แล้วค่อยเผยทั้งหน้า
   same = กรอง / เปลี่ยนหน้าในตารางเดิม: แท่งทับเฉพาะแถวข้อมูล
   ทั้งสองแบบค้างรวมอย่างน้อย 400ms นับจากที่ขึ้น (ไม่ติด ๆ ดับ ๆ) */
(function () {
  "use strict";
  var MIN_SHOWN = 400, FADE = 200, MAX_WAIT = 8000;  // รูปโหลดค้าง → ไม่กันผู้ใช้เกิน 8 วินาที
  var root = document.documentElement, at = 0, kind = "page";
  try {
    at = Number(sessionStorage.getItem("ldAt")) || 0;
    kind = sessionStorage.getItem("ldKind") || kind;
    sessionStorage.removeItem("ldAt");
  } catch (e) { return; }
  var waited = Date.now() - at;
  if (!at || waited < 0 || waited > 60000) { return; }  // ค่าเก่าค้าง (ปิดแท็บไปนาน) ไม่ต้องสนใจ
  root.setAttribute("data-ld", kind);
  root.classList.add("ld-hold");
  var done = false;
  function reveal() {
    if (done) { return; }
    done = true;
    setTimeout(function () {
      root.classList.remove("ld-hold");
      root.classList.add("ld-reveal");
      setTimeout(function () { root.classList.remove("ld-reveal"); }, FADE + 50);
    }, Math.max(0, MIN_SHOWN - (Date.now() - at)));
  }
  if (kind === "same") { reveal(); return; }
  window.addEventListener("load", reveal);
  setTimeout(reveal, MAX_WAIT);
})();
