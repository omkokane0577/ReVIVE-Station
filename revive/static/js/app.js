/* ReVIVE shared front-end: themes, sidebar, search shortcut, count-up, health rings, pin map, sheet, toast. */
(() => {
  const d = document.documentElement;
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const store = {
    get: (k) => { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set: (k, v) => { try { v == null || v === "" ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch (e) {} },
  };
  const reduced = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  const esc = (t) => String(t == null ? "" : t).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  window.reviveEsc = esc;

  /* ---------------- appearance: clicking previews, OK saves, Cancel / closing the menu goes back */
  const KEYS = { theme: "revive_theme", accent: "revive_accent", density: "revive_density" };
  const current = () => ({ theme: d.dataset.theme || "light", accent: d.dataset.accent || "", density: d.dataset.density || "comfortable" });
  const same = (a, b) => a.theme === b.theme && a.accent === b.accent && a.density === b.density;
  let saved = current();
  let pending = null;  // a preview that has not been saved yet
  function paint(v) {
    d.dataset.theme = v.theme;
    if (v.accent) d.dataset.accent = v.accent; else delete d.dataset.accent;
    if (v.density === "compact") d.dataset.density = "compact"; else delete d.dataset.density;
  }
  function syncAppearance() {
    const v = current();
    $$("[data-theme-set]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.themeSet === v.theme)));
    $$("[data-accent-set]").forEach((b) => b.setAttribute("aria-pressed", String((b.dataset.accentSet || "") === v.accent)));
    $$("[data-density-set]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.densitySet === v.density)));
    const dirty = !!pending;
    $$("[data-appearance]").forEach((b) => { b.disabled = !dirty; });
    const note = $("#appearanceNote");
    if (note) {
      note.textContent = dirty ? "Preview: press OK to keep it, or Cancel." : "Pick a look to preview it.";
      note.classList.toggle("on", dirty);
    }
    const tc = $('meta[name="theme-color"]');
    if (tc) tc.content = getComputedStyle(d).getPropertyValue("--accent").trim() || "#3B21C9";
  }
  function changed() { syncAppearance(); window.dispatchEvent(new CustomEvent("revive:theme")); }
  function preview(part) {
    const next = Object.assign(current(), part);
    paint(next);
    pending = same(next, saved) ? null : next;
    changed();
  }
  function apply() {
    if (!pending) return;
    saved = pending; pending = null;
    store.set(KEYS.theme, saved.theme);
    store.set(KEYS.accent, saved.accent);
    store.set(KEYS.density, saved.density === "compact" ? "compact" : "");
    changed();
    const pop = $("#themePop"); if (pop) pop.open = false;
    toast("Appearance saved");
  }
  function cancel() {
    if (!pending) return;
    pending = null; paint(saved); changed();
  }
  window.reviveAppearance = { apply, cancel };
  document.addEventListener("click", (e) => {
    const t = e.target.closest("[data-theme-set]");
    if (t) preview({ theme: t.dataset.themeSet });
    const a = e.target.closest("[data-accent-set]");
    if (a) preview({ accent: a.dataset.accentSet || "" });
    const n = e.target.closest("[data-density-set]");
    if (n) preview({ density: n.dataset.densitySet });
    const act = e.target.closest("[data-appearance]");
    if (act) {
      if (act.dataset.appearance === "apply") apply();
      else { cancel(); const pop = $("#themePop"); if (pop) pop.open = false; }
    }
    // quick light/dark button (phone page): saves at once
    const q = e.target.closest("[data-theme-toggle]");
    if (q) {
      pending = null;
      saved = Object.assign(current(), { theme: ["dark", "midnight"].includes(d.dataset.theme) ? "light" : "dark" });
      paint(saved); store.set(KEYS.theme, saved.theme); changed();
    }
    // close popovers when clicking outside them
    $$("details.pop[open]").forEach((p) => { if (!p.contains(e.target)) p.open = false; });
  });
  // closing the menu without OK throws the preview away
  const themePop = $("#themePop");
  if (themePop) themePop.addEventListener("toggle", () => { if (!themePop.open) cancel(); });
  document.addEventListener("keydown", (e) => {
    if (!themePop || !themePop.open) return;
    if (e.key === "Escape") { cancel(); themePop.open = false; }
    else if (e.key === "Enter" && pending && !e.target.closest("input, textarea")) { e.preventDefault(); apply(); }
  });
  syncAppearance();
  // follow the computer's light/dark setting only until a theme has been saved here
  if (window.matchMedia) {
    const mq = matchMedia("(prefers-color-scheme: dark)");
    if (mq.addEventListener) mq.addEventListener("change", (m) => {
      if (store.get(KEYS.theme) || pending) return;
      saved = Object.assign(current(), { theme: m.matches ? "dark" : "light" }); paint(saved); changed();
    });
  }

  /* ---------------- sidebar collapse */
  const col = $("#btnCollapse");
  if (col) col.addEventListener("click", () => {
    const on = d.dataset.collapsed !== "1";
    on ? (d.dataset.collapsed = "1") : d.removeAttribute("data-collapsed");
    store.set("revive_collapsed", on ? "1" : "");
    col.setAttribute("aria-label", on ? "Expand sidebar" : "Collapse sidebar");
  });

  /* ---------------- operator name in the top bar */
  const op = (store.get("revive_operator") || "").trim();
  if ($("#opName") && op && !$("#opName").dataset.fixed) {
    $("#opName").textContent = op;
    $("#avatar").textContent = op.split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase();
  }
  window.reviveOperator = op;

  /* ---------------- keyboard: "/" focuses search, Escape closes things */
  document.addEventListener("keydown", (e) => {
    const typing = /INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName || "");
    if (e.key === "/" && !typing && $("#globalSearch")) { e.preventDefault(); $("#globalSearch").focus(); }
    if (e.key === "Escape") { $$("details.pop[open]").forEach((p) => p.removeAttribute("open")); closeSheet(); }
  });

  /* ---------------- station connection check */
  const chk = $("#btnCheckConn");
  if (chk) chk.addEventListener("click", async () => {
    const st = $("#stationState"), led = $("#stationLed");
    st.textContent = "Checking…";
    try {
      const r = await fetch("/api/station/ping", { method: "POST" });
      const j = await r.json();
      st.textContent = j.ok ? "Connected" : "Not connected";
      led.className = "led " + (j.ok ? "on" : "off");
      toast(j.ok ? "Controller replied: " + j.reply : "No controller: " + j.reply);
    } catch (e) { st.textContent = "Check failed"; led.className = "led off"; }
  });

  /* ---------------- toast + bottom sheet */
  let tt;
  function toast(msg) {
    const t = $("#toast"); if (!t) return;
    t.textContent = msg; t.classList.add("show"); clearTimeout(tt); tt = setTimeout(() => t.classList.remove("show"), 2600);
  }
  function openSheet(html, title) {
    const sh = $("#sheet"); if (!sh) return;
    $("#sheetBody").innerHTML = (title ? `<h2 id="sheetTitle" style="margin-bottom:10px">${esc(title)}</h2>` : "") + html;
    sh.classList.add("show"); $("#scrim").classList.add("show");
  }
  function closeSheet() { $("#sheet")?.classList.remove("show"); $("#scrim")?.classList.remove("show"); }
  $("#scrim")?.addEventListener("click", closeSheet);
  window.revive = { toast, openSheet, closeSheet, store };

  /* ---------------- count-up numbers */
  function countUp(el) {
    const target = parseFloat(el.dataset.count); if (isNaN(target)) return;
    const dec = (el.dataset.count.split(".")[1] || "").length;
    if (reduced) { el.textContent = target.toFixed(dec); return; }
    const t0 = performance.now(), dur = 700;
    const step = (t) => { const k = Math.min(1, (t - t0) / dur), v = target * (1 - Math.pow(1 - k, 3)); el.textContent = v.toFixed(dec); if (k < 1) requestAnimationFrame(step); };
    requestAnimationFrame(step);
  }
  $$("[data-count]").forEach(countUp);

  /* ---------------- rings: animate 0 -> value (600 ms ease-out) */
  function animateRings(root = document) {
    $$(".ring .val[data-off]", root).forEach((c) => {
      if (reduced) return;
      const off = c.dataset.off, C = c.getAttribute("stroke-dasharray");
      c.style.transition = "none"; c.style.strokeDashoffset = C;
      requestAnimationFrame(() => requestAnimationFrame(() => { c.style.transition = ""; c.style.strokeDashoffset = off; }));
    });
    $$(".ring .seg[data-len]", root).forEach((c) => {
      if (reduced) return;
      const len = c.dataset.len, C = c.dataset.c;
      c.style.transition = "none"; c.style.strokeDasharray = `0 ${C}`;
      requestAnimationFrame(() => requestAnimationFrame(() => { c.style.transition = ""; c.style.strokeDasharray = `${len} ${C}`; }));
    });
  }
  window.reviveAnimateRings = animateRings;
  animateRings();

  /* ---------------- ring detail panel (dialog on desktop, bottom sheet look on phones) */
  const rd = $("#ringsData");
  if (rd) {
    const data = JSON.parse(rd.textContent);
    const dlg = $("#ringDlg");
    const ST = { PASS: "pass", FAIL: "fail", ERROR: "unable", NOT_RUN: "none" };
    const STT = { PASS: "PASS", FAIL: "FAIL", ERROR: "NO RESPONSE", NOT_RUN: "NO DATA" };
    $$("[data-ring]").forEach((b) => b.addEventListener("click", () => {
      const r = data.rings.find((x) => x.key === b.dataset.ring); if (!r || !dlg) return;
      $("#ringDlgTitle").textContent = r.label;
      $("#ringDlgSub").textContent = `${data.record_id} · tested on ${data.tested} · ${data.time} · ${r.breakdown}`;
      $("#ringDlgBody").innerHTML = r.details.length ? r.details.map((x) =>
        `<tr><td>${esc(x.name)}</td><td class="mono">${esc(x.value)}</td><td class="muted">${esc(x.limit)}</td><td><span class="st ${ST[x.status] || "none"}">${STT[x.status] || esc(x.status)}</span></td></tr>`).join("")
        : `<tr><td colspan="4" class="muted">No data for this ring on this record.</td></tr>`;
      dlg.showModal ? dlg.showModal() : dlg.setAttribute("open", "");
    }));
    dlg?.addEventListener("click", (e) => { if (e.target === dlg || e.target.closest("[data-close]")) dlg.close(); });
  }

  /* ---------------- pin map: hover tooltip, tap opens bottom sheet on touch screens */
  const STATE = { ok: "OK", fault: "Fault", partial: "One or more GPIO pins failed", err: "No response", untested: "Not tested", power: "Power / ground" };
  $$(".pinmap").forEach((pm) => {
    const tip = $(".pintip", pm);
    const html = (p) => `<b>Pin ${esc(p.dataset.n)} · ${esc(p.dataset.name)}</b><br><span class="muted">${esc(p.dataset.fn)}</span><br>${esc(STATE[p.dataset.state] || p.dataset.state)} – ${esc(p.dataset.val)}`;
    const show = (p) => {
      const box = pm.getBoundingClientRect(), r = p.getBoundingClientRect();
      tip.innerHTML = html(p);
      let x = r.left - box.left + r.width / 2 - 110, y = r.top - box.top - 12 - 70;
      x = Math.max(0, Math.min(box.width - 230, x)); if (y < 0) y = r.bottom - box.top + 10;
      tip.style.left = x + "px"; tip.style.top = y + "px"; tip.classList.add("show");
    };
    const hide = () => tip.classList.remove("show");
    $$(".pin", pm).forEach((p) => {
      p.addEventListener("mouseenter", () => show(p));
      p.addEventListener("mouseleave", hide);
      p.addEventListener("focus", () => show(p));
      p.addEventListener("blur", hide);
      const tap = (e) => {
        if (!window.matchMedia("(hover: none)").matches && e.type === "click") return;
        e.preventDefault(); hide();
        $$(".pin.sel", pm).forEach((x) => x.classList.remove("sel")); p.classList.add("sel");
        openSheet(`<dl class="details"><dt>Function</dt><dd>${esc(p.dataset.fn)}</dd><dt>Result</dt><dd>${esc(STATE[p.dataset.state] || p.dataset.state)}</dd><dt>Measured</dt><dd>${esc(p.dataset.val)}</dd></dl>
          <button class="btn" style="width:100%;margin-top:14px" type="button" onclick="revive.closeSheet()">Close</button>`, `Pin ${p.dataset.n} · ${p.dataset.name}`);
      };
      p.addEventListener("click", tap);
      p.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); show(p); } });
    });
  });

  /* ---------------- client-side filter + pagination for tables marked data-paginate */
  $$("[data-paginate]").forEach((wrap) => {
    const per = parseInt(wrap.dataset.paginate, 10) || 6;
    const rows = $$("tbody tr[data-search]", wrap);
    const info = $(".pinfo", wrap), pages = $(".pages", wrap), q = $("input[data-filter]", wrap);
    let page = 1;
    function render() {
      const term = (q?.value || "").trim().toLowerCase();
      const vis = rows.filter((r) => !term || r.dataset.search.includes(term));
      const n = Math.max(1, Math.ceil(vis.length / per)); page = Math.min(page, n);
      rows.forEach((r) => (r.hidden = true));
      vis.slice((page - 1) * per, page * per).forEach((r) => (r.hidden = false));
      if (info) info.textContent = vis.length ? `Showing ${(page - 1) * per + 1}–${Math.min(page * per, vis.length)} of ${vis.length}` : "No matching records";
      if (pages) {
        pages.innerHTML = "";
        for (let i = 1; i <= n; i++) {
          const b = document.createElement(i === page ? "span" : "a");
          b.textContent = i; if (i === page) b.className = "on"; else { b.href = "#"; b.addEventListener("click", (e) => { e.preventDefault(); page = i; render(); }); }
          pages.appendChild(b);
        }
      }
    }
    q?.addEventListener("input", () => { page = 1; render(); });
    render();
  });

  /* ---------------- greeting by time of day */
  const g = $("[data-greet]");
  if (g) {
    const h = new Date().getHours();
    const who = g.dataset.greet || op || "";
    g.textContent = `${h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening"}${who ? ", " + who.split(" ")[0] : ""}!`;
  }

  /* ---------------- share helper */
  window.reviveShare = async (url, title) => {
    try {
      if (navigator.share) { await navigator.share({ title, url }); return; }
      await navigator.clipboard.writeText(url); toast("Link copied");
    } catch (e) { if (e && e.name !== "AbortError") toast(url); }
  };
})();

