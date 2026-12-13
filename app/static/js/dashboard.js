/* Dashboard charts — SVG ล้วน ไม่ใช้ไลบรารีภายนอก (CSP: script-src 'self')
 * - line chart: เส้น 2px, เส้นโค้ง monotone, กริดจาง, ป้ายชื่อที่ปลายเส้น, crosshair + tooltip
 * - sparkline: เส้นเดียวต่อการ์ด
 */
(function () {
  "use strict";
  var NS = "http://www.w3.org/2000/svg";
  var css = getComputedStyle(document.documentElement);
  var COLORS = [css.getPropertyValue("--series-1").trim(), css.getPropertyValue("--series-2").trim()];
  var TONES = {
    violet: css.getPropertyValue("--tone-violet").trim(),
    blue: css.getPropertyValue("--tone-blue").trim(),
    orange: css.getPropertyValue("--tone-orange").trim(),
    teal: css.getPropertyValue("--tone-teal").trim(),
    red: css.getPropertyValue("--tone-red").trim()
  };

  function el(name, attrs, parent) {
    var node = document.createElementNS(NS, name);
    Object.keys(attrs || {}).forEach(function (k) { node.setAttribute(k, attrs[k]); });
    if (parent) { parent.appendChild(node); }
    return node;
  }

  // เส้นโค้งแบบ monotone (ไม่ overshoot ต่ำกว่า 0)
  function monotonePath(pts) {
    if (pts.length < 2) { return pts.length ? "M" + pts[0][0] + "," + pts[0][1] : ""; }
    var n = pts.length, dx = [], dy = [], m = [], t = [];
    for (var i = 0; i < n - 1; i++) {
      dx[i] = pts[i + 1][0] - pts[i][0];
      dy[i] = pts[i + 1][1] - pts[i][1];
      m[i] = dy[i] / dx[i];
    }
    t[0] = m[0]; t[n - 1] = m[n - 2];
    for (i = 1; i < n - 1; i++) { t[i] = m[i - 1] * m[i] <= 0 ? 0 : (m[i - 1] + m[i]) / 2; }
    for (i = 0; i < n - 1; i++) {
      if (m[i] === 0) { t[i] = 0; t[i + 1] = 0; continue; }
      var a = t[i] / m[i], b = t[i + 1] / m[i], s = a * a + b * b;
      if (s > 9) { var k = 3 / Math.sqrt(s); t[i] = k * a * m[i]; t[i + 1] = k * b * m[i]; }
    }
    var d = "M" + pts[0][0] + "," + pts[0][1];
    for (i = 0; i < n - 1; i++) {
      var h = dx[i] / 3;
      d += "C" + (pts[i][0] + h) + "," + (pts[i][1] + h * t[i]) + " " +
        (pts[i + 1][0] - h) + "," + (pts[i + 1][1] - h * t[i + 1]) + " " +
        pts[i + 1][0] + "," + pts[i + 1][1];
    }
    return d;
  }

  function niceMax(v) {
    if (v <= 4) { return 4; }
    var p = Math.pow(10, Math.floor(Math.log10(v)));
    var steps = [1, 2, 2.5, 5, 10];
    for (var i = 0; i < steps.length; i++) { if (steps[i] * p >= v) { return steps[i] * p; } }
    return 10 * p;
  }

  function lineChart(container, data) {
    container.innerHTML = "";
    var W = container.clientWidth, H = container.clientHeight;
    var pad = { l: 34, r: 64, t: 12, b: 26 };
    var iw = W - pad.l - pad.r, ih = H - pad.t - pad.b;
    var n = data.labels.length;
    var all = [];
    data.series.forEach(function (s) { all = all.concat(s.values); });
    var yMax = niceMax(Math.max.apply(null, all.concat([1])));
    var x = function (i) { return pad.l + (n === 1 ? iw / 2 : (i * iw) / (n - 1)); };
    var y = function (v) { return pad.t + ih - (v / yMax) * ih; };

    var svg = el("svg", { viewBox: "0 0 " + W + " " + H }, container);
    var grid = el("g", { "class": "grid" }, svg);
    var axis = el("g", { "class": "axis" }, svg);
    for (var g = 0; g <= 4; g++) {
      var gv = (yMax / 4) * g, gy = y(gv);
      el("line", { x1: pad.l, x2: W - pad.r, y1: gy, y2: gy }, grid);
      el("text", { x: pad.l - 8, y: gy + 4, "text-anchor": "end" }, axis).textContent = Math.round(gv);
    }
    var every = Math.ceil(n / 8);
    data.labels.forEach(function (lab, i) {
      if ((n - 1 - i) % every !== 0) { return; }   // นับจากวันล่าสุด กันป้ายซ้อนกัน
      el("text", { x: x(i), y: H - 6, "text-anchor": "middle" }, axis).textContent = lab;
    });

    var ends = [];
    data.series.forEach(function (s, si) {
      var pts = s.values.map(function (v, i) { return [x(i), y(v)]; });
      el("path", { d: monotonePath(pts), fill: "none", stroke: COLORS[si], "stroke-width": 2,
        "stroke-linecap": "round", "stroke-linejoin": "round" }, svg);
      ends.push({ y: pts[n - 1][1], name: s.name, value: s.values[n - 1], color: COLORS[si] });
    });
    // ป้ายชื่อปลายเส้น — กันซ้อนกัน
    ends.sort(function (a, b) { return a.y - b.y; });
    for (var e = 1; e < ends.length; e++) { if (ends[e].y - ends[e - 1].y < 14) { ends[e].y = ends[e - 1].y + 14; } }
    ends.forEach(function (it) {
      el("text", { "class": "end-label", x: x(n - 1) + 8, y: it.y + 4 }, svg).textContent = it.name + " " + it.value;
    });

    // crosshair + tooltip
    var cross = el("line", { y1: pad.t, y2: pad.t + ih, stroke: "#9aa0bd", "stroke-dasharray": "3 3", visibility: "hidden" }, svg);
    var dots = data.series.map(function (s, si) {
      return el("circle", { r: 4.5, fill: COLORS[si], stroke: "#fff", "stroke-width": 2, visibility: "hidden" }, svg);
    });
    var tip = document.createElement("div");
    tip.className = "chart-tooltip"; tip.hidden = true;
    container.appendChild(tip);
    var hit = el("rect", { x: pad.l, y: 0, width: iw, height: H, fill: "transparent" }, svg);

    function show(evt) {
      var rect = svg.getBoundingClientRect();
      var px = ((evt.touches ? evt.touches[0].clientX : evt.clientX) - rect.left) * (W / rect.width);
      var i = Math.max(0, Math.min(n - 1, Math.round(((px - pad.l) / iw) * (n - 1))));
      var cx = x(i);
      cross.setAttribute("x1", cx); cross.setAttribute("x2", cx); cross.setAttribute("visibility", "visible");
      data.series.forEach(function (s, si) {
        dots[si].setAttribute("cx", cx); dots[si].setAttribute("cy", y(s.values[i]));
        dots[si].setAttribute("visibility", "visible");
      });
      tip.textContent = "";
      var head = document.createElement("div"); head.className = "fw-semibold mb-1";
      head.textContent = data.full_labels[i]; tip.appendChild(head);
      data.series.forEach(function (s, si) {
        var row = document.createElement("div");
        var sw = document.createElement("span"); sw.className = "legend-swatch swatch-" + (si + 1);
        row.appendChild(sw); row.appendChild(document.createTextNode(s.name + ": " + s.values[i]));
        tip.appendChild(row);
      });
      tip.hidden = false;
      var topY = Math.min.apply(null, data.series.map(function (s) { return y(s.values[i]); }));
      tip.style.left = (cx / W) * rect.width + "px";
      tip.style.top = (topY / H) * rect.height - 6 + "px";
    }
    function hide() {
      tip.hidden = true; cross.setAttribute("visibility", "hidden");
      dots.forEach(function (d) { d.setAttribute("visibility", "hidden"); });
    }
    hit.addEventListener("mousemove", show);
    hit.addEventListener("touchstart", show, { passive: true });
    hit.addEventListener("touchmove", show, { passive: true });
    hit.addEventListener("mouseleave", hide);
  }

  function sparkline(svg) {
    var vals = svg.getAttribute("data-sparkline").split(",").map(Number);
    var color = TONES[svg.getAttribute("data-tone")] || COLORS[0];
    var W = 96, H = 40, max = Math.max.apply(null, vals.concat([1]));
    svg.setAttribute("viewBox", "0 0 " + W + " " + H);
    var pts = vals.map(function (v, i) { return [2 + (i * (W - 4)) / Math.max(vals.length - 1, 1), H - 4 - (v / max) * (H - 8)]; });
    el("path", { d: monotonePath(pts), fill: "none", stroke: color, "stroke-width": 2, "stroke-linecap": "round" }, svg);
    var last = pts[pts.length - 1];
    el("circle", { cx: last[0], cy: last[1], r: 3, fill: color }, svg);
  }

  document.querySelectorAll("svg[data-sparkline]").forEach(sparkline);
  document.querySelectorAll(".role-bar > span[data-width]").forEach(function (b) {
    requestAnimationFrame(function () { b.style.width = b.getAttribute("data-width") + "%"; });
  });

  // กราฟเส้น: <div data-line-chart="id-ของ-script-json">
  document.querySelectorAll("[data-line-chart]").forEach(function (chartEl) {
    var dataEl = document.getElementById(chartEl.getAttribute("data-line-chart"));
    if (!dataEl) return;
    var data = JSON.parse(dataEl.textContent);
    // วาดใหม่ทุกครั้งที่ความกว้างของกรอบเปลี่ยน (หน้าต่าง, เมนู, แถบเลื่อน)
    var lastWidth = 0;
    new ResizeObserver(function () {
      if (chartEl.clientWidth && chartEl.clientWidth !== lastWidth) {
        lastWidth = chartEl.clientWidth;
        lineChart(chartEl, data);
      }
    }).observe(chartEl);
  });
})();
