/* ใบตรวจรับเครื่อง: ปุ่มพิมพ์ (โหลดรูปให้ครบก่อน) + ไฮไลต์เครื่องที่กำลังดูในรายการด้านซ้าย */
(function () {
  "use strict";
  function photos() { return Array.prototype.slice.call(document.querySelectorAll(".rd-photos img")); }

  function loadAll() {  // รูปแบบ lazy ที่ยังไม่เลื่อนไปถึงจะไม่ออกตอนพิมพ์ → สั่งโหลดแล้วรอ (ไม่เกิน 8 วินาที)
    return Promise.all(photos().map(function (img) {
      img.loading = "eager";
      if (img.complete && img.naturalWidth) { return Promise.resolve(); }
      return new Promise(function (done) {
        img.addEventListener("load", done, { once: true });
        img.addEventListener("error", done, { once: true });
        setTimeout(done, 8000);
      });
    }));
  }

  document.querySelectorAll("[data-rd-print]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      btn.disabled = true;
      loadAll().then(function () { btn.disabled = false; window.print(); });
    });
  });
  window.addEventListener("beforeprint", function () { photos().forEach(function (img) { img.loading = "eager"; }); });

  var links = {};
  document.querySelectorAll("[data-rd-link]").forEach(function (a) { links[a.getAttribute("data-rd-link")] = a; });
  if (!Object.keys(links).length || !("IntersectionObserver" in window)) { return; }
  var seen = new IntersectionObserver(function (entries) {
    entries.forEach(function (e) {
      var link = links[e.target.id];
      if (!e.isIntersecting || !link) { return; }
      Object.keys(links).forEach(function (k) { links[k].classList.remove("is-on"); links[k].removeAttribute("aria-current"); });
      link.classList.add("is-on");
      link.setAttribute("aria-current", "true");
    });
  }, { rootMargin: "-25% 0px -65% 0px" });
  document.querySelectorAll(".rd-device").forEach(function (el) { seen.observe(el); });
})();
