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
