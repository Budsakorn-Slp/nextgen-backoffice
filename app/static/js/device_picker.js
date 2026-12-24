/* เมนู Export: เลือกรายเครื่องเอง — ค้นหา / กรองกี่รอบก็ได้ ที่ติ๊กไว้ไม่หาย แล้วเขียนเลขงานลงช่อง picks (คั่นด้วยจุด)
   ของฟอร์ม [data-pick-form] และแจ้ง change: ใบสรุป = ตัวอย่างเปลี่ยนทันที · หน้าอื่น (data-pick-submit) = เปิดหน้าใหม่ */
(function () {
  "use strict";
  var modal = document.getElementById("device-picker");
  if (!modal || !window.fetch) { return; }
  var t = window.t || function (s) { return s; };
  var body = modal.querySelector("[data-pick-body]"), error = modal.querySelector("[data-pick-error]");
  var onlyBtn = modal.querySelector("[data-pick-only]");
  var max = Number(modal.getAttribute("data-max")), single = modal.hasAttribute("data-single");
  var company = JSON.parse(modal.getAttribute("data-known") || "{}");  // งาน → บริษัท
  var picked = [], only = false, page = 1, timer = null, seq = 0;

  function field() { return document.querySelector("[data-pick-form] [name=picks]"); }
  function saved() { var el = field(); return el && el.value ? el.value.split(".") : []; }
  function say(text) { error.textContent = text || ""; error.hidden = !text; }
  function boxes() { return Array.prototype.slice.call(body.querySelectorAll("[data-pick]")); }
  function paint() {
    var all = boxes(), on = 0, head = body.querySelector("[data-pick-page]");
    all.forEach(function (b) { b.checked = picked.indexOf(b.value) >= 0; if (b.checked) { on += 1; } });
    if (head) { head.checked = all.length > 0 && on === all.length; head.indeterminate = on > 0 && on < all.length; }
    modal.querySelector("[data-pick-count]").textContent = picked.length;
    onlyBtn.setAttribute("aria-pressed", String(only));
    onlyBtn.textContent = only ? t("กลับไปค้นหา") : t("ดูเฉพาะที่เลือก");
  }
  function add(box) {  // → ข้อความเตือน ถ้าเลือกเครื่องนี้ไม่ได้
    if (picked.indexOf(box.value) >= 0) { return ""; }
    if (picked.length >= max) { return t("เลือกได้ครั้งละไม่เกิน {n} เครื่อง", { n: max }); }
    var mine = box.getAttribute("data-company");
    if (single && picked.some(function (id) { return company[id] && String(company[id]) !== mine; })) {
      return t("เอกสารนี้เลือกได้ครั้งละ 1 บริษัท");
    }
    company[box.value] = mine;
    picked.push(box.value);
    return "";
  }
  function drop(id) { picked = picked.filter(function (x) { return x !== id; }); }

  function load() {
    clearTimeout(timer);
    var mine = ++seq, form = body.querySelector("[data-pick-filter]");
    var args = new URLSearchParams(form ? new FormData(form) : undefined);
    args.set("page", page);
    if (only) { args.set("only", "1"); args.set("picks", picked.join(".")); }
    fetch(modal.getAttribute("data-url") + "?" + args.toString(), { credentials: "same-origin" }).then(function (r) {
      if (!r.ok) { throw new Error(r.status); }
      return r.text();
    }).then(function (html) {
      if (mine !== seq) { return; }
      var doc = document.importNode(new DOMParser().parseFromString(html, "text/html").body, true);
      var next = doc.querySelector("[data-pick-results]"), now = body.querySelector("[data-pick-results]");
      if (!next) { window.location.reload(); return; }  // หมดเวลาเข้าสู่ระบบ
      if (now) { now.replaceWith(next); }  // ช่องค้นหาคงเดิม เคอร์เซอร์ไม่หลุด
      else { body.replaceChildren.apply(body, Array.prototype.slice.call(doc.childNodes)); }
      body.querySelector("[data-pick-filter]").hidden = only;
      paint();
    }).catch(function () { if (mine === seq) { say(t("เชื่อมต่อเซิร์ฟเวอร์ไม่ได้")); } });
  }
  function later(ms) { clearTimeout(timer); timer = setTimeout(function () { page = 1; load(); }, ms); }

  modal.addEventListener("show.bs.modal", function () { picked = saved(); only = false; page = 1; say(""); paint(); load(); });
  modal.addEventListener("input", function (e) { if (e.target.name === "q") { later(300); } });
  modal.addEventListener("submit", function (e) { e.preventDefault(); e.stopPropagation(); later(0); });
  modal.addEventListener("change", function (e) {
    var el = e.target, msg = "";
    if (el.tagName === "SELECT") { later(0); return; }
    if (el.matches("[data-pick]")) {
      if (el.checked) { msg = add(el); } else { drop(el.value); }
    } else if (el.matches("[data-pick-page]")) {
      boxes().forEach(function (b) { if (el.checked) { msg = add(b) || msg; } else { drop(b.value); } });
    } else { return; }
    say(msg);
    paint();
  });
  modal.addEventListener("click", function (e) {
    var go = e.target.closest("[data-pick-goto]");
    if (go) { page = Number(go.getAttribute("data-pick-goto")); load(); return; }
    if (e.target.closest("[data-pick-only]")) { only = !only; page = 1; say(""); load(); return; }
    if (e.target.closest("[data-pick-none]")) { picked = []; say(""); if (only) { page = 1; load(); } else { paint(); } return; }
    if (e.target.closest("[data-pick-apply]")) { window.bootstrap.Modal.getOrCreateInstance(modal).hide(); write(picked); }
  });

  function write(ids) {
    var el = field(), value = ids.join(".");
    if (!el || el.value === value) { return; }
    el.value = value;
    el.dispatchEvent(new Event("change", { bubbles: true }));
    if (el.form.hasAttribute("data-pick-submit")) { if (ids.length) { el.form.requestSubmit(); } else { window.location.assign(el.form.action); } }
  }
  document.addEventListener("click", function (e) {
    var one = e.target.closest("[data-pick-remove]");
    if (one) { write(saved().filter(function (x) { return x !== one.getAttribute("data-pick-remove"); })); }
    if (e.target.closest("[data-pick-clear]")) { write([]); }
  });
})();
