/* Photo viewer: anything with data-zoom opens its photo full screen.
   Zoom: buttons, mouse wheel, pinch, double-click, + and - keys. Move: drag or arrow keys.
   Rotate: quarter-turn buttons (R key) and a tilt slider. Close: X or Esc. Only the view changes, never the saved photo. */
(function () {
  const MIN = 0.25, MAX = 12, STEP = 1.4;
  const I = (d) => `<svg viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;
  let dlg, stage, img, label, msg, opener, slider, angle;
  let s = 1, x = 0, y = 0;            // zoom (1 = whole upright photo fits the screen) and offset from the centre
  let whole = true;                   // showing the whole photo: keep it fitted when the screen or rotation changes
  let turns = 0, tilt = 0;            // quarter turns and fine angle, in degrees clockwise
  const pts = new Map();              // fingers / mouse buttons currently down
  let last = null, moved = false;

  function build() {
    dlg = document.createElement("dialog");
    dlg.className = "pv"; dlg.setAttribute("aria-label", "Photo viewer");
    dlg.innerHTML = `
      <div class="pv-stage"><img alt="" draggable="false"><p class="pv-msg" role="status"></p></div>
      <button type="button" class="pv-btn pv-close" data-pv="close" aria-label="Close photo" title="Close (Esc)">${I('<path d="M18 6L6 18M6 6l12 12"/>')}</button>
      <div class="pv-bar" role="group" aria-label="Zoom">
        <button type="button" class="pv-btn" data-pv="out" aria-label="Zoom out" title="Zoom out (-)">${I('<path d="M5 12h14"/>')}</button>
        <output class="pv-pct" aria-live="polite">100%</output>
        <button type="button" class="pv-btn" data-pv="in" aria-label="Zoom in" title="Zoom in (+)">${I('<path d="M12 5v14M5 12h14"/>')}</button>
        <button type="button" class="pv-btn pv-text" data-pv="fit" title="Show the whole photo (0)">Fit</button>
        <span class="pv-break"></span>
        <button type="button" class="pv-btn" data-pv="left" aria-label="Rotate left" title="Rotate left (Shift+R)">${I('<path d="M1 4v6h6"/><path d="M3.5 15a9 9 0 1 0 2.1-9.4L1 10"/>')}</button>
        <input type="range" class="pv-tilt" min="-45" max="45" step="1" value="0" aria-label="Tilt the photo" title="Tilt: drag to straighten the chip">
        <button type="button" class="pv-btn" data-pv="right" aria-label="Rotate right" title="Rotate right (R)">${I('<path d="M23 4v6h-6"/><path d="M20.5 15a9 9 0 1 1-2.1-9.4L23 10"/>')}</button>
        <output class="pv-deg">0°</output>
        <button type="button" class="pv-btn pv-text" data-pv="reset" title="Undo zoom, rotation and movement">Reset</button>
      </div>`;
    document.body.appendChild(dlg);
    stage = dlg.querySelector(".pv-stage"); img = dlg.querySelector("img");
    label = dlg.querySelector(".pv-pct"); msg = dlg.querySelector(".pv-msg");
    slider = dlg.querySelector(".pv-tilt"); angle = dlg.querySelector(".pv-deg");
    slider.addEventListener("input", () => rotate(turns, +slider.value));

    img.addEventListener("load", () => { msg.textContent = ""; img.style.visibility = ""; size(); reset(); });
    img.addEventListener("error", () => { msg.textContent = "The photo could not be loaded."; });
    dlg.addEventListener("close", () => {
      if (dlg.open) return;  // already opened again with another photo
      document.documentElement.style.overflow = ""; pts.clear(); last = null;
      img.removeAttribute("src");
      if (opener && opener.isConnected) opener.focus({ preventScroll: true });
    });
    dlg.addEventListener("click", (e) => {
      const b = e.target.closest("[data-pv]"); if (!b) return;
      ({ close: () => dlg.close(), in: () => zoom(s * STEP), out: () => zoom(s / STEP), fit, reset,
        left: () => rotate(turns - 1, tilt), right: () => rotate(turns + 1, tilt) })[b.dataset.pv]();
    });
    dlg.addEventListener("keydown", (e) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.target === slider && e.key.startsWith("Arrow")) return;   // arrows move the slider
      const k = { r: () => rotate(turns + 1, tilt), R: () => rotate(turns - 1, tilt), "+": () => zoom(s * STEP), "=": () => zoom(s * STEP), "-": () => zoom(s / STEP), "0": fit,
        ArrowLeft: () => pan(80, 0), ArrowRight: () => pan(-80, 0), ArrowUp: () => pan(0, 80), ArrowDown: () => pan(0, -80) }[e.key];
      if (k) { e.preventDefault(); e.stopPropagation(); k(); }
    });
    stage.addEventListener("wheel", (e) => {
      e.preventDefault();
      const d = Math.max(-120, Math.min(120, e.deltaMode ? e.deltaY * 30 : e.deltaY));
      zoom(s * Math.exp(-d * 0.0022), e.clientX, e.clientY);
    }, { passive: false });
    stage.addEventListener("dblclick", (e) => { s > fitScale() * 1.01 ? fit() : zoom(3, e.clientX, e.clientY); });

    stage.addEventListener("pointerdown", (e) => {
      if (e.pointerType === "mouse" && e.button !== 0) return;
      if (!pts.size) moved = false;
      pts.set(e.pointerId, [e.clientX, e.clientY]); stage.setPointerCapture(e.pointerId); last = grip();
      stage.classList.add("drag");
    });
    stage.addEventListener("pointermove", (e) => {
      if (!pts.has(e.pointerId)) return;
      pts.set(e.pointerId, [e.clientX, e.clientY]);
      const g = grip();
      if (Math.abs(g.x - last.x) + Math.abs(g.y - last.y) > 3) moved = true;
      if (moved) whole = false;
      x += g.x - last.x; y += g.y - last.y;
      if (g.d && last.d) { moved = true; zoom(s * g.d / last.d, g.x, g.y); } else draw();
      last = g;
    });
    const up = (e) => { pts.delete(e.pointerId); last = pts.size ? grip() : null; if (!pts.size) stage.classList.remove("drag"); };
    stage.addEventListener("pointerup", up); stage.addEventListener("pointercancel", up);
    // a plain click on the dark area beside the photo closes the viewer
    stage.addEventListener("click", (e) => {
      const r = img.getBoundingClientRect();
      if (!moved && (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom)) dlg.close();
    });
    window.addEventListener("resize", () => { if (dlg.open) { size(); whole ? fit() : draw(); } });
  }

  // middle point of the fingers and the distance between the first two
  function grip() {
    const p = [...pts.values()];
    const cx = p.reduce((a, q) => a + q[0], 0) / p.length, cy = p.reduce((a, q) => a + q[1], 0) / p.length;
    return { x: cx, y: cy, d: p.length > 1 ? Math.hypot(p[0][0] - p[1][0], p[0][1] - p[1][1]) : 0 };
  }
  // 100% = the largest size at which the whole upright photo fits the screen
  function size() {
    if (!img.naturalWidth) return;
    const k = Math.min(stage.clientWidth / img.naturalWidth, stage.clientHeight / img.naturalHeight);
    img.style.width = img.naturalWidth * k + "px"; img.style.height = img.naturalHeight * k + "px";
  }
  // width and height the photo covers on screen at zoom 1, with the current rotation
  function box() {
    const a = (turns * 90 + tilt) * Math.PI / 180, c = Math.abs(Math.cos(a)), n = Math.abs(Math.sin(a));
    return [img.offsetWidth * c + img.offsetHeight * n, img.offsetWidth * n + img.offsetHeight * c];
  }
  function fitScale() {
    const [w, h] = box();
    return w && h ? Math.min(stage.clientWidth / w, stage.clientHeight / h) : 1;
  }
  function draw() {
    // the photo can be moved freely at any zoom, but part of it always stays near the middle (or whole on screen when small)
    const [w, h] = box();
    const mx = Math.max(w * s / 2, (stage.clientWidth - w * s) / 2), my = Math.max(h * s / 2, (stage.clientHeight - h * s) / 2);
    x = Math.max(-mx, Math.min(mx, x)); y = Math.max(-my, Math.min(my, y));
    img.style.transform = `translate(${x}px, ${y}px) rotate(${turns * 90 + tilt}deg) scale(${s})`;
    label.textContent = Math.round(s * 100) + "%";
    angle.textContent = (((turns * 90 + tilt) % 360) + 360) % 360 + "°";
    slider.value = tilt;
    dlg.querySelector('[data-pv="out"]').disabled = s <= MIN; dlg.querySelector('[data-pv="in"]').disabled = s >= MAX;
  }
  function zoom(to, px, py) {
    const r = stage.getBoundingClientRect(), f = fitScale();
    const ox = (px === undefined ? r.left + r.width / 2 : px) - r.left - r.width / 2, oy = (py === undefined ? r.top + r.height / 2 : py) - r.top - r.height / 2;
    to = Math.max(MIN, Math.min(MAX, to));
    if (Math.abs(to / f - 1) < 0.02) to = f;
    if (to < s && to <= f) { x = y = 0; }                       // zoomed out to the whole photo: back to the centre
    else { x = ox - (ox - x) * to / s; y = oy - (oy - y) * to / s; }   // keep the point under the cursor in place
    s = to; whole = s === f && !x && !y; draw();
  }
  function rotate(q, t) {
    const d = ((q - turns) * 90 + (t - tilt)) * Math.PI / 180, c = Math.cos(d), n = Math.sin(d);
    [x, y] = [x * c - y * n, x * n + y * c];                    // turn around the middle of the screen
    turns = q; tilt = t;
    whole ? fit() : draw();
  }
  function pan(dx, dy) { whole = false; x += dx; y += dy; draw(); }
  function fit() { whole = true; s = fitScale(); x = y = 0; draw(); }
  function reset() { turns = tilt = 0; fit(); }

  function open(src, alt, from) {
    if (!dlg) build();
    opener = from; img.alt = alt || "Photo"; img.style.visibility = "hidden"; msg.textContent = "Loading photo…";
    s = 1; x = y = turns = tilt = 0;
    document.documentElement.style.overflow = "hidden";
    dlg.showModal(); img.src = src; draw();
  }

  document.addEventListener("click", (e) => {
    const t = e.target.closest("[data-zoom]");
    if (!t || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey) return;   // Ctrl+click still opens a new tab
    const pic = t.querySelector("img"), src = t.dataset.zoom || (pic && pic.src);
    if (!src) return;
    e.preventDefault();
    open(src, pic && pic.alt, t);
  });
})();
