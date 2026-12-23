/* จอแคบกว่า A4 (มือถือ): ย่อทั้งแผ่นให้พอดีจอ แทนการตัดขอบ — ตอนพิมพ์กลับเป็นขนาดจริง (CSS) */
(function () {
  "use strict";
  var box = document.querySelector("[data-fit-sheet]");
  var sheet = box && box.querySelector(".doc-sheet");
  if (!sheet) return;
  function fit() {
    sheet.style.zoom = "";
    var natural = sheet.offsetWidth, room = box.clientWidth;
    var scale = natural > room ? room / natural : 1;
    box.classList.toggle("is-scaled", scale < 1);
    if (scale < 1) sheet.style.zoom = String(Math.floor(scale * 1000) / 1000);
  }
  window.addEventListener("resize", fit);
  window.addEventListener("beforeprint", function () { sheet.style.zoom = ""; });
  window.addEventListener("afterprint", fit);
  fit();
})();

/* หน้าดาวน์โหลด PDF (แผ่น A4 เดียวกับตัวอย่าง): เปิดหน้าต่างบันทึกเป็น PDF ให้ทันที */
(function () {
  "use strict";
  var btn = document.querySelector("[data-print-now]");
  if (!btn) return;
  btn.addEventListener("click", function () { window.print(); });
  if (btn.hasAttribute("data-no-auto")) return;  // เอกสารรับ / ส่งเครื่อง: รอแนบรูปก่อน แล้วกดเอง
  window.addEventListener("load", function () { setTimeout(function () { window.print(); }, 300); });
})();

