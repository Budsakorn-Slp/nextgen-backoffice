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

/* หน้าดาวน์โหลด PDF (แผ่น A4 เดียวกับตัวอย่าง): เปิดหน้าต่างบันทึกเป็น PDF ให้ทันที */
(function () {
  "use strict";
  var btn = document.querySelector("[data-print-now]");
  if (!btn) return;
  btn.addEventListener("click", function () { window.print(); });
  if (btn.hasAttribute("data-no-auto")) return;  // เอกสารรับ / ส่งเครื่อง: รอแนบรูปก่อน แล้วกดเอง
  window.addEventListener("load", function () { setTimeout(function () { window.print(); }, 300); });
})();

/* เอกสารรับ / ส่งเครื่อง: แนบรูปถ่ายตอนรับ-ส่ง (รถ / คนขับ / กล่อง) จากเครื่อง — แสดงในเอกสารเท่านั้น ไม่อัปโหลดเข้าระบบ */
(function () {
  "use strict";
  var pick = document.querySelector("[data-handover-pick]");
  var box = document.querySelector("[data-handover-shots]");
  var grid = box && box.querySelector("[data-handover-grid]");
  if (!pick || !grid) return;
  pick.addEventListener("change", function () {
    Array.prototype.forEach.call(pick.files || [], function (file) {
      if (!/^image\//.test(file.type)) return;
      var fig = document.createElement("figure");
      var img = document.createElement("img");
      img.src = URL.createObjectURL(file);
      img.alt = file.name;
      var rm = document.createElement("button");
      rm.type = "button";
      rm.className = "btn btn-sm btn-light ho-shot-remove";
      rm.setAttribute("aria-label", "ลบรูป " + file.name);
      rm.innerHTML = '<i class="bi bi-x-lg"></i>';
      rm.addEventListener("click", function () { fig.remove(); box.classList.toggle("has-shots", grid.children.length > 0); });
      fig.appendChild(img);
      fig.appendChild(rm);
      grid.appendChild(fig);
    });
    pick.value = "";
    box.classList.toggle("has-shots", grid.children.length > 0);
  });
})();
