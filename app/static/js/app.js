/* Global behaviours (ไม่มี inline script เพื่อให้ CSP เข้มงวดได้) */
(function ($) {
  "use strict";

  // แนบ CSRF token ให้ทุก AJAX request ที่ไม่ใช่ GET
  var csrf = $('meta[name="csrf-token"]').attr("content");
  $.ajaxSetup({
    beforeSend: function (xhr, settings) {
      if (!/^(GET|HEAD|OPTIONS|TRACE)$/i.test(settings.type) && !this.crossDomain) {
        xhr.setRequestHeader("X-CSRFToken", csrf);
      }
    }
  });

  // <a data-open-after="url"> ดาวน์โหลดไฟล์ตามลิงก์ แล้วเปิดอีกหน้าในแท็บใหม่ (เช่น Google Sheet ใหม่ไว้นำเข้า CSV)
  $(document).on("click", "a[data-open-after]", function () {
    const url = this.getAttribute("data-open-after");
    if (/^https:\/\/sheets\.new\/?$/.test(url)) window.open(url, "_blank", "noopener");
  });

  // กด "/" เพื่อไปที่ช่องค้นหาด้านบน (ยกเว้นตอนพิมพ์อยู่ในช่องอื่น)
  $(document).on("keydown", function (e) {
    if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey) return;
    if ($(e.target).is("input, textarea, select, [contenteditable]")) return;
    const box = document.querySelector(".header-search input[name=q]");
    if (box && box.offsetParent) { e.preventDefault(); box.focus(); }
  });

  // ปุ่มรูปตา แสดง/ซ่อนรหัสผ่าน ในทุกช่อง password
  $("input[type=password]").each(function () {
    const input = this;
    const wrap = $('<div class="pw-wrap"></div>');
    $(input).before(wrap);
    wrap.append(input);
    const btn = $('<button type="button" class="pw-toggle" aria-pressed="false"><i class="bi bi-eye"></i></button>')
      .attr("aria-label", t("แสดงรหัสผ่าน"));
    wrap.append(btn);
    btn.on("click", function () {
      const show = input.type === "password";
      input.type = show ? "text" : "password";
      btn.attr({"aria-pressed": String(show), "aria-label": t(show ? "ซ่อนรหัสผ่าน" : "แสดงรหัสผ่าน")});
      btn.find("i").attr("class", show ? "bi bi-eye-slash" : "bi bi-eye");
      input.focus();
    });
  });

  // ---------- ไฟล์แนบ (รูป / วิดีโอ) — input[data-media]
  // รูปเกิน 6 MB → ย่อในเครื่องก่อนส่ง (เซิร์ฟเวอร์ย่อซ้ำอีกชั้น) · วิดีโอต้องยาวไม่เกิน 1 นาที 30 วินาทีและไม่เกิน 200 MB
  var IMAGE_MAX = 6 * 1024 * 1024, VIDEO_MAX = 200 * 1024 * 1024, VIDEO_SECONDS = 90;
  var mediaPending = 0;

  function isVideo(f) { return /^video\//.test(f.type) || /\.(mp4|mov|m4v)$/i.test(f.name); }

  function canvasBlob(canvas, quality) {
    return new Promise(function (resolve) { canvas.toBlob(resolve, "image/jpeg", quality); });
  }

  async function shrinkImage(file) {
    if (file.size <= IMAGE_MAX || !/^image\//.test(file.type) || !window.createImageBitmap) return file;
    var bmp = await createImageBitmap(file);
    var scale = Math.min(1, 4000 / Math.max(bmp.width, bmp.height));
    var quality = 0.85, blob = null;
    for (var i = 0; i < 6; i++) {
      var canvas = document.createElement("canvas");
      canvas.width = Math.round(bmp.width * scale); canvas.height = Math.round(bmp.height * scale);
      canvas.getContext("2d").drawImage(bmp, 0, 0, canvas.width, canvas.height);
      blob = await canvasBlob(canvas, quality);
      if (blob && blob.size <= IMAGE_MAX) break;
      if (quality > 0.65) { quality -= 0.1; } else { scale *= 0.8; }
    }
    if (!blob || blob.size > IMAGE_MAX) return file;
    return new File([blob], file.name.replace(/\.[^.]+$/, "") + ".jpg", { type: "image/jpeg" });
  }

  function videoSeconds(file) {
    return new Promise(function (resolve) {
      var v = document.createElement("video"), url = URL.createObjectURL(file);
      v.preload = "metadata";
      v.onloadedmetadata = function () { URL.revokeObjectURL(url); resolve(v.duration); };
      v.onerror = function () { URL.revokeObjectURL(url); resolve(null); };
      v.src = url;
    });
  }

  // ตรวจ / ย่อไฟล์ที่เพิ่งเลือก → คืนไฟล์ที่ใช้ได้
  async function checkMedia(files) {
    var keep = [], problems = [];
    for (var i = 0; i < files.length; i++) {
      var f = files[i];
      if (isVideo(f)) {
        if (f.size > VIDEO_MAX) { problems.push(f.name + ": " + t("วิดีโอใหญ่เกิน 200 MB")); continue; }
        var sec = await videoSeconds(f);
        if (sec && sec > VIDEO_SECONDS + 0.5) {
          problems.push(f.name + ": " + t("วิดีโอยาวเกิน 1 นาที 30 วินาที ({n} วินาที)", { n: Math.round(sec) }));
          continue;
        }
        keep.push(f);
      } else {
        var small = f;
        try { small = await shrinkImage(f); } catch (e) { small = f; }
        keep.push(small);
      }
    }
    if (problems.length) window.alert(problems.join("\n"));
    return keep;
  }

  function setFiles(input, list) {
    var dt = new DataTransfer();
    list.forEach(function (f) { dt.items.add(f); });
    input.files = dt.files;
  }

  // พรีวิว + ปุ่มลบรายไฟล์ (กล่องเดียวใช้ร่วมกันหลายช่องได้ — แยกด้วย data-from)
  function renderPreview(input) {
    var box = document.getElementById(input.getAttribute("data-preview") || "");
    if (!box) return;
    if (!input.id) input.id = "f" + Math.random().toString(36).slice(2);
    box.querySelectorAll("[data-from='" + input.id + "']").forEach(function (n) { n.remove(); });
    var list = input._kept || Array.prototype.slice.call(input.files);
    list.forEach(function (f, idx) {
      var wrap = document.createElement("div");
      wrap.className = "thumb-wrap"; wrap.setAttribute("data-from", input.id);
      var el = document.createElement(isVideo(f) ? "video" : "img");
      el.src = URL.createObjectURL(f); el.className = "thumb";
      if (el.tagName === "VIDEO") { el.muted = true; el.preload = "metadata"; } else { el.alt = f.name; }
      var del = document.createElement("button");
      del.type = "button"; del.className = "thumb-del";
      del.setAttribute("aria-label", t("ลบไฟล์นี้") + " " + f.name); del.title = t("ลบไฟล์นี้");
      del.innerHTML = '<i class="bi bi-x-lg" aria-hidden="true"></i>';
      del.addEventListener("click", function () {
        var kept = (input._kept || Array.prototype.slice.call(input.files)).slice();
        kept.splice(idx, 1);
        input._kept = kept;
        if (window.DataTransfer) setFiles(input, kept);
        renderPreview(input);
        input.dispatchEvent(new CustomEvent("media-removed", { bubbles: true }));
      });
      wrap.append(el, del);
      box.append(wrap);
    });
  }

  // ---------- หน้างาน: form[data-auto-upload] เลือก / ถ่าย / ลากมาวาง = อัปโหลดทันที ทีละไฟล์ หน้าไม่โหลดใหม่
  var uploading = 0, uploadQueue = Promise.resolve();
  function sendMedia(url, data) {
    return fetch(url, { method: "POST", body: data, credentials: "same-origin", headers: { "X-Requested-With": "XMLHttpRequest" } })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) {
        if (!d.ok) { throw new Error(d.error || t("อัปโหลดไม่สำเร็จ กรุณาลองใหม่")); }
      }); }, function () { throw new Error(t("อัปโหลดไม่สำเร็จ กรุณาลองใหม่")); });
  }
  function refreshMedia() {  // ดึงเฉพาะรายการรูปใหม่ ที่พิมพ์ค้างไว้ช่องอื่นไม่หาย
    return fetch(location.href, { credentials: "same-origin" }).then(function (r) { return r.text(); }).then(function (html) {
      var doc = new DOMParser().parseFromString(html, "text/html");
      ["work-media", "work-media-count"].forEach(function (id) {
        var now = document.getElementById(id), fresh = doc.getElementById(id);
        if (now && fresh) { now.innerHTML = fresh.innerHTML; }
      });
    });
  }
  function uploadError(problems) {
    var box = document.querySelector("[data-upload-error]");
    box.hidden = !problems.length;
    box.textContent = problems.join(" · ");
  }
  function autoUpload(form, files) {
    if (!files.length) { return; }
    var box = form.querySelector(".thumbs"), problems = [], tiles = files.map(function (f) {
      var wrap = document.createElement("div"), el = document.createElement(isVideo(f) ? "video" : "img"), spin = document.createElement("span");
      wrap.className = "thumb-wrap is-uploading"; el.className = "thumb"; el.src = URL.createObjectURL(f);
      if (el.tagName === "IMG") { el.alt = f.name; } else { el.muted = true; }
      spin.className = "spinner-border spinner-border-sm"; spin.setAttribute("role", "status"); spin.setAttribute("aria-label", t("กำลังอัปโหลด"));
      wrap.append(el, spin); box.append(wrap);
      return wrap;
    });
    uploading++;
    uploadError([]);
    files.forEach(function (f) {
      uploadQueue = uploadQueue.then(function () {
        var data = new FormData();
        data.append("csrf_token", form.elements.csrf_token.value);
        data.append("files", f, f.name);
        return sendMedia(form.action, data);
      }).catch(function (e) { problems.push(f.name + ": " + e.message); });
    });
    uploadQueue = uploadQueue.then(refreshMedia).catch(function () { problems.push(t("โหลดรายการรูปไม่สำเร็จ กรุณารีเฟรชหน้า")); }).then(function () {
      tiles.forEach(function (w) { URL.revokeObjectURL(w.firstChild.src); w.remove(); });
      uploading--;
      uploadError(problems);
    });
  }
  window.addEventListener("beforeunload", function (e) {  // ยังอัปโหลดไม่เสร็จ → เบราว์เซอร์ถามก่อนออก
    if (uploading) { e.preventDefault(); e.returnValue = ""; setTimeout(stopLoading, 500); }
  });
  // ลากไฟล์มาวาง: วางพลาดนอกกรอบต้องไม่เปิดไฟล์ทับหน้า
  function hasFiles(e) { return document.querySelector("[data-drop-zone]") && e.dataTransfer && Array.prototype.indexOf.call(e.dataTransfer.types, "Files") >= 0; }
  function dropZone(e) { return e.target.closest ? e.target.closest("[data-drop-zone]") : null; }
  function markDrop(zone) { document.querySelectorAll("[data-drop-zone]").forEach(function (z) { z.classList.toggle("is-drop", z === zone); }); }
  document.addEventListener("dragover", function (e) {
    if (!hasFiles(e)) { return; }
    e.preventDefault();
    var zone = dropZone(e);
    e.dataTransfer.dropEffect = zone ? "copy" : "none";
    markDrop(zone);
  });
  document.addEventListener("dragleave", function (e) { if (!e.relatedTarget) { markDrop(null); } });
  document.addEventListener("drop", function (e) {
    if (!hasFiles(e)) { return; }
    e.preventDefault();
    markDrop(null);
    var zone = dropZone(e);
    if (zone) { takeFiles(document.getElementById(zone.getAttribute("data-drop-zone")), Array.prototype.slice.call(e.dataTransfer.files)); }
  });
  function takeFiles(form, files) {
    mediaPending++;
    checkMedia(files).then(function (ok) { autoUpload(form, ok); }).finally(function () { mediaPending--; });
  }

  // เลือกไฟล์เพิ่ม → ต่อท้ายไฟล์เดิม (ไม่ทับ) เช่น ถ่ายรูปทีละรูปหลายครั้ง
  document.addEventListener("change", function (e) {
    var input = e.target;
    if (!input.matches || !input.matches("input[type=file][data-media]")) return;
    var fresh = Array.prototype.slice.call(input.files);
    if (input.form && input.form.hasAttribute("data-auto-upload")) {
      if (fresh.length) { takeFiles(input.form, fresh); input.value = ""; }
      return;
    }
    var before = input.hasAttribute("data-media-replace") ? [] : (input._kept || []);  // สติ๊กเกอร์: ใช้รูปล่าสุดรูปเดียว
    if (!window.DataTransfer) { renderPreview(input); return; }  // เบราว์เซอร์เก่า: ใช้ไฟล์ชุดล่าสุดอย่างเดียว
    if (!fresh.length) { setTimeout(function () { setFiles(input, before); }); return; }  // กดยกเลิก → คงไฟล์เดิม
    mediaPending++;
    checkMedia(fresh).then(function (ok) {
      input._kept = before.concat(ok);
      setFiles(input, input._kept);
      renderPreview(input);
    }).finally(function () { mediaPending--; });
  }, true);

  // ฟอร์มที่มีไฟล์แนบ: รอไฟล์เตรียมเสร็จก่อนส่ง · data-require-media = ต้องมีอย่างน้อย 1 ไฟล์
  $(document).on("submit", "form[data-media-form]", function (e) {
    if (mediaPending > 0) { e.preventDefault(); window.alert(t("กำลังเตรียมไฟล์ รอสักครู่แล้วกดอีกครั้ง")); }
  });
  $(document).on("submit", "form[data-require-media]", function (e) {
    if (mediaPending > 0) { e.preventDefault(); window.alert(t("กำลังเตรียมไฟล์ รอสักครู่แล้วกดอีกครั้ง")); return; }
    var n = 0;
    $(this).find("input[type=file][data-media]:not([data-media-optional])").each(function () { n += this.files.length; });
    if (!n) { e.preventDefault(); window.alert($(this).data("require-media")); }
  });

  // <form data-confirm="..."> ถามยืนยันก่อนส่ง
  $(document).on("submit", "form[data-confirm]", function (e) {
    if (!window.confirm($(this).data("confirm"))) { e.preventDefault(); }
  });
  $(document).on("submit", "form[data-media-del]", function (e) {  // กากบาทบนรูป: ลบแล้วรายการอัปเดตเอง
    if (e.isDefaultPrevented()) { return; }
    e.preventDefault();
    var btn = this.querySelector("button");
    btn.disabled = true;
    sendMedia(this.action, new FormData(this)).then(refreshMedia).then(function () { uploadError([]); })
      .catch(function (err) { btn.disabled = false; uploadError([err.message]); });
  });
  // รายการงานซ่อม: ติ๊กหลายงาน / ทั้งหน้า / ทุกงานตามตัวกรอง → ปิดงานพร้อมกัน
  function bulkRefresh() {
    var $form = $("[data-bulk]");
    if (!$form.length) { return; }
    var all = $form.find("[data-bulk-all]").prop("checked");
    var n = $(".bulk-check:checked").length;
    $(".bulk-check, [data-bulk-page]").prop("disabled", all);
    $("[data-bulk-count]").text(all ? $form.find("[data-bulk-all]").data("total") : n);  // แถบเลือก + modal ลบ
    $form.find("[data-bulk-submit]").prop("disabled", !all && !n);
  }
  $(document).on("change", "[data-bulk-page]", function () {
    $(".bulk-check").prop("checked", this.checked);
    bulkRefresh();
  });
  $(document).on("change", ".bulk-check, [data-bulk-all]", bulkRefresh);
  $(bulkRefresh);
  // หน้าต่างปิดงาน / เปลี่ยนสถานะ: เปิดทุกครั้งเริ่มใหม่ · Enter = ปุ่มยืนยันของหน้าต่างนั้น (ฟอร์มเดียวกันมีหลายปุ่ม)
  $(document).on("show.bs.modal", "[data-bulk-modal]", function () {
    $(this).find("[data-bulk-first], [data-forward-pick], input:not([type=checkbox])").val("").trigger("change");
    $(this).find("input[type=checkbox]").prop("checked", false);
  }).on("shown.bs.modal", "[data-bulk-modal]", function () {
    $(this).find("[data-bulk-first]").trigger("focus");
  }).on("change input", "[data-bulk-need], [data-forward-pick], [data-forward-new]", function (e) {
    // เลือก "ส่งต่อร้านอื่น" → ต้องเลือกปลายทาง (หรือพิมพ์ชื่อใหม่) ก่อนจึงยืนยันได้
    var $m = $(this).closest(".modal"), need = $m.find("[data-bulk-need]")[0];
    var forward = $(need.options[need.selectedIndex]).is("[data-forward]");
    var pick = $m.find("[data-forward-pick]")[0], fresh = $m.find("[data-forward-new]")[0];
    if (forward && this === need && !pick.value && pick.options.length === 2) { pick.value = "+new"; }  // ยังไม่มีรายชื่อเลย
    $m.find("[data-forward-box]").prop("hidden", !forward);
    fresh.hidden = pick.value !== "+new";
    if (this === pick && e.type === "change" && !fresh.hidden) { fresh.focus(); }
    var to = fresh.hidden ? pick.value : fresh.value.trim();
    $m.find("[type=submit]").prop("disabled", !need.value || (forward && !to));
  }).on("keydown", "[data-bulk-modal] input", function (e) {
    if (e.key !== "Enter" || e.originalEvent.isComposing) { return; }
    e.preventDefault();
    $(this).closest(".modal").find("[type=submit]")[0].click();
  });

  // ติ๊กทีละเยอะ (เกิน 100 งาน / ทุกงานตามตัวกรอง): แบ่งส่งทีละ 100 งานต่อรอบ กันเซิร์ฟเวอร์รับไม่ไหว แล้วสรุปผลรวม
  var BULK_CHUNK = 100;
  function bulkPost(url, data) {
    return fetch(url, { method: "POST", body: data, credentials: "same-origin", headers: { "X-Bulk": "1" } })
      .then(function (r) {
        return r.json().catch(function () { return { error: t("เซิร์ฟเวอร์ตอบกลับผิดรูปแบบ") + " (" + r.status + ")" }; });
      });
  }
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!form.matches || !form.matches("[data-bulk]") || e.defaultPrevented) { return; }
    var all = form.querySelector("[data-bulk-all]");
    var picked = Array.prototype.map.call(document.querySelectorAll('.bulk-check:checked[form="' + form.id + '"]'),
      function (c) { return c.value; });
    var everything = all && all.checked;
    if (!everything && picked.length <= BULK_CHUNK) { return; }  // ไม่เยอะ → ส่งฟอร์มตามปกติ
    e.preventDefault();
    var submitter = e.submitter;
    var url = (submitter && submitter.getAttribute("formaction")) || form.getAttribute("action");
    var modal = submitter && submitter.closest(".modal");
    if (modal && window.bootstrap) { bootstrap.Modal.getOrCreateInstance(modal).hide(); }
    $(form).find("button, select, input").prop("disabled", true);

    var box = document.createElement("div");
    box.className = "bulk-progress card";
    box.setAttribute("role", "status");
    box.setAttribute("aria-live", "polite");
    var label = document.createElement("div");
    label.className = "fw-semibold mb-2";
    var bar = document.createElement("progress");
    bar.className = "bulk-progress-bar";
    var list = document.createElement("ul");
    list.className = "small text-warning-emphasis mb-0 mt-2";
    box.appendChild(label); box.appendChild(bar); box.appendChild(list);
    form.parentNode.insertBefore(box, form.nextSibling);

    function base() {
      $(form).find("button, select, input").prop("disabled", false);
      var fd = new FormData(form);
      fd.delete("repair_ids"); fd.delete("all_filtered");
      return fd;
    }
    function finish(done, problems, error) {
      label.textContent = error ? t("หยุดส่ง: {e}", { e: error }) + " — " + t("ส่งสำเร็จไปแล้ว {n} งาน", { n: done })
        : t("เสร็จแล้ว: สำเร็จ {n} งาน · ไม่สำเร็จ {m} งาน", { n: done, m: problems.length });
      problems.slice(0, 20).forEach(function (p) { var li = document.createElement("li"); li.textContent = p; list.appendChild(li); });
      if (problems.length > 20) { var li = document.createElement("li"); li.textContent = t("และอีก {n} งาน", { n: problems.length - 20 }); list.appendChild(li); }
      var ok = document.createElement("button");
      ok.type = "button"; ok.className = "btn btn-sm btn-primary mt-2"; ok.textContent = t("ตกลง");
      ok.addEventListener("click", function () { window.location.reload(); });
      box.appendChild(ok);
      ok.focus();
    }
    function run(ids) {
      var rounds = Math.ceil(ids.length / BULK_CHUNK), done = 0, problems = [], i = 0;
      bar.max = ids.length; bar.value = 0;
      function next() {
        if (i >= rounds) { finish(done, problems); return; }
        label.textContent = t("กำลังส่งรอบ {i} จาก {n} (ครั้งละ {c} งาน) — สำเร็จแล้ว {d} งาน",
          { i: i + 1, n: rounds, c: BULK_CHUNK, d: done });
        var fd = base();
        ids.slice(i * BULK_CHUNK, (i + 1) * BULK_CHUNK).forEach(function (id) { fd.append("repair_ids", id); });
        $(form).find("button, select, input").prop("disabled", true);
        bulkPost(url, fd).then(function (res) {
          if (res.error) { finish(done, problems, res.error); return; }
          done += res.done || 0;
          problems = problems.concat(res.problems || []);
          i += 1;
          bar.value = Math.min(ids.length, i * BULK_CHUNK);
          next();
        }).catch(function () { finish(done, problems, t("เชื่อมต่อเซิร์ฟเวอร์ไม่ได้")); });
      }
      next();
    }
    if (everything) {
      label.textContent = t("กำลังรวบรวมรายการงาน…");
      var fd = base();
      fd.append("all_filtered", "1"); fd.append("ids_only", "1");
      $(form).find("button, select, input").prop("disabled", true);
      bulkPost(url, fd).then(function (res) {
        if (res.error) { finish(0, [], res.error); return; }
        run(res.ids || []);
      }).catch(function () { finish(0, [], t("เชื่อมต่อเซิร์ฟเวอร์ไม่ได้")); });
    } else {
      run(picked);
    }
  }, true);

  // รายการงานซ่อม: ไอคอนถังขยะ → modal ยืนยัน (ตั้งปลายทางและเลขงานของแถวที่กด)
  var delModal = document.getElementById("delete-modal");
  if (delModal) {
    delModal.addEventListener("show.bs.modal", function (e) {
      var btn = e.relatedTarget;
      if (!btn) { return; }
      delModal.querySelector("[data-delete-form]").setAttribute("action", btn.getAttribute("data-delete-url"));
      delModal.querySelector("[data-delete-code]").textContent = btn.getAttribute("data-delete-code") || "";
      delModal.querySelector("[data-delete-device]").textContent = btn.getAttribute("data-delete-device") || "";
    });
  }

  $(document).on("click", "[data-confirm-submit]", function (e) {
    if (this.form && !this.form.checkValidity()) { return; }  // ยังกรอกไม่ครบ → ให้เบราว์เซอร์บอกช่องที่ขาดก่อน
    if (!window.confirm($(this).data("confirm-submit"))) { e.preventDefault(); }
  });

  // กันกดส่งฟอร์มซ้ำ
  $(document).on("submit", "form", function (e) {
    if (e.isDefaultPrevented() || this.hasAttribute("data-keep-enabled")) { return; }  // ดาวน์โหลดไฟล์: หน้าไม่เปลี่ยน ปุ่มต้องกดต่อได้
    var $btn = $(this.elements).filter('button[type="submit"]');  // รวมปุ่มนอกฟอร์ม (form="...")
    setTimeout(function () { $btn.prop("disabled", true); }, 0);
  });

  // ---------- Loading
  //  เปลี่ยนเมนู / หน้า = หน้าขาว "กำลังโหลด" ทั้งจอทันที ค้างจนหน้าใหม่ครบแล้วค่อยเผย (boot.js ของหน้าถัดไปทำต่อ อย่างน้อย 400ms)
  //  กรอง / เปลี่ยนหน้าในตารางเดิม = แท่งโหลดเฉพาะแถวข้อมูล (ตัวกรอง หัวตาราง ยังอยู่) · เร็วกว่า 250ms ไม่ขึ้น
  //  บันทึก (POST) = บังทั้งจอ กันกดซ้ำ · รอข้อมูลในหน้าเดิม (AJAX) = แถบบาง ๆ ด้านบน
  var overlay = document.getElementById("page-loading"), bar = document.getElementById("ajax-loading");
  var root = document.documentElement, ROWS_DELAY = 250;
  var timer = null, giveUp = null, ldTimer = null, downloading = false, posting = false, nextKind = null;
  var FILE = /\.(pdf|csv|xlsx)$|\/pdf$/i;  // ดาวน์โหลด: หน้าไม่เปลี่ยน ไม่ต้องขึ้น Loading
  var going = null, busy = 0;
  var DATA = ".app-main tbody td, .app-main .kb-card, .app-main .wage-card, .app-main .doc-sheet-page";  // ส่วนที่เป็นข้อมูล (ตรงกับ app.css)
  function loadKind(url) {  // หน้าเดิมที่มีข้อมูลแสดงอยู่ = same · นอกนั้น = page
    try { if (new URL(url, location.href).pathname !== location.pathname) { return "page"; } } catch (e) { return "page"; }
    return Array.prototype.some.call(document.querySelectorAll(DATA), function (el) { return el.offsetParent !== null; }) ? "same" : "page";
  }
  function hideLoad() {
    clearTimeout(ldTimer); ldTimer = null;
    root.classList.remove("ld-on");
    try { sessionStorage.removeItem("ldAt"); } catch (e) { /* โหมดส่วนตัว */ }
  }
  function showLoad() {
    root.setAttribute("data-ld", nextKind || "page");
    root.classList.add("ld-on");
    try { sessionStorage.setItem("ldAt", String(Date.now())); sessionStorage.setItem("ldKind", nextKind || "page"); } catch (e) { /* ไม่มีก็แค่ไม่ค้างต่อ */ }
  }
  function stopLoading() {
    clearTimeout(timer); clearTimeout(giveUp); timer = null; overlay.hidden = true; bar.hidden = !busy;
    posting = false; nextKind = null;
    hideLoad();
    if (going) { going.classList.remove("is-going"); going = null; }
  }
  function startLoading(fromLink, link, cover) {
    if (link && link.closest(".sb-link")) {  // เมนูที่กด: ไฮไลต์ + หมุนทันที (กดเมนูอื่นซ้ำ = ย้ายไฮไลต์ ไม่ขึ้นสองอัน)
      if (going && going !== link) { going.classList.remove("is-going"); }
      going = link;
      link.classList.add("is-going");
    }
    bar.hidden = false;  // แถบด้านบนขึ้นทันทีที่กด
    if (cover && !timer) { timer = setTimeout(function () { overlay.hidden = false; }, 150); }  // บันทึกที่เสร็จทันทีไม่ต้องกระพริบ
    if (fromLink && !giveUp) { giveUp = setTimeout(stopLoading, 60000); }
  }
  function leaving(e) {  // หน้ากำลังจะเปลี่ยนจริง (ไม่มีใครถามยืนยันก่อนออก) → ขึ้นหน้าโหลด
    if (downloading) { return; }
    startLoading(true);
    if (posting || e.defaultPrevented || ldTimer || root.classList.contains("ld-on")) { return; }
    if (nextKind === "same") { ldTimer = setTimeout(showLoad, ROWS_DELAY); } else { showLoad(); }
  }
  function skipOnce() { downloading = true; setTimeout(function () { downloading = false; }, 1500); }
  $(document).on("click", "a[href]", function (e) {
    if (e.isDefaultPrevented() || e.button || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) { return; }
    if (this.target && this.target !== "_self") { return; }
    if (!/^https?:$/.test(this.protocol)) { skipOnce(); return; }
    if (this.hasAttribute("download") || this.hasAttribute("data-open-after") || FILE.test(this.pathname)) { skipOnce(); return; }
    if (this.getAttribute("href").charAt(0) === "#") { return; }
    if (this.hash && this.href.split("#")[0] === location.href.split("#")[0]) { return; }
    nextKind = loadKind(this.href);
    startLoading(true, this);
  });
  $(document).on("submit", "form", function (e) {
    if (e.isDefaultPrevented()) { return; }
    if (this.hasAttribute("data-keep-enabled")) { skipOnce(); return; }
    if (this.target && this.target !== "_self") { return; }
    if ((this.getAttribute("method") || "get").toLowerCase() === "post") {
      posting = true;  // บันทึก: บังทั้งจอแบบโปร่ง (ผลอาจกลับมาหน้าเดิมพร้อมข้อความผิดพลาด)
      startLoading(false, null, true);
    } else {
      nextKind = loadKind(this.action || location.href);
      startLoading(false);
    }
  });
  // ฟังทีหลังสุด (หลังสคริปต์ของหน้า) → รู้ว่ามีหน้าไหนถามยืนยันก่อนออก (แก้ค้างไว้) หรือไม่
  window.addEventListener("load", function () { window.addEventListener("beforeunload", leaving); });
  window.addEventListener("pageshow", stopLoading);  // กลับมาด้วยปุ่มย้อนกลับ (หน้าจาก cache) ต้องไม่ค้างหน้าโหลด
  // ขึ้นหน้าโหลดแล้วหน้าไม่เปลี่ยน (เช่นได้ไฟล์ดาวน์โหลดแทน) → ผู้ใช้กด / พิมพ์อะไรก็คืนเนื้อหาเดิม
  ["pointerdown", "keydown"].forEach(function (type) {
    document.addEventListener(type, function () { if (root.classList.contains("ld-on")) { stopLoading(); } }, true);
  });
  function ajax(n) { busy = Math.max(0, busy + n); bar.hidden = !busy && !timer; }
  $(document).ajaxSend(function () { ajax(1); }).ajaxComplete(function () { ajax(-1); });
  if (window.fetch) {
    var realFetch = window.fetch;
    window.fetch = function () {
      ajax(1);
      return realFetch.apply(window, arguments).finally(function () { ajax(-1); });
    };
  }

  // ---------- ปุ่มย้อนกลับ: ไปหน้าก่อนหน้าจริง (ข้ามหน้าเดิมที่เพิ่งกดบันทึก) ไม่มีหน้าก่อนหน้า = หน้าหลัก
  try {
    var trail = JSON.parse(sessionStorage.getItem("trail") || "[]");
    if (!document.querySelector(".app-header")) { trail = []; }  // หน้าเข้าสู่ระบบ → เริ่มใหม่
    else {
      var seen = trail.map(function (u) { return u.split("?")[0]; }).lastIndexOf(location.pathname);
      if (seen >= 0) { trail = trail.slice(0, seen); }  // กลับมาหน้าที่เคยผ่าน → ตัดทางเดินหลังจากนั้น
      trail.push(location.pathname + location.search);
    }
    trail = trail.slice(-30);
    sessionStorage.setItem("trail", JSON.stringify(trail));
    if (trail.length > 1) { $("[data-back]").attr("href", trail[trail.length - 2]); }
  } catch (err) { /* เบราว์เซอร์ปิด sessionStorage → ใช้ลิงก์หน้าหลัก */ }

  // Tooltip ของเมนูไอคอน
  document.querySelectorAll('[data-bs-toggle="tooltip"]').forEach(function (node) {
    bootstrap.Tooltip.getOrCreateInstance(node);
  });

  // เมนูข้าง: ย่อ/ขยาย (จำไว้ใน cookie เพื่อให้หน้าถัดไปแสดงถูกตั้งแต่โหลด) + tooltip ชื่อเมนูตอนย่อ
  var sbTips = [];
  function sbSync() {
    var collapsed = document.body.classList.contains("sb-collapsed");
    sbTips.forEach(function (t) { t.dispose(); });
    sbTips = [];
    if (collapsed) {
      document.querySelectorAll(".app-sidebar [data-sb-tip]").forEach(function (node) {
        sbTips.push(new bootstrap.Tooltip(node, { title: node.getAttribute("data-sb-tip"), placement: "right" }));
      });
    }
  }
  $(document).on("click", "#sb-toggle", function () {
    var collapsed = document.body.classList.toggle("sb-collapsed");
    document.querySelector(".app-sidebar").classList.toggle("is-collapsed", collapsed);
    this.setAttribute("aria-pressed", collapsed ? "true" : "false");
    document.cookie = "sb_collapsed=" + (collapsed ? "1" : "0") + "; path=/; max-age=31536000; SameSite=Lax";
    sbSync();
  });
  if (window.matchMedia("(min-width: 992px)").matches) { sbSync(); }

  // Permission matrix: เลือกทั้งหมด / ล้าง / สลับทั้งแถว
  $(document).on("click", "[data-perm-all]", function () {
    var on = $(this).data("perm-all") === 1;
    $('input[name="perm"]:not(:disabled)').prop("checked", on);
  });
  // แม่แบบสิทธิ์ (หน้าแก้บทบาท): ติ๊กตามแม่แบบแทนของเดิมทั้งหมด — ยังไม่บันทึกจนกดปุ่มบันทึก
  $(document).on("change", "[data-perm-template]", function () {
    if (!this.value) { return; }
    var keys = (this.options[this.selectedIndex].getAttribute("data-perms") || "").split(" ");
    $('input[name="perm"]:not(:disabled)').each(function () { this.checked = keys.indexOf(this.value) >= 0; });
  });
  // เพิ่มบทบาท: เลือกสิทธิ์เริ่มต้น → เติมชื่อ/คำอธิบาย (ถ้ายังไม่ได้พิมพ์เอง) และแสดงว่าทำอะไรได้บ้าง
  $("[data-role-template]").each(function () {
    var select = this, form = select.form, filled = { name: "", description: "" };
    function sync() {
      var opt = select.options[select.selectedIndex];
      document.querySelectorAll("[data-role-preview]").forEach(function (box) {
        box.hidden = box.getAttribute("data-role-preview") !== select.value;
      });
      ["name", "description"].forEach(function (key) {
        var input = form.elements[key];
        if (input.value && input.value !== filled[key]) { return; }
        input.value = filled[key] = opt.getAttribute("data-" + key) || "";
      });
    }
    select.addEventListener("change", sync);
    sync();
  });

  $(document).on("click", "[data-perm-toggle-row]", function () {
    var $boxes = $(this).closest("[data-perm-row]").find('input[name="perm"]:not(:disabled)');
    var allOn = $boxes.length === $boxes.filter(":checked").length;
    $boxes.prop("checked", !allOn);
  });

  // แก้ค่าในแถวแล้วยังไม่บันทึก → ปุ่ม "บันทึก" ของแถวนั้นเป็นสีเข้ม (ช่องอยู่คนละ <td> ผูกด้วย form="…")
  $(document).on("input change", "input, select", function () {
    var form = this.form;
    if (!form || !form.hasAttribute("data-save-dirty")) { return; }
    var dirty = Array.prototype.some.call(form.elements, function (el) {
      if (el.tagName === "SELECT") {
        var start = Array.prototype.findIndex.call(el.options, function (o) { return o.defaultSelected; });
        return el.selectedIndex !== Math.max(start, 0);
      }
      return el.tagName === "INPUT" && el.type !== "hidden" && el.value !== el.defaultValue;
    });
    $(form).find('[type="submit"]').toggleClass("btn-primary", dirty).toggleClass("btn-outline-primary", !dirty);
  });
})(jQuery);
