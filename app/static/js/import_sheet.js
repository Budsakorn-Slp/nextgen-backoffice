/* แท็บเพิ่มหลายเครื่อง: ใส่ตัวอย่าง, เปิดไฟล์ CSV (อ่านในเครื่อง ไม่อัปโหลด), นับแถว, เลื่อนไปผลตรวจ */
(function () {
  "use strict";
  var text = document.getElementById("sheet_text");
  if (!text) return;
  var count = document.getElementById("sheet-count");

  function rows() {
    var lines = text.value.split(/\r?\n/).filter(function (l) { return l.trim(); });
    if (lines.length && /รุ่น|model|imei/i.test(lines[0])) lines.shift();  // หัวตาราง
    return lines.length;
  }
  function update() { var n = rows(); count.textContent = n ? t("พบข้อมูล {n} แถว", { n: n }) : ""; }
  text.addEventListener("input", update);
  update();

  var sample = document.getElementById("sheet-sample");
  var tpl = document.getElementById("sheet-sample-data");
  if (sample && tpl) {
    sample.addEventListener("click", function () {
      if (text.value.trim() && !window.confirm(t("แทนที่ข้อมูลในช่องด้วยตัวอย่าง?"))) return;
      text.value = tpl.innerHTML.trim().replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">");
      update();
      text.focus();
    });
  }

  var file = document.getElementById("sheet-file");
  if (file) {
    file.addEventListener("change", function () {
      var f = file.files && file.files[0];
      if (!f) return;
      if (/\.xlsx?$/i.test(f.name)) {
        window.alert(t("ไฟล์ Excel ให้คัดลอกตารางมาวาง หรือบันทึกเป็น CSV ก่อน"));
        file.value = "";
        return;
      }
      var reader = new FileReader();
      reader.onload = function () {
        text.value = String(reader.result).replace(/^\uFEFF/, "");
        var src = document.getElementById("source_file");
        if (src) src.value = f.name;  // บันทึกว่านำเข้าจากไฟล์ไหน (ประวัติชุดการนำเข้า)
        update(); file.value = "";
      };
      reader.readAsText(f, "utf-8");
    });
  }

  // วางข้อมูลเองทับไฟล์ → ไม่นับว่ามาจากไฟล์นั้นแล้ว
  text.addEventListener("paste", function () {
    var src = document.getElementById("source_file");
    if (src) src.value = "";
  });

  var preview = document.getElementById("import-preview");
  if (preview) preview.scrollIntoView({ block: "start" });
})();
