/* Global behaviours (ไม่มี inline script เพื่อให้ CSP เข้มงวดได้) */
(function ($) {
  "use strict";

  // แนบ CSRF token ให้ทุก AJAX request ที่ไม่ใช่ GET
  var csrf = $('meta[name="csrf-token"]').attr("content");
  $.ajaxSetup({
    beforeSend: function (xhr, settings) {
      if (!/^(GET|HEAD|OPTIONS|TRACE)$/i.test(settings.type) && !this.crossDomain) {
        xhr.setRequestHeader("X-CSRFToken", csrf);
      }
    }
  });

  // <a data-open-after="url"> ดาวน์โหลดไฟล์ตามลิงก์ แล้วเปิดอีกหน้าในแท็บใหม่ (เช่น Google Sheet ใหม่ไว้นำเข้า CSV)
  $(document).on("click", "a[data-open-after]", function () {
    const url = this.getAttribute("data-open-after");
    if (/^https:\/\/sheets\.new\/?$/.test(url)) window.open(url, "_blank", "noopener");
  });

  // กด "/" เพื่อไปที่ช่องค้นหาด้านบน (ยกเว้นตอนพิมพ์อยู่ในช่องอื่น)
  $(document).on("keydown", function (e) {
    if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey) return;
    if ($(e.target).is("input, textarea, select, [contenteditable]")) return;
    const box = document.querySelector(".header-search input[name=q]");
    if (box && box.offsetParent) { e.preventDefault(); box.focus(); }
  });

  // ปุ่มรูปตา แสดง/ซ่อนรหัสผ่าน ในทุกช่อง password
  $("input[type=password]").each(function () {
    const input = this;
    const wrap = $('<div class="pw-wrap"></div>');
    $(input).before(wrap);
    wrap.append(input);
    const btn = $('<button type="button" class="pw-toggle" aria-pressed="false"><i class="bi bi-eye"></i></button>')
      .attr("aria-label", t("แสดงรหัสผ่าน"));
    wrap.append(btn);
    btn.on("click", function () {
      const show = input.type === "password";
      input.type = show ? "text" : "password";
      btn.attr({"aria-pressed": String(show), "aria-label": t(show ? "ซ่อนรหัสผ่าน" : "แสดงรหัสผ่าน")});
      btn.find("i").attr("class", show ? "bi bi-eye-slash" : "bi bi-eye");
      input.focus();
    });
  });

  // <form data-confirm="..."> ถามยืนยันก่อนส่ง
  $(document).on("submit", "form[data-confirm]", function (e) {
    if (!window.confirm($(this).data("confirm"))) { e.preventDefault(); }
  });
  $(document).on("click", "[data-confirm-submit]", function (e) {
    if (!window.confirm($(this).data("confirm-submit"))) { e.preventDefault(); }
  });

  // กันกดส่งฟอร์มซ้ำ
  $(document).on("submit", "form", function (e) {
    if (e.isDefaultPrevented()) { return; }
    var $btn = $(this).find('button[type="submit"]');
    setTimeout(function () { $btn.prop("disabled", true); }, 0);
  });

  // Tooltip ของเมนูไอคอน
  document.querySelectorAll('[data-bs-toggle="tooltip"]').forEach(function (node) {
    bootstrap.Tooltip.getOrCreateInstance(node);
  });

  // เมนูข้าง: ย่อ/ขยาย (จำไว้ใน cookie เพื่อให้หน้าถัดไปแสดงถูกตั้งแต่โหลด) + tooltip ชื่อเมนูตอนย่อ
  var sbTips = [];
  function sbSync() {
    var collapsed = document.body.classList.contains("sb-collapsed");
    sbTips.forEach(function (t) { t.dispose(); });
    sbTips = [];
    if (collapsed) {
      document.querySelectorAll(".app-sidebar [data-sb-tip]").forEach(function (node) {
        sbTips.push(new bootstrap.Tooltip(node, { title: node.getAttribute("data-sb-tip"), placement: "right" }));
      });
    }
  }
  $(document).on("click", "#sb-toggle", function () {
    var collapsed = document.body.classList.toggle("sb-collapsed");
    document.querySelector(".app-sidebar").classList.toggle("is-collapsed", collapsed);
    this.setAttribute("aria-pressed", collapsed ? "true" : "false");
    document.cookie = "sb_collapsed=" + (collapsed ? "1" : "0") + "; path=/; max-age=31536000; SameSite=Lax";
    sbSync();
  });
  if (window.matchMedia("(min-width: 992px)").matches) { sbSync(); }

  // Permission matrix: เลือกทั้งหมด / ล้าง / สลับทั้งแถว
  $(document).on("click", "[data-perm-all]", function () {
    var on = $(this).data("perm-all") === 1;
    $('input[name="perm"]:not(:disabled)').prop("checked", on);
  });
  $(document).on("click", "[data-perm-toggle-row]", function () {
    var $boxes = $(this).closest("[data-perm-row]").find('input[name="perm"]:not(:disabled)');
    var allOn = $boxes.length === $boxes.filter(":checked").length;
    $boxes.prop("checked", !allOn);
  });
})(jQuery);
