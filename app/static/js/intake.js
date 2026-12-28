/* หน้ารับเครื่อง: ราคาตามรุ่น, รวมราคา, ค้นหา/สแกน SN-IMEI, พรีวิวรูป */
(function () {
  "use strict";
  var form = document.getElementById("intake-form");
  if (!form) return;
  var prices = JSON.parse(document.getElementById("price-data").textContent || "{}");
  var model = document.getElementById("model_id");
  var est = document.getElementById("estimated_price");
  var estTouched = est.value !== "";
  var fmt = new Intl.NumberFormat("th-TH");
  var $ = function (id) { return document.getElementById(id); };

  // ---------- รายการซ่อมที่ติ๊ก → ราคาตามรุ่น ในใบราคาของบริษัทที่เลือก {บริษัท: {รุ่น: {อาการ: ราคา}}}
  var hint = $("price-hint");
  function picked() { return form.querySelectorAll("input[name=fault_ids]:checked"); }
  function priceMap() {
    var company = $("customer_id");
    return (prices[company ? company.value : ""] || {})[model.value] || {};
  }
  function refreshPrices() {
    var map = priceMap(), total = 0;
    document.querySelectorAll(".tile-price").forEach(function (el) {
      var p = map[el.getAttribute("data-fault")];
      el.textContent = p ? fmt.format(Number(p)) + " ฿" : (model.value ? "–" : "");
    });
    picked().forEach(function (box) { var p = map[box.value]; if (p) total += Number(p); });
    renderPriceRows(map, total);
    if (!estTouched) est.value = total ? String(total) : "";
    est.placeholder = total ? fmt.format(total) : "0";
    if (hint) hint.textContent = !model.value ? t("รุ่นนี้ไม่อยู่ในใบราคา — ใส่ราคาประเมินเองที่แถบด้านล่าง")
      : total ? t("ติ๊ก {n} รายการ · รวม {total} บาท", { n: picked().length, total: fmt.format(total) }) : "";
    gate();
  }
  // ตารางสรุปราคา: รหัส → รายการซ่อม → ราคา
  function renderPriceRows(map, total) {
    var body = $("price-rows");
    if (!body) return;
    var rows = [];
    picked().forEach(function (box) {
      var p = map[box.value], tr = document.createElement("tr");
      tr.append(text("td", "", box.getAttribute("data-fault-name")),
                text("td", "text-end" + (p ? "" : " text-secondary small"),
                     p ? fmt.format(Number(p)) : (model.value ? t("ไม่มีราคาสำหรับรุ่นนี้") : t("ไม่มีราคา"))));
      rows.push(tr);
    });
    if (!rows.length) {
      var empty = document.createElement("tr"), td = text("td", "text-secondary", t("ยังไม่ได้ติ๊กอาการ"));
      td.colSpan = 2; empty.append(td); rows.push(empty);
    }
    body.replaceChildren.apply(body, rows);
    if ($("price-total")) $("price-total").textContent = fmt.format(total);
  }
  // ---------- แสดงช่องติ๊กอาการเมื่อข้อมูลเครื่องครบ (รุ่น + SN หรือ IMEI)
  function val(name) { var el = form.elements[name]; return el ? String(el.value || "").trim() : ""; }
  function gate() {
    var missing = [];
    if (!model.value && !val("model_text")) missing.push(t("รุ่น"));
    if (!val("serial_number") && !val("imei1")) missing.push(t("SN หรือ IMEI"));
    var ready = !missing.length;
    $("fault-area").hidden = !ready;
    if ($("price-summary-card")) $("price-summary-card").hidden = !ready;
    $("fault-locked").hidden = ready;
    $("fault-missing").textContent = ready ? "" : t("ยังขาด:") + " " + missing.join(", ");
  }
  model.addEventListener("change", refreshPrices);
  if ($("customer_id")) $("customer_id").addEventListener("change", refreshPrices);
  $("condition-grid").addEventListener("change", refreshPrices);
  form.addEventListener("input", function (e) {
    if (["serial_number", "imei1", "model_text"].indexOf(e.target.name) >= 0) gate();
  });
  est.addEventListener("input", function () { estTouched = est.value !== ""; });

  // ---------- ล็อต: แสดงเฉพาะของบริษัทที่เลือก · เลือกล็อตก่อน = เติมบริษัทให้
  var lot = $("join_batch");
  function refreshLots() {
    if (!lot) return;
    var company = $("customer_id").value;
    Array.prototype.forEach.call(lot.options, function (o) {
      var other = Boolean(company && o.value && o.getAttribute("data-customer") !== company);
      o.hidden = o.disabled = other;
      if (other && o.selected) lot.value = "";
    });
  }
  if (lot) {
    $("customer_id").addEventListener("change", refreshLots);
    lot.addEventListener("change", function () {
      var owner = lot.value && lot.options[lot.selectedIndex].getAttribute("data-customer");
      if (!owner || $("customer_id").value) return;
      $("customer_id").value = owner;
      $("customer_id").dispatchEvent(new Event("change", { bubbles: true }));
    });
    refreshLots();
  }

  // ---------- ค้นหาเครื่องจาก SN / IMEI
  var lookup = $("lookup"), result = $("lookup-result"), deviceId = $("device_id");
  var FIELDS = ["model_id", "model_text", "capacity", "model_number", "color", "imei1", "imei2", "serial_number", "tag_code"];

  function text(tag, cls, content) {
    var el = document.createElement(tag);
    if (cls) el.className = cls;
    if (content) el.textContent = content;
    return el;
  }
  function clearButton() {
    var b = text("button", "btn btn-link btn-sm p-0 ms-2", t("ไม่ใช่เครื่องนี้"));
    b.type = "button";
    b.setAttribute("data-clear-device", "");
    return b;
  }
  function oldData(on) {  // บล็อกสีฟ้า = ข้อมูลเครื่องที่อ้างอิงจากของเดิมในระบบ
    $("device-block").classList.toggle("blue-block", on);
    $("device-src").hidden = !on;
    if (on) $("device-src").querySelector("span").textContent = t("ข้อมูลเดิมในระบบ");
  }
  function fill(d) {
    deviceId.value = d.id;
    FIELDS.forEach(function (k) { var el = form.elements[k]; if (el) el.value = d[k] || ""; });
    if (form.elements.brand_id && d.brand_id) form.elements.brand_id.value = d.brand_id;
    var company = $("customer_id");
    result.replaceChildren();
    oldData(true);
    var box = text("div", "alert blue-block py-2 mb-0");
    box.append(text("i", "bi bi-clock-history"), " " + t("เครื่องเดิม:") + " ", text("b", "", d.title), " · " + d.customer, clearButton());
    result.append(box);
    if (company.value && String(d.customer_id) !== company.value) {
      result.append(text("div", "alert alert-warning py-2 mt-2 mb-0",
        t("เครื่องนี้บันทึกไว้เป็นของ {customer} — ถ้าบันทึก ระบบจะให้ยืนยันการย้ายมาบริษัทที่เลือก", { customer: d.customer })));
    } else if (!company.value) {
      company.value = String(d.customer_id);
      refreshLots();
    }
    d.open.forEach(function (o) {
      var w = text("div", "alert alert-warning py-2 mt-2 mb-0", t("มีงานที่ยังไม่ปิด {code} ({status})", { code: o.code, status: t(o.status) }) + " ");
      var a = text("a", "", t("เปิดดู")); a.href = o.url; a.target = "_blank"; a.rel = "noopener";
      w.append(a); result.append(w);
    });
    refreshPrices();
  }
  function notFound(q) {
    deviceId.value = "";
    oldData(false);
    var digits = q.replace(/[\s-]/g, "");
    if (/^\d{14,17}$/.test(digits)) { if (!form.elements.imei1.value) form.elements.imei1.value = digits; }
    else if (!form.elements.serial_number.value) { form.elements.serial_number.value = q.toUpperCase(); }
    result.replaceChildren(text("div", "alert alert-secondary py-2 mb-0", t("ไม่พบเครื่องเดิม — เครื่องใหม่ กรอกรุ่นและรายละเอียดด้านล่าง")));
    model.focus();
  }
  function search() {
    var q = lookup.value.trim();
    if (q.length < 4) return;
    result.replaceChildren(text("span", "text-secondary", t("กำลังค้นหา…")));
    fetch("/repairs/api/lookup?q=" + encodeURIComponent(q), { headers: { Accept: "application/json" } })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (data) {
        if (data.items.length === 1) return fill(data.items[0]);
        if (!data.items.length) return notFound(q);
        result.replaceChildren(text("div", "small mb-1", t("พบหลายเครื่อง เลือกเครื่องที่ถูกต้อง:")));
        data.items.forEach(function (d) {
          var b = text("button", "btn btn-sm btn-outline-primary me-1 mb-1", d.title + " · " + d.customer);
          b.type = "button";
          b.addEventListener("click", function () { fill(d); });
          result.append(b);
        });
      })
      .catch(function () { result.replaceChildren(text("span", "text-danger", t("ค้นหาไม่สำเร็จ ลองใหม่อีกครั้ง"))); });
  }
  lookup.addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); search(); } });
  $("lookup-btn").addEventListener("click", search);
  // ล้างข้อมูลเครื่องทั้งหมด (เครื่องเดิมที่ค้นเจอ / ค่าที่ OCR เคยเติม) — ใช้ตอน "ไม่ใช่เครื่องนี้" และตอนอ่านสติ๊กเกอร์ใหม่
  var DEVICE_EXTRA = ["battery_health", "parts_origin"];
  function resetDevice(message) {
    deviceId.value = "";
    lookup.value = "";
    oldData(false);
    FIELDS.concat(DEVICE_EXTRA).forEach(function (k) {
      var el = form.elements[k];
      if (el) { el.value = ""; el.classList.remove("ocr-filled", "is-invalid"); }
    });
    result.replaceChildren(text("span", "text-secondary", message));
    refreshPrices();
  }
  result.addEventListener("click", function (e) {
    if (!e.target.hasAttribute("data-clear-device")) return;
    resetDevice(t("เครื่องใหม่ — กรอกรายละเอียดด้านล่าง"));
  });
  // ห้าม Enter ในช่องอื่นส่งฟอร์มโดยไม่ตั้งใจ (เครื่องสแกนบาร์โค้ดส่ง Enter ต่อท้าย)
  form.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && e.target.tagName === "INPUT" && e.target.type !== "submit") e.preventDefault();
  });

  // ---------- สแกนด้วยกล้อง (เบราว์เซอร์ที่รองรับ BarcodeDetector เช่น Chrome บน Android)
  var scanBtn = $("scan-btn");
  if (!("BarcodeDetector" in window && navigator.mediaDevices)) {
    // คอมพิวเตอร์ส่วนใหญ่สแกนด้วยกล้องไม่ได้ → ใช้เครื่องยิงบาร์โค้ดที่ช่องค้นหาแทน
    scanBtn.addEventListener("click", function () {
      lookup.focus();
      result.replaceChildren(text("span", "text-secondary",
        t("อุปกรณ์นี้สแกนด้วยกล้องไม่ได้ — ยิงเครื่องสแกนบาร์โค้ดที่ช่องค้นหา หรือพิมพ์ SN / IMEI แล้วกด Enter")));
    });
  } else {
    var wrap = $("scan-wrap"), video = $("scan-video"), stream = null;
    var stop = function () {
      if (stream) stream.getTracks().forEach(function (t) { t.stop(); });
      stream = null; wrap.classList.add("d-none");
    };
    scanBtn.addEventListener("click", function () {
      var detector = new window.BarcodeDetector();
      navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } }).then(function (s) {
        stream = s; video.srcObject = s; wrap.classList.remove("d-none"); video.play();
        var tick = function () {
          if (!stream) return;
          detector.detect(video).then(function (codes) {
            if (codes.length) { lookup.value = codes[0].rawValue; stop(); search(); }
            else requestAnimationFrame(tick);
          }).catch(function () { requestAnimationFrame(tick); });
        };
        tick();
      }).catch(function () { result.replaceChildren(text("span", "text-danger", t("เปิดกล้องไม่ได้ — ใช้เครื่องสแกนหรือพิมพ์แทน"))); });
    });
    $("scan-stop").addEventListener("click", stop);
  }

  // พรีวิวรูป / วิดีโอ + ปุ่มลบ: app.js (input[data-media][data-preview])

  // ---------- แถบสรุปล่างจอ: บริษัท · เครื่อง · จำนวนอาการ
  function selectedText(sel) { return sel.value ? sel.options[sel.selectedIndex].text : ""; }
  function summary() {
    var line = $("sum-line");
    if (!line) return;
    var company = selectedText($("customer_id"));
    var dev = [selectedText(model) || ($("model_text") || {}).value, $("capacity").value, $("color").value]
      .filter(Boolean).join(" ");
    var n = form.querySelectorAll("input[name=fault_ids]:checked").length;
    line.replaceChildren();
    if (!company) { line.textContent = t("ยังไม่ได้เลือกบริษัท"); return; }
    line.append(text("b", "", company), " · " + (dev || t("ยังไม่ได้เลือกรุ่น")) + " · " + t("ซ่อม {n} รายการ", { n: n }));
  }
  form.addEventListener("change", summary);
  form.addEventListener("input", summary);
  summary();

  // ---------- OCR: อ่านรูปสติ๊กเกอร์ → เติมช่องข้อมูลเครื่อง (ไม่ทับช่องที่กรอกไว้แล้ว)
  var ocrStatus = $("ocr-status");
  var csrf = form.elements.csrf_token.value;
  function setField(name, value) {
    var el = form.elements[name];
    if (!el || !value || el.value) return false;
    if (el.tagName === "SELECT") {
      var ok = Array.prototype.some.call(el.options, function (o) { return o.value === String(value) || o.text === value; });
      if (!ok) return false;
      Array.prototype.forEach.call(el.options, function (o) { if (o.value === String(value) || o.text === value) el.value = o.value; });
    } else {
      el.value = value;
    }
    el.classList.add("ocr-filled");
    el.addEventListener("input", function () { el.classList.remove("ocr-filled"); }, { once: true });
    return true;
  }
  function runOcr(file) {
    ocrStatus.className = "ocr-status small mt-2 text-secondary";
    ocrStatus.textContent = t("กำลังอ่านรูป…");
    var body = new FormData();
    body.append("file", file);
    fetch("/repairs/api/ocr", { method: "POST", body: body, headers: { "X-CSRFToken": csrf, Accept: "application/json" } })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
      .then(function (res) {
        if (!res.ok) throw new Error((res.j.error && t(res.j.error)) || t("อ่านรูปไม่สำเร็จ"));
        var f = res.j.fields, filled = [];
        if (res.j.found) resetDevice(t("กำลังค้นหาเครื่องจากสติ๊กเกอร์ใหม่…"));  // สติ๊กเกอร์ใหม่ = เครื่องใหม่ ไม่ใช้ค่าเก่า
        [["model_id", t("รุ่น")], ["capacity", t("ความจุ")], ["color", t("สี")], ["battery_health", "SOH"],
         ["model_number", "Model Number"], ["serial_number", "SN"], ["imei1", "IMEI"], ["imei2", null]]
          .forEach(function (p) { if (setField(p[0], f[p[0]]) && p[1]) filled.push(p[1]); });
        if (filled.length) {
          ocrStatus.className = "ocr-status small mt-2 text-success";
          ocrStatus.textContent = t("อ่านได้: {fields} — ตรวจทานช่องสีฟ้าด้านขวาก่อนบันทึก", { fields: filled.join(", ") });
        } else {
          ocrStatus.className = "ocr-status small mt-2 text-warning-emphasis";
          ocrStatus.textContent = res.j.found ? t("อ่านได้แต่ช่องถูกกรอกไว้แล้ว — ไม่ได้เปลี่ยนค่าเดิม")
                                              : t("อ่านข้อมูลจากรูปไม่ได้ — ลองถ่ายใหม่ให้ชัดขึ้น หรือกรอกเอง");
        }
        if (f.imei_unsure && form.elements.imei1.classList.contains("ocr-filled")) {
          form.elements.imei1.classList.add("is-invalid");
          form.elements.imei1.addEventListener("input", function () { form.elements.imei1.classList.remove("is-invalid"); }, { once: true });
          ocrStatus.className = "ocr-status small mt-2 text-warning-emphasis";
          ocrStatus.textContent += " · " + t("IMEI ที่อ่านได้ไม่ผ่านการตรวจเลขท้าย อาจมีตัวเลขอ่านผิด 1 ตัว — เทียบกับสติ๊กเกอร์แล้วแก้ก่อนบันทึก");
        }
        refreshPrices(); summary();
        var key = f.serial_number || f.imei1;
        if (key && !deviceId.value) { lookup.value = key; search(); }
      })
      .catch(function (e) {
        ocrStatus.className = "ocr-status small mt-2 text-danger";
        ocrStatus.textContent = e.message || t("อ่านรูปไม่สำเร็จ — กรอกเองได้");
      });
  }
  var ocrInputs = form.querySelectorAll("input[type=file][data-ocr]");
  ocrInputs.forEach(function (input) {
    input.addEventListener("change", function () {
      if (!input.files.length) return;
      var file = input.files[input.files.length - 1];
      // เก็บเฉพาะรูปสติ๊กเกอร์ล่าสุด: ล้างรูปเก่าทั้งในช่องนี้และอีกช่อง
      ocrInputs.forEach(function (other) {
        if (other === input) return;
        other._kept = [];
        other.value = "";
        document.querySelectorAll("#sticker-prev [data-from='" + other.id + "']").forEach(function (n) { n.remove(); });
      });
      runOcr(file);
    });
  });
  // ---------- ตรวจช่องที่ต้องกรอกก่อนส่ง: ขาด → เลื่อนไปช่องนั้น ไม่ส่งฟอร์ม (รูป / ข้อมูลที่อ่านไว้จึงไม่หาย)
  function markInvalid(el, message) {
    el.classList.add("is-invalid");
    var box = el.closest("[class*='col-']") || el.parentNode, fb = box.querySelector(".invalid-feedback[data-js]");
    if (!fb) {
      fb = text("div", "invalid-feedback d-block", "");
      fb.setAttribute("data-js", "");
      el.insertAdjacentElement("afterend", fb);
    }
    fb.textContent = message;
  }
  function clearInvalid(el) {
    el.classList.remove("is-invalid");
    var box = el.closest("[class*='col-']") || el.parentNode, fb = box.querySelector(".invalid-feedback[data-js]");
    if (fb) fb.remove();
  }
  function problems() {
    var out = [], soh = val("battery_health").replace(/%/g, "").trim(), imei = val("imei1"), digits = imei.replace(/\D/g, "");
    if (!val("customer_id")) out.push([form.elements.customer_id, t("กรุณาเลือกบริษัทที่ส่งมาซ่อม")]);
    if (!model.value && !val("model_text")) out.push([model, t("กรุณาเลือกรุ่น หรือพิมพ์ชื่อรุ่น")]);
    if (soh && !(/^\d+$/.test(soh) && Number(soh) <= 100)) {
      out.push([form.elements.battery_health, t("SOH ต้องเป็นตัวเลข 0–100")]);
    }
    if (imei && (!digits || digits.length > 20)) out.push([form.elements.imei1, t("IMEI ต้องเป็นตัวเลข")]);
    return out;
  }
  var WATCH = ["customer_id", "model_id", "model_text", "battery_health", "imei1"];
  function recheck() {  // แก้ช่องแล้ว → เอากรอบแดงออกทันที
    var bad = problems().map(function (p) { return p[0]; });
    WATCH.forEach(function (name) {
      var el = form.elements[name];
      if (el && el.classList.contains("is-invalid") && bad.indexOf(el) < 0) clearInvalid(el);
    });
  }
  form.addEventListener("input", recheck);
  form.addEventListener("change", recheck);
  form.addEventListener("submit", function (e) {
    var list = problems();
    form.querySelectorAll(".is-invalid").forEach(clearInvalid);
    if (!list.length) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    list.forEach(function (p) { markInvalid(p[0], p[1]); });
    var first = list[0][0];
    first.scrollIntoView({ behavior: "smooth", block: "center" });
    first.focus({ preventScroll: true });
  });
  // ข้อผิดพลาดจากเซิร์ฟเวอร์ที่ระบุช่อง → ทำเครื่องหมายและเลื่อนไปช่องนั้น
  var errField = form.getAttribute("data-error-field"), errEl = errField && form.elements[errField];
  if (errEl && errEl.classList && errEl.type !== "hidden") {
    markInvalid(errEl, form.getAttribute("data-error-message") || "");
    errEl.scrollIntoView({ block: "center" });
  }
  refreshPrices();
})();
