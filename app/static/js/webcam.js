/* กล้องบนคอมพิวเตอร์ (webcam) สำหรับช่อง input[type=file][capture]
 *
 * มือถือ / แท็บเล็ต: ใช้กล้องของเครื่องตามปกติ (capture="environment")
 * คอมพิวเตอร์: เบราว์เซอร์ไม่เปิดกล้องให้เอง (เปิดหน้าต่างเลือกไฟล์แทน) → เปิดหน้าต่างกล้องในหน้าเว็บ
 *   - ค้นหากล้องที่ต่ออยู่ทั้งหมด เลือกได้ จำกล้องที่ใช้ล่าสุด
 *   - ถ่ายรูป (JPEG) / อัดวิดีโอ MP4 ไม่เกิน 90 วินาที (ถ้าเบราว์เซอร์รองรับ) ไม่อัดเสียง
 *   - ไม่พบกล้อง / ไม่อนุญาต → บอกวิธีแก้ และมีปุ่ม "เลือกไฟล์แทน"
 * ไฟล์ที่ได้ใส่กลับเข้าช่องเดิมแล้วส่ง event change → พรีวิว / OCR / ค้นหาด้วยรูป ทำงานเหมือนถ่ายจากมือถือ
 */
(function () {
  "use strict";
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || !window.DataTransfer) return;
  var touch = window.matchMedia && window.matchMedia("(pointer: coarse)").matches;
  if (touch) return;  // มือถือ / แท็บเล็ต: ใช้กล้องของระบบ

  var KEY = "webcam-device";
  var VIDEO_SECONDS = 90;
  var MP4 = ["video/mp4;codecs=avc1.42E01E", "video/mp4;codecs=avc1", "video/mp4"].filter(function (m) {
    return window.MediaRecorder && MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(m);
  })[0];

  var modal, bsModal, video, select, status, shotBtn, recBtn, fileBtn, timerEl;
  var stream = null, target = null, recorder = null, chunks = [], timer = null, started = 0, bypass = false;

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text) n.textContent = text;
    return n;
  }

  function button(cls, icon, label) {
    var b = el("button", "btn " + cls);
    b.type = "button";
    var i = el("i", "bi " + icon);
    i.setAttribute("aria-hidden", "true");
    b.append(i, document.createTextNode(" " + label));
    return b;
  }

  function build() {
    modal = el("div", "modal fade webcam-modal");
    modal.tabIndex = -1;
    modal.setAttribute("aria-labelledby", "webcam-title");
    var dialog = el("div", "modal-dialog modal-lg modal-dialog-centered");
    var content = el("div", "modal-content");
    var head = el("div", "modal-header");
    var title = el("h2", "modal-title fs-6", t("กล้องของเครื่องนี้"));
    title.id = "webcam-title";
    var close = el("button", "btn-close");
    close.type = "button";
    close.setAttribute("data-bs-dismiss", "modal");
    close.setAttribute("aria-label", t("ปิด"));
    head.append(title, close);

    var body = el("div", "modal-body");
    var row = el("div", "d-flex flex-wrap gap-2 align-items-center mb-2");
    var label = el("label", "small text-secondary", t("กล้อง"));
    label.setAttribute("for", "webcam-select");
    select = el("select", "form-select form-select-sm webcam-select");
    select.id = "webcam-select";
    timerEl = el("span", "badge text-bg-danger ms-auto", "");
    timerEl.hidden = true;
    row.append(label, select, timerEl);
    var stage = el("div", "webcam-stage");
    video = el("video", "webcam-video");
    video.muted = true;
    video.playsInline = true;
    video.autoplay = true;
    stage.append(video);
    status = el("div", "small mt-2", "");
    status.setAttribute("role", "status");
    body.append(row, stage, status);

    var foot = el("div", "modal-footer");
    fileBtn = button("btn-link me-auto", "bi-folder2-open", t("เลือกไฟล์แทน"));
    shotBtn = button("btn-primary", "bi-camera-fill", t("ถ่ายรูป"));
    recBtn = button("btn-danger", "bi-record-circle", t("เริ่มอัดวิดีโอ"));
    foot.append(fileBtn, recBtn, shotBtn);

    content.append(head, body, foot);
    dialog.append(content);
    modal.append(dialog);
    document.body.append(modal);
    bsModal = new bootstrap.Modal(modal);

    select.addEventListener("change", function () {
      localStorage.setItem(KEY, select.value);
      start(select.value);
    });
    shotBtn.addEventListener("click", takePhoto);
    recBtn.addEventListener("click", function () { if (recorder) stopRecording(); else startRecording(); });
    fileBtn.addEventListener("click", function () {
      var input = target;
      bsModal.hide();
      bypass = true;  // เปิดหน้าต่างเลือกไฟล์ของเบราว์เซอร์ตามปกติ
      input.click();
      bypass = false;
    });
    modal.addEventListener("hidden.bs.modal", function () {
      if (recorder) { recorder.onstop = null; recorder.stop(); recorder = null; }
      stopTimer();
      stopStream();
      target = null;
    });
  }

  function say(text, kind) {
    status.textContent = text;
    status.className = "small mt-2 " + (kind === "error" ? "text-danger" : "text-secondary");
  }

  function stopStream() {
    if (stream) stream.getTracks().forEach(function (tr) { tr.stop(); });
    stream = null;
    video.srcObject = null;
  }

  function wantsVideo(input) { return /video/.test(input.getAttribute("accept") || ""); }
  function wantsPhoto(input) { return /image/.test(input.getAttribute("accept") || "image/*"); }

  function listCameras(current) {
    return navigator.mediaDevices.enumerateDevices().then(function (all) {
      var cams = all.filter(function (d) { return d.kind === "videoinput"; });
      select.replaceChildren();
      cams.forEach(function (d, i) {
        var o = el("option", null, d.label || (t("กล้อง") + " " + (i + 1)));
        o.value = d.deviceId;
        select.append(o);
      });
      if (current) select.value = current;
      select.disabled = cams.length < 2;
      return cams;
    });
  }

  function explain(err) {
    var name = err && err.name;
    if (name === "NotAllowedError" || name === "SecurityError") {
      return t("เบราว์เซอร์ไม่อนุญาตให้ใช้กล้อง — กดไอคอนกล้องที่แถบที่อยู่ (URL) เลือก “อนุญาต” แล้วลองใหม่");
    }
    if (name === "NotFoundError" || name === "OverconstrainedError") {
      return t("ไม่พบกล้องที่เครื่องนี้ — ตรวจว่าต่อกล้อง / เปิดกล้องและติดตั้งไดรเวอร์แล้ว หรือกด “เลือกไฟล์แทน”");
    }
    if (name === "NotReadableError" || name === "AbortError") {
      return t("กล้องถูกโปรแกรมอื่นใช้อยู่ (เช่น Zoom / Line / Teams) — ปิดโปรแกรมนั้นแล้วลองใหม่");
    }
    return t("เปิดกล้องไม่ได้ — กด “เลือกไฟล์แทน” เพื่อแนบรูปจากเครื่อง");
  }

  function start(deviceId) {
    stopStream();
    shotBtn.disabled = recBtn.disabled = true;
    say(t("กำลังเปิดกล้อง…"));
    var constraints = { audio: false, video: deviceId ? { deviceId: { exact: deviceId } }
                                                      : { width: { ideal: 1920 }, height: { ideal: 1080 } } };
    return navigator.mediaDevices.getUserMedia(constraints).then(function (s) {
      stream = s;
      video.srcObject = s;
      var track = s.getVideoTracks()[0];
      var used = track && track.getSettings ? track.getSettings().deviceId : deviceId;
      return listCameras(used).then(function () {
        shotBtn.disabled = !wantsPhoto(target);
        recBtn.disabled = !(wantsVideo(target) && MP4);
        if (wantsVideo(target) && !MP4) {
          say(t("เบราว์เซอร์นี้อัดวิดีโอ MP4 ไม่ได้ — ใช้ Chrome / Edge รุ่นล่าสุด หรือกด “เลือกไฟล์แทน”"), "error");
        } else {
          say(wantsVideo(target) ? t("อัดได้ไม่เกิน 1 นาที 30 วินาที (ไม่มีเสียง)") : "");
        }
      });
    }).catch(function (err) {
      if (deviceId && err && err.name === "OverconstrainedError") {  // กล้องที่จำไว้ถูกถอดออก → ใช้กล้องแรก
        localStorage.removeItem(KEY);
        return start(null);
      }
      say(explain(err), "error");
      listCameras(null).catch(function () {});
    });
  }

  function deliver(file) {
    var input = target;
    var dt = new DataTransfer();
    dt.items.add(file);
    input.files = dt.files;
    bsModal.hide();
    input.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function stamp() {
    var d = new Date(), p = function (n) { return String(n).padStart(2, "0"); };
    return d.getFullYear() + p(d.getMonth() + 1) + p(d.getDate()) + "-" + p(d.getHours()) + p(d.getMinutes()) + p(d.getSeconds());
  }

  function takePhoto() {
    if (!stream || !video.videoWidth) return;
    var canvas = document.createElement("canvas");
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    canvas.getContext("2d").drawImage(video, 0, 0);
    canvas.toBlob(function (blob) {
      if (blob) deliver(new File([blob], "webcam-" + stamp() + ".jpg", { type: "image/jpeg" }));
    }, "image/jpeg", 0.9);
  }

  function stopTimer() {
    clearInterval(timer);
    timer = null;
    timerEl.hidden = true;
  }

  function startRecording() {
    if (!stream || !MP4) return;
    chunks = [];
    recorder = new MediaRecorder(stream, { mimeType: MP4 });
    recorder.ondataavailable = function (e) { if (e.data && e.data.size) chunks.push(e.data); };
    recorder.onstop = function () {
      var blob = new Blob(chunks, { type: "video/mp4" });
      recorder = null;
      stopTimer();
      if (blob.size) deliver(new File([blob], "webcam-" + stamp() + ".mp4", { type: "video/mp4" }));
    };
    recorder.start(1000);
    started = Date.now();
    timerEl.hidden = false;
    timerEl.textContent = "0:00";
    timer = setInterval(function () {
      var s = Math.floor((Date.now() - started) / 1000);
      timerEl.textContent = Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
      if (s >= VIDEO_SECONDS) stopRecording();
    }, 250);
    recBtn.replaceChildren();
    var i = el("i", "bi bi-stop-circle");
    i.setAttribute("aria-hidden", "true");
    recBtn.append(i, document.createTextNode(" " + t("หยุดอัด")));
    shotBtn.disabled = select.disabled = true;
  }

  function stopRecording() {
    if (recorder && recorder.state !== "inactive") recorder.stop();
  }

  function open(input) {
    if (!modal) build();
    target = input;
    recBtn.hidden = !wantsVideo(input);
    shotBtn.hidden = !wantsPhoto(input);
    recBtn.replaceChildren();
    var i = el("i", "bi bi-record-circle");
    i.setAttribute("aria-hidden", "true");
    recBtn.append(i, document.createTextNode(" " + t("เริ่มอัดวิดีโอ")));
    document.getElementById("webcam-title").textContent = wantsVideo(input) && !wantsPhoto(input)
      ? t("อัดวิดีโอจากกล้องของเครื่องนี้") : t("ถ่ายรูปจากกล้องของเครื่องนี้");
    bsModal.show();
    start(localStorage.getItem(KEY));
  }

  // คลิกช่องถ่ายรูป / วิดีโอ (หรือ label ของช่อง) → เปิดกล้องในหน้าเว็บแทนหน้าต่างเลือกไฟล์
  document.addEventListener("click", function (e) {
    var input = e.target;
    if (bypass || !input.matches || !input.matches("input[type=file][capture]")) return;
    e.preventDefault();
    open(input);
  }, true);
})();