/* ---------------- instant feedback: a loading bar on every page change, spinners on submitted forms */
(function () {
  const bar = document.createElement("div");
  bar.id = "loadbar"; bar.setAttribute("aria-hidden", "true");
  document.body.appendChild(bar);
  const start = () => { bar.classList.remove("on"); void bar.offsetWidth; bar.classList.add("on"); };
  const stop = () => bar.classList.remove("on");
  window.reviveLoading = { start, stop };

  document.addEventListener("click", (e) => {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    // a table row opens its record when you click anywhere on it
    const row = e.target.closest("tr[data-href]");
    if (row && !e.target.closest("a, button, input, select, label")) { start(); location.href = row.dataset.href; return; }
    const a = e.target.closest("a[href]");
    if (!a || a.target === "_blank" || a.hasAttribute("download")) return;
    const href = a.getAttribute("href");
    if (!href || href.startsWith("#") || href.startsWith("javascript:")) return;
    const u = new URL(a.href, location.href);
    if (u.origin !== location.origin || /\.(csv|png|json|svg)$/.test(u.pathname)) return;
    if (u.pathname === location.pathname && u.search === location.search && u.hash) return;
    start();
  });

  document.addEventListener("submit", (e) => {
    const f = e.target;
    if (e.defaultPrevented || f.method.toLowerCase() === "get" && f.getAttribute("role") === "search" && !f.q?.value) return;
    start();
    const b = e.submitter || f.querySelector("button[type=submit], button:not([type])");
    if (b && f.method.toLowerCase() === "post") { b.classList.add("busy"); b.setAttribute("aria-busy", "true"); setTimeout(() => { b.disabled = true; }, 0); }
  });

  // coming back with the browser's Back button: clear the bar and spinners
  window.addEventListener("pageshow", () => {
    stop();
    document.querySelectorAll(".btn.busy").forEach((b) => { b.classList.remove("busy"); b.disabled = false; b.removeAttribute("aria-busy"); });
  });
})();
