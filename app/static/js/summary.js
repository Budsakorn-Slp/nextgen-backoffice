/* แบ่งหน้า A4: เนื้อหาเกินหนึ่งแผ่น → ต่อแผ่นใหม่ (ตารางตัดทีละแถว หัวตารางซ้ำทุกหน้า · บล็อกอื่นย้ายทั้งก้อน)
   ต้นฉบับเก็บซ่อนไว้ (.doc-sheet-src) แล้วสร้างหน้าจากสำเนาทุกครั้งที่เนื้อหาเปลี่ยน (เช่น แนบรูปถ่าย)
   ตัวอย่างบนจอ = PDF = PNG (หน้าละไฟล์) · จอแคบกว่า A4 (มือถือ): ย่อทุกแผ่นให้พอดีจอ ตอนพิมพ์กลับเป็นขนาดจริง */
(function () {
  "use strict";
  var box = document.querySelector("[data-fit-sheet]");
  var src = box && box.querySelector(".doc-sheet");
  if (!src) return;
  var t = window.t || function (s, v) { var r = s; for (var k in (v || {})) { r = r.split("{" + k + "}").join(v[k]); } return r; };

  function a4px() {
    var probe = document.createElement("div");
    probe.className = "doc-a4-probe";
    document.body.appendChild(probe);
    var h = probe.offsetHeight;
    probe.remove();
    return h;
  }
  function used(page) {
    var last = page.lastElementChild;
    if (!last) return 0;
    var cs = getComputedStyle(page);
    return last.offsetTop + last.offsetHeight + parseFloat(getComputedStyle(last).marginBottom || 0) - parseFloat(cs.paddingTop);
  }
  function rowsOf(el) {
    if (el.tagName === "TABLE" && el.tBodies.length) return { body: el.tBodies[0], items: Array.prototype.slice.call(el.tBodies[0].rows) };
    if (el.classList.contains("case-block")) {  // รายละเอียดเครื่องเดียวยาวเกินหน้า → ตัดทีละหัวข้อ (ชื่อเครื่องซ้ำหน้าถัดไป)
      var tb = el.querySelector("tbody");
      return tb && tb.rows.length > 1 ? { body: tb, items: Array.prototype.slice.call(tb.rows) } : null;
    }
    if (el.classList.contains("doc-photos")) {
      var items = Array.prototype.filter.call(el.children, function (c) { return c.classList.contains("doc-photo-set"); });
      return items.length ? { body: el, items: items } : null;
    }
    return null;
  }
  function shell(el) {
    var copy = el.cloneNode(true);
    var p = rowsOf(copy);
    p.items.forEach(function (n) { n.remove(); });
    return { el: copy, body: p.body };
  }
  function build(reserve) {  // reserve: มีหลายหน้า → ใส่แถว "หน้า" ในกล่องเลขที่ก่อนวัด (ไม่งั้นหน้าแรกล้น)
    reserve = reserve === true;
    Array.prototype.forEach.call(box.querySelectorAll(".doc-sheet-page"), function (n) { n.remove(); });
    src.classList.remove("doc-sheet-src");
    var limit = a4px() - parseFloat(getComputedStyle(src).paddingTop) - parseFloat(getComputedStyle(src).paddingBottom) - 4;
    src.classList.add("doc-sheet-src");
    var title = (src.querySelector(".doc-title") || {}).textContent || "";
    var no = (src.querySelector(".doc-meta td") || {}).textContent || "";
    var first = src.cloneNode(false);
    first.classList.remove("doc-sheet-src");
    first.classList.add("doc-sheet-page");
    box.appendChild(first);
    var pages = [first], page = first;
    function next() {
      var p = src.cloneNode(false);
      p.classList.remove("doc-sheet-src");
      p.classList.add("doc-sheet-page", "doc-sheet-cont");
      p.removeAttribute("id");
      var head = document.createElement("div");
      head.className = "doc-cont-head";
      var left = document.createElement("span");
      left.textContent = title.trim() + (no.trim() ? " · " + t("เลขที่") + " " + no.trim() : "");
      var right = document.createElement("span");
      right.className = "doc-page-no";
      head.appendChild(left); head.appendChild(right);
      p.appendChild(head);
      box.appendChild(p);
      pages.push(p);
      page = p;
      return p;
    }
    Array.prototype.forEach.call(src.children, function (kid) {
      if (kid.hidden) return;
      var el = kid.cloneNode(true);
      var meta = reserve && page === first && el.querySelector(".doc-meta");
      if (meta) {
        var mr = meta.insertRow(-1), mh = document.createElement("th"), md = document.createElement("td");
        mh.textContent = t("หน้า"); md.className = "doc-page-no"; md.textContent = "1/1";
        mr.appendChild(mh); mr.appendChild(md);
      }
      page.appendChild(el);
      if (used(page) <= limit) return;
      if (el.classList.contains("case-block") && page.children.length > (page === first ? 1 : 2)) {  // หนึ่งเครื่องอยู่หน้าเดียวกันก่อน
        el.remove();
        next().appendChild(el);
        if (used(page) <= limit) return;
      }
      var parts = rowsOf(el);
      if (parts) {  // ตาราง / ชุดรูป: ตัดทีละแถว
        el.remove();
        var cur = shell(el);
        page.appendChild(cur.el);
        parts.items.forEach(function (row) {
          cur.body.appendChild(row);
          if (used(page) <= limit) return;
          row.remove();
          if (!cur.body.querySelector(row.tagName === "TR" ? "tr" : ".doc-photo-set")) cur.el.remove();
          next();
          cur = shell(el);
          page.appendChild(cur.el);
          cur.body.appendChild(row);
        });
        return;
      }
      if (page.children.length > (page === first ? 1 : 2)) {  // ย้ายทั้งก้อนไปหน้าใหม่ (ก้อนเดียวยาวเกินหน้า = ล้นในหน้านั้น)
        el.remove();
        next().appendChild(el);
      }
    });
    if (pages.length > 1 && !reserve) { build(true); return; }
    if (pages.length === 1 && reserve) { build(false); return; }
    pages.forEach(function (p, i) {
      var slot = p.querySelector(".doc-page-no");
      if (!slot) return;
      slot.textContent = slot.tagName === "TD" ? (i + 1) + "/" + pages.length : t("หน้า {n}/{m}", { n: i + 1, m: pages.length });
    });
    fit();
  }
  function fit() {
    var sheets = box.querySelectorAll(".doc-sheet-page");
    Array.prototype.forEach.call(sheets, function (sh) { sh.style.zoom = ""; });
    var natural = sheets.length ? sheets[0].offsetWidth : 0, room = box.clientWidth;
    var scale = natural > room ? room / natural : 1;
    box.classList.toggle("is-scaled", scale < 1);
    if (scale < 1) Array.prototype.forEach.call(sheets, function (sh) { sh.style.zoom = String(Math.floor(scale * 1000) / 1000); });
  }
  var timer;
  window.addEventListener("resize", function () { clearTimeout(timer); timer = setTimeout(fit, 100); });
  window.addEventListener("beforeprint", function () {
    Array.prototype.forEach.call(box.querySelectorAll(".doc-sheet-page"), function (sh) { sh.style.zoom = ""; });
  });
  window.addEventListener("afterprint", fit);
  function replace(sheet) {  // ตัวอย่างสด (summary_live.js): เปลี่ยนต้นฉบับแล้วแบ่งหน้าใหม่ โดยหน้าจอไม่กระโดด
    var wait = sheet.querySelectorAll("img");
    box.style.minHeight = box.offsetHeight + "px";
    src.replaceWith(sheet);
    src = window.docPages.source = sheet;
    build();
    box.style.minHeight = "";
    Array.prototype.forEach.call(wait, function (img) {  // รูปที่มาช้ากว่าที่รอ → ความสูงเปลี่ยน วัดใหม่
      if (!img.complete) { img.addEventListener("load", function () { if (src === sheet) { build(); } }); }
    });
  }
  window.docPages = { refresh: build, replace: replace, source: src };
  build();
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(build);  // ฟอนต์มาช้า → ความสูงเปลี่ยน วัดใหม่
  window.addEventListener("load", build);  // รูป / โลโก้โหลดเสร็จ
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

/* เอกสารรับ / ส่งเครื่อง: แนบรูปถ่ายตอนรับ-ส่ง (รถ / คนขับ / กล่อง) จากเครื่อง — แสดงในเอกสารเท่านั้น ไม่อัปโหลดเข้าระบบ
   ใส่ในต้นฉบับ แล้วแบ่งหน้าใหม่ · ปุ่มลบอยู่ในหน้าที่แบ่งแล้ว → อ้างอิงรูปด้วย data-shot */
(function () {
  "use strict";
  var pick = document.querySelector("[data-handover-pick]");
  var pages = window.docPages;
  var box = pages && pages.source.querySelector("[data-handover-shots]");
  var grid = box && box.querySelector("[data-handover-grid]");
  if (!pick || !grid) return;
  var seq = 0;
  function done() {
    box.classList.toggle("has-shots", grid.children.length > 0);
    pages.refresh();
  }
  pick.addEventListener("change", function () {
    Array.prototype.forEach.call(pick.files || [], function (file) {
      if (!/^image\//.test(file.type)) return;
      var fig = document.createElement("figure");
      fig.setAttribute("data-shot", String(++seq));
      var img = document.createElement("img");
      img.src = URL.createObjectURL(file);
      img.alt = file.name;
      var rm = document.createElement("button");
      rm.type = "button";
      rm.className = "btn btn-sm btn-light ho-shot-remove";
      rm.setAttribute("aria-label", "ลบรูป " + file.name);
      rm.innerHTML = '<i class="bi bi-x-lg"></i>';
      fig.appendChild(img);
      fig.appendChild(rm);
      grid.appendChild(fig);
      img.addEventListener("load", function () { pages.refresh(); });
    });
    pick.value = "";
    done();
  });
  document.addEventListener("click", function (e) {
    var rm = e.target.closest && e.target.closest(".ho-shot-remove");
    var fig = rm && rm.closest("[data-shot]");
    if (!fig) return;
    var orig = grid.querySelector('[data-shot="' + fig.getAttribute("data-shot") + '"]');
    if (orig) orig.remove();
    done();
  });
})();

/* ดาวน์โหลดเป็นรูป PNG: วาดแผ่นเอกสาร (หน้าตาเดียวกับ PDF) ลงรูปในเบราว์เซอร์ — ไม่ส่งข้อมูลออกนอกเครื่อง
   วิธี: คัดลอกแผ่น + CSS + ฟอนต์ + รูป (แปลงเป็น data URL) ใส่ SVG foreignObject → วาดลง canvas → PNG */
(function () {
  "use strict";
  var btn = document.querySelector("[data-png-now]");
  var status = document.querySelector("[data-png-status]");
  if (!btn || !document.querySelector(".doc-sheet")) return;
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
  function render(sheet) {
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
  function save(blob, name) {
    var a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = name + ".png";
    document.body.appendChild(a);
    a.click();
    setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 5000);
  }
  function run() {
    var sheets = document.querySelectorAll(".doc-sheet-page");
    if (!sheets.length) sheets = document.querySelectorAll(".doc-sheet");
    var base = (btn.getAttribute("data-png-name") || "document").trim().replace(/[\\/:*?"<>|]+/g, "-");
    btn.disabled = true;
    var chain = Promise.resolve();
    Array.prototype.forEach.call(sheets, function (sheet, i) {  // เกินหนึ่งหน้า → หน้าละไฟล์ "… หน้า 1.png"
      chain = chain.then(function () {
        if (status) status.textContent = t("กำลังสร้างรูป PNG…") + (sheets.length > 1 ? " " + (i + 1) + "/" + sheets.length : "");
        return render(sheet);
      }).then(function (blob) {
        save(blob, sheets.length > 1 ? base + " " + t("หน้า {n}/{m}", { n: i + 1, m: sheets.length }).replace("/", "-") : base);
        return new Promise(function (ok) { setTimeout(ok, 400); });  // เว้นจังหวะ เบราว์เซอร์จะได้ไม่บล็อกไฟล์ถัดไป
      });
    });
    chain.then(function () {
      if (status) status.textContent = t("ดาวน์โหลด PNG แล้ว") + (sheets.length > 1 ? " (" + t("{n} ไฟล์", { n: sheets.length }) + ")" : "");
    }).catch(function () {
      if (status) status.textContent = t("สร้างรูป PNG ไม่สำเร็จ — ลองใช้ PDF แทน");
    }).then(function () { btn.disabled = false; });
  }
  btn.addEventListener("click", run);
  if (btn.hasAttribute("data-auto")) window.addEventListener("load", function () { setTimeout(run, 300); });
})();
