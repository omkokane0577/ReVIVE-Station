/* Dashboard and analytics charts (Chart.js bundled locally). Colours come from the active theme's CSS variables. */
(() => {
  if (!window.Chart) return;
  const $ = (s) => document.querySelector(s);
  const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const alpha = (hex, a) => {
    const h = hex.replace("#", ""); if (h.length !== 6) return hex;
    return `rgba(${parseInt(h.slice(0, 2), 16)},${parseInt(h.slice(2, 4), 16)},${parseInt(h.slice(4, 6), 16)},${a})`;
  };
  const reduced = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  const charts = [];
  const done = (canvas) => canvas.parentElement.classList.add("loaded");
  const fmtDay = (iso) => { const d = new Date(iso + "T00:00:00"); return d.toLocaleDateString(undefined, { day: "numeric", month: "short" }); };

  function base() {
    Chart.defaults.font.family = css("--font") || "Inter, system-ui, sans-serif";
    Chart.defaults.color = css("--muted");
    Chart.defaults.borderColor = css("--chart-grid");
    Chart.defaults.animation = reduced ? false : { duration: 450, easing: "easeOutCubic" };
  }
  const tooltip = () => ({
    backgroundColor: css("--surface"), titleColor: css("--ink"), bodyColor: css("--ink-2"), borderColor: css("--line"),
    borderWidth: 1, padding: 10, cornerRadius: 10, boxPadding: 4, usePointStyle: true,
  });

  /* ---------------- dashboard */
  const dd = $("#dashData") ? JSON.parse($("#dashData").textContent) : null;
  let range = 30;
  const hidden = [false, false, false];

  function area() {
    const cv = $("#areaChart"); if (!cv || !dd) return;
    const s = dd.series.slice(-range);
    const c = [css("--pass"), css("--fail"), css("--unable")];
    const ctx = cv.getContext("2d");
    const grad = (col) => { const g = ctx.createLinearGradient(0, 0, 0, cv.clientHeight || 280); g.addColorStop(0, alpha(col, .28)); g.addColorStop(1, alpha(col, 0)); return g; };
    const ds = [["Pass", "pass"], ["Fail", "fail"], ["Unable", "unable"]].map(([label, k], i) => ({
      label, data: s.map((x) => x[k]), borderColor: c[i], backgroundColor: grad(c[i]), fill: true, tension: .4,
      borderWidth: 2.2, pointRadius: 0, pointHoverRadius: 5, pointBackgroundColor: c[i], hidden: hidden[i],
    }));
    charts.push(new Chart(cv, {
      type: "line", data: { labels: s.map((x) => fmtDay(x.date)), datasets: ds },
      options: {
        responsive: true, maintainAspectRatio: false, interaction: { mode: "index", intersect: false },
        plugins: { legend: { display: false }, tooltip: tooltip() },
        scales: { x: { grid: { display: false }, ticks: { maxTicksLimit: 8 } },
                  y: { beginAtZero: true, ticks: { precision: 0 }, border: { display: false } } },
      },
    }));
    done(cv);
  }

  function gauge() {
    const cv = $("#gauge"); if (!cv || !dd) return;
    const tot = dd.pass + dd.fail + dd.unable;
    charts.push(new Chart(cv, {
      type: "doughnut",
      data: { labels: ["Pass", "Fail", "Unable to test"],
              datasets: [{ data: tot ? [dd.pass, dd.fail, dd.unable] : [1], borderWidth: 0, borderRadius: 6, spacing: 2,
                           backgroundColor: tot ? [css("--pass"), css("--fail"), css("--unable")] : [css("--surface-3")] }] },
      options: { responsive: true, maintainAspectRatio: false, rotation: -90, circumference: 180, cutout: "74%",
                 plugins: { legend: { display: false }, tooltip: tot ? tooltip() : { enabled: false } } },
    }));
    done(cv);
  }

  /* multi-segment "Station yield" ring, plain SVG so it matches the record rings */
  function yieldRing(days) {
    const box = $("#yieldBox"); if (!box || !dd) return;
    const s = dd.series.slice(-days);
    const n = { pass: 0, fail: 0, unable: 0 };
    s.forEach((x) => { n.pass += x.pass; n.fail += x.fail; n.unable += x.unable; });
    const tot = n.pass + n.fail + n.unable, C = 263.89;
    let start = 0, segs = "";
    if (tot) {
      [["pass", "--pass"], ["fail", "--fail"], ["unable", "--unable"]].forEach(([k, v]) => {
        const len = C * n[k] / tot; if (!len) return;
        segs += `<circle class="seg" cx="50" cy="50" r="42" stroke="var(${v})" data-len="${len.toFixed(2)}" data-c="${C}" style="stroke-dasharray:${len.toFixed(2)} ${C};stroke-dashoffset:${(-start).toFixed(2)}"/>`;
        start += len;
      });
    }
    const pct = tot ? Math.round(100 * n.pass / tot) : null;
    const lbl = tot ? `${pct}% pass over the last ${days} days: ${n.pass} pass, ${n.fail} fail, ${n.unable} unable to test` : `No records in the last ${days} days`;
    box.innerHTML = `
      <div class="ring big ${tot ? "" : "nodata"}" role="img" tabindex="0" aria-label="${lbl}">
        <span class="face"><svg viewBox="0 0 100 100" aria-hidden="true"><circle class="track" cx="50" cy="50" r="42" ${tot ? 'style="stroke:var(--surface-3);stroke-opacity:1"' : ""}/>${segs}</svg>
        <span class="center"><b>${tot ? pct + "%" : "No data"}</b>${tot ? "<small>pass</small>" : ""}</span></span>
        <span class="rb">${tot} record${tot === 1 ? "" : "s"} · last ${days} days</span>
      </div>
      <div class="ringlegend">
        <span><span><i style="background:var(--pass)"></i>Pass</span><b>${n.pass}</b></span>
        <span><span><i style="background:var(--fail)"></i>Fail</span><b>${n.fail}</b></span>
        <span><span><i style="background:var(--unable)"></i>Unable to test</span><b>${n.unable}</b></span>
      </div>`;
    window.reviveAnimateRings && window.reviveAnimateRings(box);
  }
  let ydays = 7;
  document.querySelectorAll("#yieldRange [data-days]").forEach((b) => b.addEventListener("click", () => {
    ydays = +b.dataset.days;
    document.querySelectorAll("#yieldRange [data-days]").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
    yieldRing(ydays);
  }));
  $("#rangeSel")?.addEventListener("change", (e) => { range = +e.target.value; redraw(); });
  document.querySelectorAll("#seriesToggle [data-series]").forEach((b) => b.addEventListener("click", () => {
    const i = +b.dataset.series; hidden[i] = !hidden[i]; b.setAttribute("aria-pressed", String(!hidden[i])); redraw();
  }));

  /* ---------------- analytics page */
  const ad = $("#anaData") ? JSON.parse($("#anaData").textContent) : null;
  function analytics() {
    if (!ad) return;
    const weeks = [];
    ad.series.forEach((x, i) => {
      const w = Math.floor(i / 7); weeks[w] = weeks[w] || { label: fmtDay(x.date), pass: 0, fail: 0, unable: 0 };
      weeks[w].pass += x.pass; weeks[w].fail += x.fail; weeks[w].unable += x.unable;
    });
    const wb = $("#weeklyBar");
    if (wb) {
      charts.push(new Chart(wb, {
        type: "bar",
        data: { labels: weeks.map((w) => "wk of " + w.label),
                datasets: [["Pass", "pass", "--pass"], ["Fail", "fail", "--fail"], ["Unable", "unable", "--unable"]].map(([l, k, v]) => ({
                  label: l, data: weeks.map((w) => w[k]), backgroundColor: css(v), borderRadius: 6, maxBarThickness: 34 })) },
        options: { responsive: true, maintainAspectRatio: false, plugins: { tooltip: tooltip(), legend: { labels: { usePointStyle: true } } },
                   scales: { x: { stacked: true, grid: { display: false } }, y: { stacked: true, beginAtZero: true, ticks: { precision: 0 } } } },
      }));
      done(wb);
    }
    const vd = $("#verdictDonut");
    if (vd) {
      const keys = ["RECOMMENDED", "REWORK", "REJECT", "UNDECIDED"], cols = ["--pass", "--rework", "--fail", "--unable"];
      charts.push(new Chart(vd, {
        type: "doughnut",
        data: { labels: ["Reuse recommended", "Reuse after rework", "Do not reuse", "Cannot decide"],
                datasets: [{ data: keys.map((k) => ad.verdicts[k] || 0), backgroundColor: cols.map(css), borderWidth: 0, spacing: 2, borderRadius: 6 }] },
        options: { responsive: true, maintainAspectRatio: false, cutout: "68%", plugins: { tooltip: tooltip(), legend: { position: "bottom", labels: { usePointStyle: true } } } },
      }));
      done(vd);
    }
    const fb = $("#failBar");
    if (fb && ad.failures.length) {
      charts.push(new Chart(fb, {
        type: "bar",
        data: { labels: ad.failures.map((f) => f.label || f.test_name), datasets: [{ label: "Failures", data: ad.failures.map((f) => f.n), backgroundColor: css("--fail"), borderRadius: 6, maxBarThickness: 26 }] },
        options: { indexAxis: "y", responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false }, tooltip: tooltip() },
                   scales: { x: { beginAtZero: true, ticks: { precision: 0 } }, y: { grid: { display: false } } } },
      }));
      done(fb);
    }
    const md = $("#modeDonut");
    if (md) {
      const names = { simulator: "Simulated electrical", hardware: "Hardware electrical", visual: "Photo inspection", none: "Not identified" };
      const ks = Object.keys(ad.modes);
      charts.push(new Chart(md, {
        type: "doughnut",
        data: { labels: ks.map((k) => names[k] || k), datasets: [{ data: ks.map((k) => ad.modes[k]), backgroundColor: [css("--accent"), css("--run"), css("--pass"), css("--none")], borderWidth: 0, spacing: 2, borderRadius: 6 }] },
        options: { responsive: true, maintainAspectRatio: false, cutout: "68%", plugins: { tooltip: tooltip(), legend: { position: "bottom", labels: { usePointStyle: true } } } },
      }));
      done(md);
    }
  }

  function redraw() {
    while (charts.length) charts.pop().destroy();
    base(); area(); gauge(); analytics();
  }
  redraw();
  yieldRing(ydays);
  window.addEventListener("revive:theme", () => { redraw(); yieldRing(ydays); });
})();
