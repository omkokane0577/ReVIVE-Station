(() => {
  const { rid, limit } = window.REVIVE;
  const $ = (id) => document.getElementById(id);
  const esc = window.reviveEsc || ((t) => String(t));
  const LABEL = { PENDING: "Waiting", RUNNING: "Running…", PASS: "PASS", FAIL: "FAIL", ERROR: "No response", NOT_RUN: "Not run" };
  const ICON = { PASS: "check", FAIL: "x", ERROR: "alert", NOT_RUN: "info" };
  let timer = null;

  function spark(trace) {
    if (!trace || !trace.length) return;
    const max = Math.max(limit || 0, ...trace) * 1.1;
    const pts = trace.map((v, i) => `${(i / Math.max(1, trace.length - 1)) * 200},${50 - (v / max) * 48}`).join(" ");
    $("spark").querySelector("polyline").setAttribute("points", pts);
    let ln = $("spark").querySelector("line");
    if (limit && !ln) { ln = document.createElementNS("http://www.w3.org/2000/svg", "line"); $("spark").appendChild(ln); }
    if (ln) { const y = 50 - (limit / max) * 48; ln.setAttribute("x1", 0); ln.setAttribute("x2", 200); ln.setAttribute("y1", y); ln.setAttribute("y2", y); }
  }

  async function poll() {
    try {
      const r = await fetch(`/api/sessions/${rid}`);
      const d = await r.json();
      let finished = 0;
      d.steps.forEach((s) => {
        const li = document.querySelector(`li[data-name="${s.name}"]`);
        if (!li) return;
        if (li.className !== s.status) {
          li.className = s.status;
          const ic = ICON[s.status];
          li.querySelector(".ic").innerHTML = ic ? `<svg class="i sm" aria-hidden="true"><use href="#i-${ic}"/></svg>` : "";
        }
        if (!["PENDING", "RUNNING"].includes(s.status)) finished++;
        li.querySelector(".stt").textContent = LABEL[s.status] || s.status;
        li.querySelector(".val").textContent = s.value != null ? `${s.value}${s.unit ? " " + s.unit : ""}` : "";
      });
      const total = d.steps.length || 1;
      $("progressChip").textContent = `${finished} / ${total}`;
      $("progressBar").style.width = `${(100 * finished) / total}%`;
      if (d.current_ma != null) $("ma").textContent = d.current_ma.toFixed(1);
      spark(d.current_trace);
      if (d.elapsed != null) $("elapsed").textContent = d.elapsed.toFixed(1);
      if (d.log) { $("log").textContent = d.log.join("\n"); $("log").scrollTop = 1e6; }
      if (d.done) {
        clearInterval(timer);
        $("btnAbort").hidden = true;
        $("liveBanner").hidden = true;
        $("progressBar").style.width = "100%";
        const o = $("outcome");
        const cls = { PASS: "pass", FAIL: "fail", UNABLE: "unable" }[d.outcome] || "run";
        o.className = "banner anim " + cls;
        o.innerHTML = `<div><p class="eyebrow">${esc(rid)}</p><h1>${d.outcome === "UNABLE" ? "UNABLE TO TEST" : esc(d.outcome)}</h1><p></p></div>
          <div class="actions"><a class="btn primary" href="/r/${esc(rid)}">Open record, verdict &amp; QR</a>
          <a class="btn" href="/r/${esc(rid)}/label" target="_blank">Print label</a>
          <a class="btn ghost" href="/test/new">Test next chip</a></div>`;
        o.querySelector("p:not(.eyebrow)").textContent = d.reason || "";
        o.hidden = false;
      }
    } catch (e) { /* keep polling */ }
  }
  $("btnAbort").addEventListener("click", async () => {
    $("btnAbort").disabled = true;
    await fetch(`/api/sessions/${rid}/abort`, { method: "POST" });
  });
  timer = setInterval(poll, 400);
  poll();
})();
