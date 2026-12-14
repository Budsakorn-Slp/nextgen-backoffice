/* ฟอร์มแก้ไขงาน: ติ๊กอาการ (ราคาตามใบราคา) + แถวรายการเพิ่มเติม, รวมเป็นราคาประเมิน */
(function ($) {
  "use strict";
  var $root = $("[data-items]");
  if (!$root.length) { return; }
  var $list = $root.find("[data-item-list]");
  var tpl = $root.find("[data-item-template]")[0];
  var $estimate = $("[data-estimate]");

  function num(v) { var n = parseFloat(String(v || "").replace(/,/g, "")); return isNaN(n) ? null : n; }
  function sum() {
    var s = 0, any = false;
    $root.find("[data-fault-tick]:checked").each(function () {
      var v = num(this.getAttribute("data-price")); if (v !== null) { s += v; any = true; }
    });
    $list.find("[data-item-price]").each(function () { var v = num(this.value); if (v !== null) { s += v; any = true; } });
    return any ? s : null;
  }
  // ราคาประเมินที่ตรงกับยอดรวมเดิม (หรือว่าง) = ยังไม่ได้แก้เอง → อัปเดตตามที่ติ๊ก
  var start = sum(), est = num($estimate.val());
  var estimateTouched = est !== null && (start === null || Math.abs(est - start) > 0.005);
  function total() {
    if (estimateTouched) { return; }
    var s = sum();
    $estimate.val(s === null ? "" : s.toFixed(2));
  }

  $root.on("click", "[data-item-add]", function () {
    $list.append(document.importNode(tpl.content, true));
    $list.find("[data-item-desc]").last().trigger("focus");
  });
  $root.on("click", "[data-item-remove]", function () { $(this).closest("[data-item-row]").remove(); total(); });
  $root.on("change", "[data-fault-tick]", total);
  $root.on("input", "[data-item-price]", total);
  $estimate.on("input", function () { estimateTouched = this.value !== ""; });
})(jQuery);