/* เอกสารรับ / ส่งเครื่อง: แนบรูปถ่ายตอนรับ-ส่ง (รถ / คนขับ / กล่อง) จากเครื่อง — แสดงในเอกสารเท่านั้น ไม่อัปโหลดเข้าระบบ */
(function () {
  "use strict";
  var pick = document.querySelector("[data-handover-pick]");
  var box = document.querySelector("[data-handover-shots]");
  var grid = box && box.querySelector("[data-handover-grid]");
  if (!pick || !grid) return;
  pick.addEventListener("change", function () {
    Array.prototype.forEach.call(pick.files || [], function (file) {
      if (!/^image\//.test(file.type)) return;
      var fig = document.createElement("figure");
      var img = document.createElement("img");
      img.src = URL.createObjectURL(file);
      img.alt = file.name;
      var rm = document.createElement("button");
      rm.type = "button";
      rm.className = "btn btn-sm btn-light ho-shot-remove";
      rm.setAttribute("aria-label", "ลบรูป " + file.name);
      rm.innerHTML = '<i class="bi bi-x-lg"></i>';
      rm.addEventListener("click", function () { fig.remove(); box.classList.toggle("has-shots", grid.children.length > 0); });
      fig.appendChild(img);
      fig.appendChild(rm);
      grid.appendChild(fig);
    });
    pick.value = "";
    box.classList.toggle("has-shots", grid.children.length > 0);
  });
})();

/* ดาวน์โหลดเป็นรูป PNG: วาดแผ่นเอกสาร (หน้าตาเดียวกับ PDF) ลงรูปในเบราว์เซอร์ — ไม่ส่งข้อมูลออกนอกเครื่อง
   วิธี: คัดลอกแผ่น + CSS + ฟอนต์ + รูป (แปลงเป็น data URL) ใส่ SVG foreignObject → วาดลง canvas → PNG */
(function () {
  "use strict";
  var btn = document.querySelector("[data-png-now]");
  var sheet = document.querySelector(".doc-sheet");
  var status = document.querySelector("[data-png-status]");
  if (!btn || !sheet) return;
  var t = window.t || function (s) { return s; };

  function toDataUrl(url) {
    return fetch(url, { credentials: "same-origin" }).then(function (r) {
      if (!r.ok) throw new Error(r.status);
      return r.blob();
    }).then(function (blob) {
      return new Promise(function (ok, fail) {
        var fr = new FileReader();
        fr.onload = function () { ok(fr.result); };
        fr.onerror = fail;
        fr.readAsDataURL(blob);
      });
    });
  }
  function cssText() {
    var jobs = [];
    Array.prototype.forEach.call(document.styleSheets, function (ss) {
      var rules;
      try { rules = ss.cssRules; } catch (e) { return; }
      Array.prototype.forEach.call(rules || [], function (rule) {
        if (rule.type === CSSRule.FONT_FACE_RULE) {  // ฟอนต์ต้องฝังในรูป ไม่งั้นตัวหนังสือไทยเพี้ยน
          var text = rule.cssText, base = ss.href || location.href, parts = [];
          text.replace(/url\(["']?([^"')]+)["']?\)/g, function (m, u) { parts.push(u); return m; });
          jobs.push(Promise.all(parts.map(function (u) {
            return toDataUrl(new URL(u, base).href).then(function (d) { return [u, d]; }, function () { return [u, u]; });
          })).then(function (pairs) {
            pairs.forEach(function (p) { text = text.split(p[0]).join(p[1]); });
            return text;
          }));
        } else if (rule.type === CSSRule.MEDIA_RULE && /\bprint\b/.test(rule.media.mediaText)) {
          // รูปต้องเหมือนตอนพิมพ์ PDF: ใช้กฎ @media print ด้วย (เช่น ซ่อนช่องรูปถ่ายที่ยังไม่ได้แนบ)
          jobs.push(Promise.resolve(Array.prototype.map.call(rule.cssRules, function (r) { return r.cssText; }).join("\n")));
        } else {
          jobs.push(Promise.resolve(rule.cssText));
        }
      });
    });
    return Promise.all(jobs).then(function (list) { return list.join("\n"); });
  }
  function render() {
    var zoom = sheet.style.zoom;
    sheet.style.zoom = "";
    var w = sheet.offsetWidth, h = sheet.offsetHeight;
    var clone = sheet.cloneNode(true);
    sheet.style.zoom = zoom;
    Array.prototype.forEach.call(clone.querySelectorAll("button, input"), function (el) { el.remove(); });
    var imgs = Array.prototype.slice.call(clone.querySelectorAll("img"));
    return Promise.all([cssText(), (document.fonts ? document.fonts.ready : Promise.resolve())].concat(imgs.map(function (img) {
      var src = img.currentSrc || img.src;
      if (!src || src.indexOf("data:") === 0) return null;
      return toDataUrl(src).then(function (d) { img.src = d; img.removeAttribute("srcset"); }, function () { img.remove(); });
    }))).then(function (res) {
      var css = res[0].replace(/&/g, "&amp;").replace(/</g, "&lt;");
      var html = new XMLSerializer().serializeToString(clone);
      var svg = '<svg xmlns="http://www.w3.org/2000/svg" width="' + w + '" height="' + h + '">' +
        '<foreignObject x="0" y="0" width="100%" height="100%">' +
        '<div xmlns="http://www.w3.org/1999/xhtml" class="doc-png"><style>' + css + "</style>" + html + "</div>" +
        "</foreignObject></svg>";
      return new Promise(function (ok, fail) {
        var img = new Image();
        img.onload = function () { ok(img); };
        img.onerror = function () { fail(new Error("svg")); };
        img.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg);
      });
    }).then(function (img) {
      var scale = Math.min(2, 16000 / h);  // คมชัด 2 เท่า (ไม่เกินขนาดที่เบราว์เซอร์วาดได้)
      var canvas = document.createElement("canvas");
      canvas.width = Math.round(w * scale);
      canvas.height = Math.round(h * scale);
      var ctx = canvas.getContext("2d");
      ctx.fillStyle = "#fff";
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.scale(scale, scale);
      ctx.drawImage(img, 0, 0, w, h);
      return new Promise(function (ok, fail) {
        canvas.toBlob(function (b) { if (b) { ok(b); } else { fail(new Error("blob")); } }, "image/png");
      });
    });
  }
  function run() {
    btn.disabled = true;
    if (status) status.textContent = t("กำลังสร้างรูป PNG…");
    render().then(function (blob) {
      var a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = (btn.getAttribute("data-png-name") || "document").trim().replace(/[\\/:*?"<>|]+/g, "-") + ".png";
      document.body.appendChild(a);
      a.click();
      setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 5000);
      if (status) status.textContent = t("ดาวน์โหลด PNG แล้ว");
    }).catch(function () {
      if (status) status.textContent = t("สร้างรูป PNG ไม่สำเร็จ — ลองใช้ PDF แทน");
    }).then(function () { btn.disabled = false; });
  }
  btn.addEventListener("click", run);
  if (btn.hasAttribute("data-auto")) window.addEventListener("load", function () { setTimeout(run, 300); });
})();
