/* หน้านำเข้า: ใส่ตัวอย่าง, เปิดไฟล์ (CSV อ่านในเครื่อง · Excel แปลงที่เซิร์ฟเวอร์ · PDF ไปหน้าตรวจทาน), นับแถว */
(function () {
  "use strict";
  var text = document.getElementById("sheet_text");
  if (!text) return;
  var count = document.getElementById("sheet-count");

  function rows() {
    var lines = text.value.split(/\r?\n/).filter(function (l) { return l.trim(); });
    // ข้ามแถวเหนือหัวตาราง (Lot / วันที่) และหัวตาราง
    var head = lines.slice(0, 5).findIndex(function (l) { return /รุ่น|model|imei/i.test(l); });
    if (head >= 0) lines = lines.slice(head + 1);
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
  var status = document.getElementById("sheet-file-status");
  function say(msg, bad) {
    if (!status) return;
    status.textContent = msg || "";
    status.className = "small " + (bad ? "text-danger" : "text-secondary");
  }
  function loaded(name, value) {
    text.value = String(value).replace(/^\uFEFF/, "");
    var src = document.getElementById("source_file");
    if (src) src.value = name;  // บันทึกว่านำเข้าจากไฟล์ไหน (ประวัติชุดการนำเข้า)
    update(); file.value = "";
    say(t("เปิดไฟล์ {name} แล้ว — กด “ตรวจสอบข้อมูล”", { name: name }));
    text.scrollIntoView({ block: "center" });
  }
  function openPdf() {
    var pdfForm = document.getElementById("pdf-open-form");
    pdfForm.querySelectorAll("[data-copy]").forEach(function (el) {  // บริษัท / QC ที่เลือกไว้ในหน้านี้
      var from = document.getElementById(el.getAttribute("data-copy"));
      if (from) el.value = from.value;
    });
    say(t("กำลังอ่านแบบฟอร์มส่งมอบ…"));
    pdfForm.submit();
  }
  if (file) {
    file.addEventListener("change", function () {
      var f = file.files && file.files[0];
      if (!f) return;
      if (/\.pdf$/i.test(f.name) || f.type === "application/pdf") return openPdf();
      if (/\.(csv|tsv|txt)$/i.test(f.name)) {
        var reader = new FileReader();
        reader.onload = function () { loaded(f.name, reader.result); };
        reader.readAsText(f, "utf-8");
        return;
      }
      if (!/\.xlsx?$/i.test(f.name)) {
        say(t("รองรับไฟล์ CSV, Excel (.xlsx / .xls) และ PDF เท่านั้น"), true);
        file.value = "";
        return;
      }
      var body = new FormData();
      body.append("csrf_token", document.querySelector("#import-form [name=csrf_token]").value);
      body.append("import_file", f);
      say(t("กำลังเปิดไฟล์ Excel…"));
      fetch(file.getAttribute("data-upload-url"), { method: "POST", body: body, credentials: "same-origin" })
        .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
        .then(function (res) {
          if (res.j.kind === "pdf") return openPdf();
          if (!res.ok) { say(res.j.error || t("เปิดไฟล์ไม่ได้"), true); file.value = ""; return; }
          loaded(f.name, res.j.text);
        })
        .catch(function () { say(t("เปิดไฟล์ไม่ได้"), true); file.value = ""; });
    });
  }

  // วางข้อมูลเองทับไฟล์ → ไม่นับว่ามาจากไฟล์นั้นแล้ว
  text.addEventListener("paste", function () {
    var src = document.getElementById("source_file");
    if (src) src.value = "";
  });

  var preview = document.getElementById("import-preview");
  if (preview) preview.scrollIntoView({ block: "start" });

  // ---------- ตัวอย่างก่อนนำเข้า: แก้ในตาราง ค้นหา/กรอง แบ่งหน้า (ทุกแถวยังส่งไปกับฟอร์ม)
  var table = document.getElementById("import-table");
  if (!table) return;
  var body = table.tBodies[0], size = parseInt(table.getAttribute("data-page-size"), 10) || 10, page = 1;
  var search = document.getElementById("import-search"), show = document.getElementById("import-show");
  var pager = document.getElementById("import-pager"), state = document.getElementById("import-state");
  var go = document.getElementById("import-go"), recheck = document.getElementById("import-recheck");

  function rowText(tr) {
    return Array.prototype.map.call(tr.querySelectorAll("input, select"), function (el) { return el.value; }).join(" ").toLowerCase();
  }
  function render() {
    var q = search.value.trim().toLowerCase(), want = show.value, all = Array.prototype.slice.call(body.rows);
    var hits = all.filter(function (tr) {
      return (!want || tr.getAttribute("data-row") === want) && (!q || rowText(tr).indexOf(q) >= 0);
    });
    var pages = Math.max(1, Math.ceil(hits.length / size));
    page = Math.min(Math.max(page, 1), pages);
    all.forEach(function (tr) { tr.hidden = true; });
    hits.slice((page - 1) * size, page * size).forEach(function (tr) { tr.hidden = false; });
    pager.hidden = all.length <= size && hits.length === all.length;
    pager.querySelector("[data-pager-info]").textContent = t("{n} แถว · หน้า {page} / {pages}", { n: hits.length, page: page, pages: pages });
    pager.querySelector("[data-pager-prev]").disabled = page <= 1;
    pager.querySelector("[data-pager-next]").disabled = page >= pages;
  }
  function stale(message) {  // แก้แล้วต้องตรวจใหม่ก่อนนำเข้า (เซิร์ฟเวอร์ตรวจซ้ำอีกชั้น)
    if (go) go.disabled = true;
    recheck.classList.replace("btn-outline-primary", "btn-primary");
    state.textContent = message;
    state.className = "small import-warn-text";
  }
  search.addEventListener("input", function () { page = 1; render(); });
  show.addEventListener("change", function () { page = 1; render(); });
  pager.querySelector("[data-pager-prev]").addEventListener("click", function () { page--; render(); });
  pager.querySelector("[data-pager-next]").addEventListener("click", function () { page++; render(); });
  body.addEventListener("input", function (e) {
    e.target.classList.add("is-edited");
    stale(t("มีการแก้ไข — กด “ตรวจสอบอีกครั้ง” ก่อนนำเข้า"));
  });
  body.addEventListener("click", function (e) {
    var btn = e.target.closest("[data-row-remove]");
    if (!btn) return;
    btn.closest("tr").remove();
    stale(t("มีการแก้ไข — กด “ตรวจสอบอีกครั้ง” ก่อนนำเข้า"));
    render();
  });
  text.addEventListener("input", function () { stale(t("ข้อมูลในช่องด้านบนเปลี่ยน — กด “ตรวจสอบข้อมูล” ใหม่")); });
  table.parentNode.parentNode.addEventListener("keydown", function (e) {  // Enter ในตาราง = ตรวจสอบอีกครั้ง
    if (e.key !== "Enter" || !e.target.matches("input")) return;
    e.preventDefault();
    if (e.target !== search) recheck.click();
  });
  render();
})();
