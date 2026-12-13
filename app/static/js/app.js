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
