/* ใบสรุปรายการซ่อม: พิมพ์รายละเอียด / แนบรูปทีละเครื่อง → ขึ้นท้ายแผ่น A4 ทันที · ออกจากช่อง = บันทึกเฉพาะช่องนั้นลงงานของเครื่อง */
(function () {
  "use strict";
  var card = document.querySelector("[data-details-editor]");
  var pages = window.docPages;
  if (!card || !pages || !window.fetch) { return; }
  var t = window.t || function (s) { return s; };
  var csrf = document.querySelector('meta[name="csrf-token"]').content;
  var current = "", device = "", shots = [], hide = [], loadSeq = 0, paint = null, dirty = {}, saving = 0, problem = "", chain = Promise.resolve();

  function $(sel) { return card.querySelector(sel); }
  function fields() { return Array.prototype.slice.call(card.querySelectorAll("[data-detail-field]")); }
  function option(id) { return id ? $('[data-detail-pick] option[value="' + id + '"]') : null; }
  function mode() { return card.getAttribute("data-key").split("|")[0]; }
  function status(text, bad) {
    var el = $("[data-detail-status]");
    if (el) { el.textContent = text; el.className = "small " + (bad ? "text-danger" : "text-secondary"); }
  }
  function unsaved() { return saving > 0 || Object.keys(dirty).length > 0; }
  function lock() { document.querySelector("[data-live-head]").classList.toggle("is-saving", unsaved()); }  // ดาวน์โหลดได้เมื่อบันทึกครบ

  function block(id, make) {  // กรอบของเครื่องนี้ในแผ่น A4 · ยังไม่มี → สร้างจากแม่แบบ วางตามลำดับเครื่อง
    var src = pages.source, found = src.querySelector('[data-detail="' + id + '"]');
    var opt = option(id), tpl = $("[data-detail-template]"), anchor = src.querySelector("[data-detail-anchor]");
    if (found || !make || !opt || !tpl || !anchor) { return found; }
    var el = tpl.content.querySelector(".case-block").cloneNode(true);
    el.setAttribute("data-detail", id);
    el.querySelector("[data-detail-no]").textContent = opt.getAttribute("data-no");
    el.querySelector("[data-detail-title]").textContent = opt.getAttribute("data-title");
    var before = Array.prototype.filter.call(src.querySelectorAll("[data-detail]"), function (b) {
      var o = option(b.getAttribute("data-detail"));
      return o && o.index > opt.index;
    })[0];
    src.insertBefore(el, before || anchor);
    return el;
  }
  function image(url) {
    var img = document.createElement("img");
    img.src = url;
    img.alt = t("ภาพประกอบ");
    return img;
  }
  function filled(data) {  // เครื่องนี้มีอะไรให้แสดงไหม: พิมพ์ไว้ หรือมีรูป (เงื่อนไขเดียวกับ summary.details)
    var tpl = $("[data-detail-template]");
    return data.edited || (!!tpl && tpl.content.querySelector(".case-block").hasAttribute("data-shots") &&
      data.hide.indexOf("photos") < 0 && data.photos.some(function (p) { return p.on; }));
  }
  function render(id, values, list, off) {  // ค่าของเครื่องหนึ่ง → กรอบในแผ่น A4 (สร้างใหม่ทุกครั้ง หัวข้อที่เคยซ่อนจะได้กลับมา)
    var el = block(id, false);
    if (el) { el.remove(); }
    if (off.indexOf("*") >= 0) { pages.refresh(); return; }
    el = block(id, true);
    if (!el) { return; }
    Object.keys(values).forEach(function (key) {
      var cell = el.querySelector('[data-detail-cell="' + key + '"]');
      if (cell && off.indexOf(key) >= 0) { cell.parentNode.remove(); }
      else if (cell) { cell.textContent = (values[key] || "").trim() || "-"; }
    });
    var on = el.hasAttribute("data-shots") && off.indexOf("photos") < 0 ? list.filter(function (p) { return p.on; }) : [];
    for (var i = 0; i < on.length; i += 3) {  // แถวละ 3 รูป เหมือน _case_block.html
      var tr = document.createElement("tr"), th = document.createElement("th"), grid = document.createElement("div");
      tr.className = "case-shots";
      th.textContent = i ? "" : t("ภาพประกอบ");
      on.slice(i, i + 3).forEach(function (p) { grid.appendChild(image(p.url)); });
      tr.appendChild(th);
      tr.appendChild(document.createElement("td")).appendChild(grid);
      el.querySelector("tbody").appendChild(tr);
    }
    pages.refresh();
  }
  function draw() {  // ค่าในช่องพิมพ์ → แผ่น A4
    paint = null;
    if (!current) { return; }
    var made = !block(current, false), values = { device: device };
    fields().forEach(function (f) { values[f.getAttribute("data-detail-field")] = f.value; });
    render(current, values, shots, hide);
    if (made) { show(); }  // เพิ่งเพิ่มเครื่องนี้ → เลื่อนให้เห็นตรงที่กำลังพิมพ์
  }
  function show() {
    var el = document.querySelector('.doc-sheet-page [data-detail="' + current + '"]');
    if (el) { el.scrollIntoView({ block: "center", behavior: "smooth" }); }
  }
  function thumbs() {  // รูปของงานนี้ให้กดเลือก
    var box = $("[data-detail-shots]");
    if (!box) { return; }
    box.replaceChildren.apply(box, shots.map(function (p) {
      var btn = document.createElement("button");
      btn.type = "button";
      btn.setAttribute("data-shot-id", p.id);
      btn.setAttribute("aria-pressed", String(p.on));
      btn.setAttribute("aria-label", t("แสดงรูปนี้ในเอกสาร"));
      btn.appendChild(image(p.url));
      if (p.on) { btn.appendChild(document.createElement("i")).className = "bi bi-check-circle-fill"; }
      return btn;
    }));
  }
  function ticks() {  // ช่องติ๊กแสดง / ไม่แสดง ตามเครื่องที่เลือก
    Array.prototype.forEach.call(card.querySelectorAll("[data-detail-show]"), function (c) {
      c.checked = hide.indexOf(c.getAttribute("data-detail-show")) < 0;
    });
  }
  function fill(data) {
    device = data.device;
    if (!saving) { hide = data.hide; ticks(); }  // ยังมีคิวบันทึก → คงที่เพิ่งติ๊กไว้
    shots = data.photos;
    thumbs();
    $("[data-detail-device]").textContent = data.device;
    fields().forEach(function (f) {
      var key = f.getAttribute("data-detail-field");
      if (!(key in dirty) && f !== document.activeElement) { f.value = data.values[key] || ""; }
    });
  }
  function ask(url, body) {
    return fetch(url, { method: body ? "POST" : "GET", body: body, credentials: "same-origin", headers: { Accept: "application/json", "X-CSRFToken": csrf } })
      .then(function (r) {
        return r.json().catch(function () { throw new Error(""); }).then(function (d) {
          if (!r.ok) { throw new Error(d.error || ""); }
          return d;
        });
      });
  }
  function pick(id) {
    var opt = option(id), mine = ++loadSeq;
    current = ""; dirty = {}; device = ""; shots = []; hide = [];
    thumbs(); ticks();
    $("[data-detail-fields]").disabled = true;
    fields().forEach(function (f) { f.value = ""; });
    status("");
    if (!opt) { lock(); return; }
    ask(opt.getAttribute("data-url")).then(function (data) {
      if (mine !== loadSeq) { return; }
      current = id;
      fill(data);
      $("[data-detail-fields]").disabled = false;
      show();
    }).catch(function (e) { if (mine === loadSeq) { status(e.message || t("เปิดข้อมูลเครื่องนี้ไม่สำเร็จ ลองเลือกใหม่อีกครั้ง"), true); } });
  }
  function save(f) {
    var id = current, key = f.getAttribute("data-detail-field");
    if (!id || !(key in dirty) || !option(id)) { return; }
    if (paint) { clearTimeout(paint); draw(); }  // วาดที่ค้างให้จบก่อน ไม่งั้นมาทับผลหลังบันทึก
    var body = new FormData();
    body.append(key, f.value);
    delete dirty[key];
    send(id, option(id).getAttribute("data-url"), body, t("กำลังบันทึก…"), function () {
      if (id === current && !(key in dirty)) { dirty[key] = true; }
      return t("บันทึกไม่สำเร็จ — ข้อความยังอยู่ในช่อง กดในช่องแล้วออกอีกครั้งเพื่อลองใหม่");
    });
  }
  function toggle(btn) {  // เลือก / เอารูปออกจากเอกสาร
    var id = current, shot = shots.filter(function (p) { return String(p.id) === btn.getAttribute("data-shot-id"); })[0];
    if (!id || !shot) { return; }
    shot.on = !shot.on;
    thumbs();
    var again = $('[data-shot-id="' + shot.id + '"]');
    if (again) { again.focus(); }
    draw();
    var body = new FormData();
    body.append("photos", shots.filter(function (p) { return p.on; }).map(function (p) { return p.id; }).join(","));
    send(id, option(id).getAttribute("data-url"), body, t("กำลังบันทึก…"), function () {
      if (id === current) { shot.on = !shot.on; thumbs(); draw(); }
      return t("บันทึกรูปไม่สำเร็จ ลองกดใหม่อีกครั้ง");
    });
  }
  function showing(box) {  // ติ๊ก = แสดง · เอาออก = ไม่แสดงในเอกสาร (ข้อมูลยังเก็บไว้)
    var id = current, key = box.getAttribute("data-detail-show");
    if (!id) { return; }
    function flip(on) { hide = hide.filter(function (k) { return k !== key; }).concat(on ? [] : [key]); }
    flip(box.checked);
    var on = box.checked, body = new FormData();
    body.append("hide", hide.join(","));
    var filled = option(id).hasAttribute("data-filled");
    if (filled || mode() === "all" || Object.keys(dirty).length) { draw(); }
    send(id, option(id).getAttribute("data-url"), body, t("กำลังบันทึก…"), function () {
      if (id === current) { flip(!on); ticks(); draw(); }
      return t("บันทึกไม่สำเร็จ ลองกดใหม่อีกครั้ง");
    });
  }
  function upload(input) {  // ส่งทีละรูป: เห็นความคืบหน้า และรูปที่ผิดไม่ทำให้รูปอื่นหาย
    var id = current, files = Array.prototype.slice.call(input.files || []);
    input.value = "";
    if (!id || !option(id)) { return; }
    var url = option(id).getAttribute("data-photo-url"), all = files.length;
    files = files.filter(function (f) { return !/^video\//.test(f.type); });  // เอกสารแนบได้เฉพาะรูป ไม่ต้องเสียเวลาส่งวิดีโอ
    if (files.length < all) {
      problem = files.length ? t("แนบในเอกสารได้เฉพาะรูปภาพ") : "";
      status(t("แนบในเอกสารได้เฉพาะรูปภาพ"), true);
    }
    files.forEach(function (file, i) {
      var body = new FormData();
      body.append("files", file);
      send(id, url, body, t("กำลังอัปโหลดรูป {n}/{m}…", { n: i + 1, m: files.length }), function () {
        return t("แนบรูปไม่สำเร็จ") + ": " + file.name;
      });
    });
  }
  function send(id, url, body, busy, failed) {  // ต่อคิวทีละคำขอ → ผลไม่สลับลำดับ
    saving++; lock();
    chain = chain.then(function () { status(busy); return ask(url, body); }).then(function (data) {
      saving--;
      var o = option(id);
      if (o) {
        o.toggleAttribute("data-filled", filled(data));
        o.textContent = (data.edited ? "✓ " : "") + o.textContent.replace(/^✓ /, "");
      }
      if (id === current) {
        fill(data);  // ล้างช่อง = กลับไปใช้ค่าอัตโนมัติ
        if (filled(data) || mode() === "all" || Object.keys(dirty).length) { draw(); }
        else { var el = block(id, false); if (el) { el.remove(); pages.refresh(); } }
      } else if (o && (filled(data) || mode() === "all")) {  // เปลี่ยนไปเครื่องอื่นระหว่างบันทึก / อัปโหลด → เครื่องเดิมต้องขึ้นครบด้วย
        render(id, Object.assign({ device: data.device }, data.values), data.photos, data.hide);
      } else if (block(id, false)) {  // ล้างข้อความแล้วเปลี่ยนเครื่องทันที → เอาเครื่องเดิมออกจากแผ่น
        block(id, false).remove();
        pages.refresh();
      }
      if (!unsaved()) { status(problem || t("บันทึกแล้ว"), !!problem); problem = ""; }  // มีไฟล์ที่ไม่สำเร็จในคิว → แจ้งตอนจบ
      lock();
    }).catch(function (e) {
      saving--;
      var text = failed();
      text = e.message ? text + " — " + e.message : text;
      status(text, true);
      problem = saving > 0 ? text : "";  // ยังมีคิวต่อ → เก็บข้อความไว้แจ้งตอนจบ
      lock();
    });
  }

  // สลับฝั่งซ้าย: ตั้งค่าเอกสาร ↔ พิมพ์รายละเอียด
  function tab(name) { return document.querySelector('[data-left="' + name + '"]'); }
  document.querySelector("[data-left-tabs]").addEventListener("click", function (e) {
    var btn = e.target.closest("[data-left]");
    if (!btn) { return; }
    var details = btn.getAttribute("data-left") === "details";
    card.hidden = !details;
    document.querySelector(".doc-filter").hidden = details;
    ["form", "details"].forEach(function (n) {
      var on = (n === "details") === details;
      tab(n).classList.toggle("btn-primary", on);
      tab(n).classList.toggle("btn-outline-primary", !on);
      tab(n).setAttribute("aria-pressed", String(on));
    });
    if (details && !current && $("[data-detail-pick]").options.length > 1) {  // เปิดมาพร้อมพิมพ์ที่เครื่องแรกเลย
      $("[data-detail-pick]").selectedIndex = 1;
      pick($("[data-detail-pick]").value);
    }
  });

  card.addEventListener("input", function (e) {
    var key = e.target.getAttribute("data-detail-field");
    if (!key) { return; }
    dirty[key] = true;
    lock();
    if (!paint) { paint = setTimeout(draw, 120); }
  });
  card.addEventListener("focusout", function (e) { if (e.target.hasAttribute("data-detail-field")) { save(e.target); } });
  card.addEventListener("change", function (e) { if (e.target.hasAttribute("data-detail-pick")) { pick(e.target.value); } });
  card.addEventListener("change", function (e) { if (e.target.hasAttribute("data-detail-show")) { showing(e.target); } });
  card.addEventListener("change", function (e) { if (e.target.hasAttribute("data-detail-files")) { upload(e.target); } });
  card.addEventListener("click", function (e) {
    var shot = e.target.closest("[data-shot-id]");
    if (shot) { toggle(shot); return; }
    var step = e.target.closest("[data-detail-step]");
    if (!step) { return; }
    var sel = $("[data-detail-pick]"), i = sel.selectedIndex + Number(step.getAttribute("data-detail-step"));
    if (i < 1 || i >= sel.options.length) { return; }
    sel.selectedIndex = i;
    pick(sel.value);
  });
  window.addEventListener("beforeunload", function (e) { if (unsaved()) { e.preventDefault(); } });

  // ตัวอย่างสดเปลี่ยนแผ่นใหม่ (summary_live.js): รายการเครื่องเปลี่ยน → เปลี่ยนตัวเลือกตาม · ข้อความที่ยังพิมพ์ค้าง → วาดกลับลงแผ่น
  document.addEventListener("doc:replaced", function (e) {
    var next = e.detail.querySelector("[data-details-editor]");
    if (next && next.getAttribute("data-key") !== card.getAttribute("data-key")) {
      var keep = current, values = {};
      fields().forEach(function (f) { values[f.getAttribute("data-detail-field")] = f.value; });
      card.replaceChildren.apply(card, Array.prototype.slice.call(next.childNodes));
      card.setAttribute("data-key", next.getAttribute("data-key"));
      tab("details").disabled = !next.hasAttribute("data-open");
      if (option(keep)) {
        $("[data-detail-pick]").value = keep;
        fields().forEach(function (f) { f.value = values[f.getAttribute("data-detail-field")] || ""; });
        $("[data-detail-device]").textContent = device;
        $("[data-detail-fields]").disabled = false;
        thumbs(); ticks();
      } else { current = ""; dirty = {}; loadSeq++; lock(); }
    }
    if (current && unsaved()) { draw(); }
  });
})();
