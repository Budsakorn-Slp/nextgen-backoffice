/* ค้นหาด้วยรูปสติ๊กเกอร์หลังเครื่อง: ถ่ายรูป → เซิร์ฟเวอร์อ่าน SN/IMEI (OCR) → เปิดงานซ่อมของเครื่องนั้น */
(function () {
  "use strict";
  var input = document.getElementById("photo-search-input");
  var box = document.getElementById("photo-search-status");
  if (!input || !box) return;
  var csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || "";

  function show(kind, message, link) {
    box.className = "photo-search-status alert alert-" + kind + " shadow";
    box.replaceChildren(document.createTextNode(message));
    if (link) {
      var a = document.createElement("a");
      a.href = link.href; a.textContent = link.text; a.className = "ms-2 alert-link";
      box.append(a);
    }
    var close = document.createElement("button");
    close.type = "button"; close.className = "btn-close ms-2"; close.setAttribute("aria-label", t("ปิด"));
    close.addEventListener("click", function () { box.hidden = true; });
    box.append(close);
    box.hidden = false;
  }

  input.addEventListener("change", function () {
    var file = input.files[0];
    if (!file) return;
    show("info", t("กำลังอ่านสติ๊กเกอร์และค้นหาเครื่อง…"));
    var data = new FormData();
    data.append("file", file);
    fetch(input.getAttribute("data-url"), {
      method: "POST", body: data, credentials: "same-origin",
      headers: { "X-CSRFToken": csrf, Accept: "application/json" }
    })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, body: j }; }); })
      .then(function (res) {
        var j = res.body;
        if (!res.ok) return show("danger", (j.error && t(j.error)) || t("อ่านรูปไม่สำเร็จ"));
        if (j.found) {
          show("success", t("พบเครื่อง {ids} — กำลังเปิด…", { ids: j.read.join(" / ") }));
          window.location.href = j.url;
          return;
        }
        var msg = (j.read.length ? t("อ่านได้ {ids}", { ids: j.read.join(" / ") }) + " · " : "") + t(j.message);
        show("warning", msg, j.url ? { href: j.url, text: t("ค้นหาในรายการ") } : null);
      })
      .catch(function () { show("danger", t("เชื่อมต่อไม่สำเร็จ ลองใหม่อีกครั้ง")); })
      .finally(function () { input.value = ""; });
  });
})();
