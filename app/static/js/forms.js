/* พฤติกรรมของฟอร์มลูกค้า/อุปกรณ์ */
(function ($) {
  "use strict";

  // กรองรุ่นตามยี่ห้อ
  $("[data-brand-select]").each(function () {
    var $brand = $(this);
    var $model = $brand.closest("form").find("[data-model-select]");
    var $all = $model.find("option").clone();
    function filter() {
      var brand = $brand.val(), current = $model.val();
      $model.empty().append($all.filter(function () {
        var own = $(this).data("brand");
        return !own || !brand || String(own) === brand;
      }).clone());
      $model.val(current);
      if ($model.val() === null) { $model.val(""); }
    }
    $brand.on("change", filter);
    filter();
  });

  // รหัสสาขาใช้เฉพาะนิติบุคคล
  var $type = $("#customer_type");
  if ($type.length) {
    var toggle = function () { $("[data-corporate-only]").toggle($type.val() === "CORPORATE"); };
    $type.on("change", toggle);
    toggle();
  }

  // ค้นหาและเลือกลูกค้า (ย้ายเจ้าของเครื่อง)
  $("[data-customer-picker]").each(function () {
    var $root = $(this), $input = $root.find('input[type="search"]'), $id = $root.find('input[type="hidden"]');
    var $list = $root.find(".picker-results"), $submit = $root.closest("form").find("[data-picker-submit]");
    var timer, seq = 0;
    $input.on("input", function () {
      $id.val(""); $submit.prop("disabled", true);
      clearTimeout(timer);
      var q = $input.val().trim();
      if (q.length < 2) { $list.empty(); return; }
      timer = setTimeout(function () {
        var mine = ++seq;
        $.getJSON($root.data("url"), { q: q }).done(function (res) {
          if (mine !== seq) { return; }   // ทิ้งผลที่ตอบช้ากว่าคำค้นล่าสุด
          $list.empty();
          if (!res.items.length) { $list.append($('<div class="list-group-item text-secondary">').text(t("ไม่พบลูกค้า"))); }
          res.items.forEach(function (c) {
            var label = c.code + " · " + c.name + " · " + c.phone;
            $('<button type="button" class="list-group-item list-group-item-action">').text(label)
              .on("click", function () { $id.val(c.id); $input.val(label); $list.empty(); $submit.prop("disabled", false); })
              .appendTo($list);
          });
        });
      }, 250);
    });
  });
})(jQuery);

/* เปลี่ยนตัวเลือกแล้วส่งฟอร์ม GET ทันที */
(function ($) {
  "use strict";
  $(document).on("change", "select[data-autosubmit]", function () { this.form.submit(); });
})(jQuery);
