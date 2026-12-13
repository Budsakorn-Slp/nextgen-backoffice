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

  // ---------- ราคาในชิป + รวมราคา
  function refreshPrices() {
    var map = prices[model.value] || {};
    var total = 0;
    document.querySelectorAll(".chip-price").forEach(function (el) {
      var p = map[el.getAttribute("data-fault")];
      el.textContent = p ? fmt.format(Number(p)) : "";
      var box = document.getElementById("fault-" + el.getAttribute("data-fault"));
      if (box.checked && p) total += Number(p);
    });
    if (!estTouched) est.value = total ? String(total) : "";
    est.placeholder = total ? fmt.format(total) : "0";
  }
  model.addEventListener("change", refreshPrices);
  $("fault-chips").addEventListener("change", refreshPrices);
  est.addEventListener("input", function () { estTouched = est.value !== ""; });
  refreshPrices();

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
    var b = text("button", "btn btn-link btn-sm p-0 ms-2", "ไม่ใช่เครื่องนี้");
    b.type = "button";
    b.setAttribute("data-clear-device", "");
    return b;
  }
  function fill(d) {
    deviceId.value = d.id;
    FIELDS.forEach(function (k) { var el = form.elements[k]; if (el) el.value = d[k] || ""; });
    if (form.elements.brand_id && d.brand_id) form.elements.brand_id.value = d.brand_id;
    var company = $("customer_id");
    result.replaceChildren();
    var box = text("div", "alert alert-success py-2 mb-0");
    box.append(text("i", "bi bi-check-circle"), " เครื่องเดิม: ", text("b", "", d.title), " · " + d.customer, clearButton());
    result.append(box);
    if (company.value && String(d.customer_id) !== company.value) {
      result.append(text("div", "alert alert-warning py-2 mt-2 mb-0",
        "เครื่องนี้บันทึกไว้เป็นของ " + d.customer + " — ถ้าบันทึก ระบบจะให้ยืนยันการย้ายมาบริษัทที่เลือก"));
    } else if (!company.value) {
      company.value = String(d.customer_id);
    }
    d.open.forEach(function (o) {
      var w = text("div", "alert alert-warning py-2 mt-2 mb-0", "มีงานที่ยังไม่ปิด " + o.code + " (" + o.status + ") ");
      var a = text("a", "", "เปิดดู"); a.href = o.url; a.target = "_blank"; a.rel = "noopener";
      w.append(a); result.append(w);
    });
    refreshPrices();
  }
  function notFound(q) {
    deviceId.value = "";
    var digits = q.replace(/[\s-]/g, "");
    if (/^\d{14,17}$/.test(digits)) { if (!form.elements.imei1.value) form.elements.imei1.value = digits; }
    else if (!form.elements.serial_number.value) { form.elements.serial_number.value = q.toUpperCase(); }
    result.replaceChildren(text("div", "alert alert-secondary py-2 mb-0", "ไม่พบเครื่องเดิม — เครื่องใหม่ กรอกรุ่นและรายละเอียดด้านล่าง"));
    model.focus();
  }
  function search() {
    var q = lookup.value.trim();
    if (q.length < 4) return;
    result.replaceChildren(text("span", "text-secondary", "กำลังค้นหา…"));
    fetch("/repairs/api/lookup?q=" + encodeURIComponent(q), { headers: { Accept: "application/json" } })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (data) {
        if (data.items.length === 1) return fill(data.items[0]);
        if (!data.items.length) return notFound(q);
        result.replaceChildren(text("div", "small mb-1", "พบหลายเครื่อง เลือกเครื่องที่ถูกต้อง:"));
        data.items.forEach(function (d) {
          var b = text("button", "btn btn-sm btn-outline-primary me-1 mb-1", d.title + " · " + d.customer);
          b.type = "button";
          b.addEventListener("click", function () { fill(d); });
          result.append(b);
        });
      })
      .catch(function () { result.replaceChildren(text("span", "text-danger", "ค้นหาไม่สำเร็จ ลองใหม่อีกครั้ง")); });
  }
  lookup.addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); search(); } });
  $("lookup-btn").addEventListener("click", search);
  result.addEventListener("click", function (e) {
    if (!e.target.hasAttribute("data-clear-device")) return;
    deviceId.value = "";
    FIELDS.forEach(function (k) { var el = form.elements[k]; if (el) el.value = ""; });
    result.replaceChildren(text("span", "text-secondary", "เครื่องใหม่ — กรอกรายละเอียดด้านล่าง"));
    refreshPrices();
  });
  // ห้าม Enter ในช่องอื่นส่งฟอร์มโดยไม่ตั้งใจ (เครื่องสแกนบาร์โค้ดส่ง Enter ต่อท้าย)
  form.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && e.target.tagName === "INPUT" && e.target.type !== "submit") e.preventDefault();
  });

  // ---------- สแกนด้วยกล้อง (เบราว์เซอร์ที่รองรับ BarcodeDetector เช่น Chrome บน Android)
  if ("BarcodeDetector" in window && navigator.mediaDevices) {
    var scanBtn = $("scan-btn"), wrap = $("scan-wrap"), video = $("scan-video"), stream = null;
    scanBtn.classList.remove("d-none");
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
      }).catch(function () { result.replaceChildren(text("span", "text-danger", "เปิดกล้องไม่ได้ — ใช้เครื่องสแกนหรือพิมพ์แทน")); });
    });
    $("scan-stop").addEventListener("click", stop);
  }

  // ---------- พรีวิวรูป
  document.querySelectorAll("input[type=file][data-preview]").forEach(function (input) {
    input.addEventListener("change", function () {
      var box = $(input.getAttribute("data-preview"));
      box.querySelectorAll("[data-from='" + input.id + "']").forEach(function (n) { n.remove(); });
      if (!input.id) input.id = "f" + Math.random().toString(36).slice(2);
      Array.prototype.forEach.call(input.files, function (f) {
        var img = document.createElement("img");
        img.src = URL.createObjectURL(f); img.alt = f.name; img.className = "thumb";
        img.setAttribute("data-from", input.id);
        box.append(img);
      });
    });
  });
})();
