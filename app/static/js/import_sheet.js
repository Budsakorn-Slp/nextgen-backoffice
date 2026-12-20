/* หน้านำเข้า: เลือก/ลากไฟล์ (ตาราง → ตัวอย่างในหน้านี้ · PDF → หน้าตรวจทาน), แก้ไขตัวอย่างก่อนนำเข้า */
(function () {
  "use strict";
  // วิธีใช้งาน: จำว่าผู้ใช้พับไว้ (เปิดหน้าใหม่ก็ยังพับ)
  var guide = document.getElementById("import-guide"), toggle = document.querySelector(".import-guide-toggle");
  if (guide && toggle) {
    try {
      if (localStorage.getItem("importGuide") === "closed") {
        guide.classList.remove("show");
        toggle.classList.add("collapsed");
        toggle.setAttribute("aria-expanded", "false");
      }
      toggle.addEventListener("click", function () {
        localStorage.setItem("importGuide", toggle.getAttribute("aria-expanded") === "true" ? "open" : "closed");
      });
    } catch (e) { /* เบราว์เซอร์ปิด localStorage → ไม่จำ */ }
  }

  var text = document.getElementById("sheet_text");
  if (!text) return;

  var file = document.getElementById("sheet-file"), drop = document.getElementById("import-drop");
  var status = document.getElementById("sheet-file-status");
  var card = document.getElementById("import-file"), counter = document.getElementById("import-file-count");
  function sizeText(n) {
    return n < 1024 * 1024 ? Math.max(1, Math.round(n / 1024)) + " KB" : (n / 1024 / 1024).toFixed(1) + " MB";
  }
  function showFile(f, state, bad) {  // การ์ดไฟล์: ชนิด ชื่อ ขนาด • สถานะ
    card.hidden = counter.hidden = false;
    card.classList.toggle("is-bad", !!bad);
    card.querySelector("[data-file-type]").textContent = (f.name.split(".").pop() || "").slice(0, 4).toUpperCase();
    card.querySelector("[data-file-name]").textContent = f.name;
    card.querySelector("[data-file-size]").textContent = "";
    card.querySelector("[data-file-state]").textContent = sizeText(f.size) + " • " + state;
  }
  function say(msg, bad) {
    status.textContent = msg || "";
    status.className = "mt-3 small " + (bad ? "alert alert-danger py-2 mb-0" : "text-secondary");
  }
  // ไฟล์ไม่ตรงเทมเพลต → แจ้งเป็น modal อย่างเดียว หน้าจอและข้อมูลที่เปิดอยู่คงเดิม
  var formatModal = document.getElementById("format-modal"), before = null;
  function remember() {
    before = { hidden: card.hidden, bad: card.classList.contains("is-bad"), parts: ["type", "name", "size", "state"].map(function (k) {
      return card.querySelector("[data-file-" + k + "]").textContent;
    }) };
  }
  function wrongFormat() {
    if (before) {
      card.hidden = counter.hidden = before.hidden;
      card.classList.toggle("is-bad", before.bad);
      ["type", "name", "size", "state"].forEach(function (k, i) {
        card.querySelector("[data-file-" + k + "]").textContent = before.parts[i];
      });
    }
    say("");
    file.value = "";
    bootstrap.Modal.getOrCreateInstance(formatModal).show();
  }
  if (formatModal.hasAttribute("data-open")) wrongFormat();
  function fail(msg, f) {
    if (f) showFile(f, t("อ่านไฟล์ไม่ได้"), true);
    say(msg, true);
    file.value = "";
  }
  card.querySelector("[data-file-clear]").addEventListener("click", function (e) {
    if (document.getElementById("import-preview")) return;  // มีตัวอย่างอยู่ → ลิงก์เริ่มหน้าใหม่
    e.preventDefault();
    card.hidden = counter.hidden = true;
    text.value = file.value = "";
    say("");
  });
  function loaded(f, value) {  // อ่านได้แล้ว → ตรวจและแสดงตัวอย่างทันที
    text.value = value;
    document.getElementById("source_file").value = f.name;  // บันทึกว่านำเข้าจากไฟล์ไหน (ประวัติชุดการนำเข้า)
    document.getElementById("source_size").value = sizeText(f.size);
    document.getElementById("sheet_url").value = "";
    showFile(f, t("อัปโหลดแล้ว"));
    file.value = "";
    say(t("อ่านไฟล์ {name} แล้ว กำลังตรวจสอบ…", { name: f.name }));
    document.getElementById("import-check").click();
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
  file.addEventListener("change", function () {
    var f = file.files && file.files[0];
    if (!f) return;
    say("");
    remember();
    showFile(f, t("กำลังอ่านไฟล์…"));
    if (/\.pdf$/i.test(f.name) || f.type === "application/pdf") return openPdf();
    if (!/\.(csv|tsv|txt|xlsx?)$/i.test(f.name)) {
      return wrongFormat();
    }
    var body = new FormData();
    body.append("csrf_token", document.querySelector("#import-form [name=csrf_token]").value);
    body.append("import_file", f);
    fetch(file.getAttribute("data-upload-url"), { method: "POST", body: body, credentials: "same-origin" })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
      .then(function (res) {
        if (res.j.kind === "pdf") return openPdf();
        if (res.j.kind === "format") return wrongFormat();
        if (!res.ok) return fail(f.name + ": " + (res.j.error || t("เปิดไฟล์ไม่ได้")), f);
        loaded(f, res.j.text);
      })
      .catch(function () { fail(t("เปิดไฟล์ไม่ได้"), f); });
  });
  ["dragenter", "dragover"].forEach(function (name) {
    drop.addEventListener(name, function (e) { e.preventDefault(); drop.classList.add("is-over"); });
  });
  ["dragleave", "drop"].forEach(function (name) {
    drop.addEventListener(name, function (e) { e.preventDefault(); drop.classList.remove("is-over"); });
  });
  drop.addEventListener("drop", function (e) {
    if (!e.dataTransfer || !e.dataTransfer.files.length) return;
    if (e.dataTransfer.files.length > 1) return fail(t("เลือกได้ทีละ 1 ไฟล์"));
    file.files = e.dataTransfer.files;
    file.dispatchEvent(new Event("change"));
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
  // modal ยืนยัน: สรุปตามที่เลือกอยู่ตอนกด (บริษัท QC ล็อต แก้ได้หลังตรวจ)
  var modal = document.getElementById("import-modal");
  if (modal) modal.addEventListener("show.bs.modal", function () {
    var ready = true;
    modal.querySelectorAll("[data-sum-from]").forEach(function (el) {
      var from = document.getElementById(el.getAttribute("data-sum-from"));
      var value = from && from.value ? (from.options ? from.options[from.selectedIndex].text : from.value.trim()) : "";
      var missing = !value && el.hasAttribute("data-sum-required");
      el.textContent = value || el.getAttribute("data-sum-empty");
      el.classList.toggle("text-danger", missing);
      if (missing) ready = false;
    });
    document.getElementById("import-confirm").disabled = !ready;
  });
  var showBad = document.querySelector("[data-show-bad]");
  if (showBad) showBad.addEventListener("click", function () {
    show.value = "bad"; page = 1; render();
    table.scrollIntoView({ block: "center" });
  });
  table.parentNode.parentNode.addEventListener("keydown", function (e) {  // Enter ในตาราง = ตรวจสอบอีกครั้ง
    if (e.key !== "Enter" || !e.target.matches("input")) return;
    e.preventDefault();
    if (e.target !== search) recheck.click();
  });
  render();
})();
