/* ฟอร์มรับเครื่อง/แก้ไขงาน: เพิ่ม-ลบแถวรายการซ่อม, ใส่ราคาอ้างอิง, รวมราคาประเมิน */
(function ($) {
  "use strict";
  var $root = $("[data-items]");
  if (!$root.length) { return; }
  var prices = $root.data("prices") || {};
  var $list = $root.find("[data-item-list]");
  var tpl = $root.find("[data-item-template]")[0];
  var $estimate = $("[data-estimate]");
  var estimateTouched = $estimate.val() !== "";

  function addRow() {
    $list.append(document.importNode(tpl.content, true));
    $list.find("[data-item-fault]").last().trigger("focus");
  }
  function total() {
    var sum = 0, any = false;
    $list.find("[data-item-price]").each(function () {
      var v = parseFloat(String(this.value).replace(/,/g, ""));
      if (!isNaN(v)) { sum += v; any = true; }
    });
    if (any && !estimateTouched) { $estimate.val(sum.toFixed(2)); }
  }

  $root.on("click", "[data-item-add]", addRow);
  $root.on("click", "[data-item-remove]", function () { $(this).closest("[data-item-row]").remove(); total(); });
  $root.on("change", "[data-item-fault]", function () {
    var $row = $(this).closest("[data-item-row]");
    var price = prices[this.value];
    var $price = $row.find("[data-item-price]");
    if (price !== undefined && !$price.val()) { $price.val(price); }
    total();
  });
  $root.on("input", "[data-item-price]", total);
  $estimate.on("input", function () { estimateTouched = this.value !== ""; });

  if (!$list.children().length) { addRow(); }
  // เปลี่ยนเครื่อง → โหลดหน้าใหม่เพื่อดึงราคาอ้างอิงของรุ่นนั้น (คงค่าที่กรอกไม่ได้ จึงทำเฉพาะตอนยังไม่กรอก)
  $("[data-device-radio]").on("change", function () {
    var url = new URL(window.location.href);
    url.searchParams.set("device_id", this.value);
    var dirty = $("textarea, input[type=text], [data-item-price]").filter(function () { return this.value; }).length;
    if (!dirty) { window.location.href = url.toString(); }
  });
})(jQuery);
