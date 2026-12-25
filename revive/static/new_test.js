(() => {
  const $ = (id) => document.getElementById(id);
  const esc = window.reviveEsc || ((t) => String(t));
  const profiles = JSON.parse($("profilesData").textContent);
  let ocr = { text: "", confidence: null, image_token: null };
  let selected = null;
  let visualRecord = null;   // record created by "Inspect photo"; the electrical test is linked to it


  const show = (el, on) => (el.hidden = !on);
  const err = (msg) => { $("errMsg").textContent = msg; show($("errMsg"), !!msg); };

  function renderCandidates(cands) {
    const box = $("cands");
    box.innerHTML = "";
    cands.forEach((c, i) => {
      const lab = document.createElement("label");
      lab.className = "cand";
      const score = c.score == null ? "manual" : `${c.score.toFixed ? c.score.toFixed(0) : c.score}% match`;
      lab.innerHTML = `<input type="radio" name="cand" value="${esc(c.profile_id)}" ${i === 0 ? "checked" : ""}>
        <span class="pn">${esc(c.part_number)}</span><span class="pk">${esc(c.package || "")}</span><span class="sc">${esc(score)}</span>`;
      box.appendChild(lab);
    });
    selected = cands.length ? cands[0].profile_id : null;
    box.querySelectorAll("input").forEach((r) => r.addEventListener("change", () => { selected = r.value; update(); }));
    show($("candBox"), true);
    $("btnUnable").disabled = false;
    update();
  }

  function sequence() {
    const p = profiles.find((x) => x.profile_id === selected);
    const ol = $("seqList");
    ol.innerHTML = !p ? "" : p.tests.map((t) => {
      const lim = t.type === "equals" ? `= ${t.expected}${t.unit ? " " + t.unit : ""}` : (t.lower === t.upper ? `= ${t.lower} ${t.unit || ""}` : `${t.lower}–${t.upper} ${t.unit || ""}`);
      return `<li class="PENDING"><span class="ic"></span><span class="lbl"><b>${esc(t.label)}</b><small>limit ${esc(lim)}</small></span><span class="val"></span><span class="stt">Waiting</span></li>`;
    }).join("");
  }

  function stepper() {
    const ok = !!(selected && $("confirm").checked);
    const st = (n, cls) => document.querySelector(`#stepper [data-step="${n}"]`).className = "s " + cls;
    st(1, ok ? "done" : "on");
    st(2, visualRecord ? "done" : (ok ? "on" : ""));
    st(3, ok && visualRecord ? "on" : "");
  }

  function update() {
    $("btnStart").disabled = !(selected && $("confirm").checked);
    $("btnInspect").disabled = !(selected && $("confirm").checked && ocr.image_token && !visualRecord);
    show($("scenarioField"), $("mode").value === "simulator");
    sequence(); stepper();
  }
  $("confirm").addEventListener("change", update);
  $("mode").addEventListener("change", update);

  async function identify(body, isFile) {
    err(""); show($("busyMsg"), true);
    try {
      const res = await fetch("/api/identify", isFile ? { method: "POST", body } :
        { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const d = await res.json();
      if (!res.ok) throw new Error(d.error || "identification failed");
      ocr = { text: d.text, confidence: d.confidence, image_token: d.image_token };
      visualRecord = null; show($("visualResult"), false);
      $("preview").src = "/api/identify/preview/" + d.image_token;
      $("previewBtn").dataset.zoom = "";
      $("ocrText").textContent = d.text || (d.message || "(no text recognised)");
      $("ocrConf").textContent = d.available ? `${d.confidence} %` : "—";
      $("ocrRot").textContent = d.rotation == null ? "—" : `${d.rotation}° (text orientation, not pin 1)`;
      $("ocrMsg").textContent = d.available && d.message ? d.message : "";
      show($("ocrMsg"), !!(d.available && d.message));
      $("confirm").checked = false;
      show($("ocrBox"), true);
      renderCandidates(d.candidates);
    } catch (e) { err(e.message); }
    finally { show($("busyMsg"), false); }
  }

  $("btnCamera").addEventListener("click", () => identify({ camera: true }, false));
  $("file").addEventListener("change", (e) => {
    const f = e.target.files[0]; if (!f) return;
    const fd = new FormData(); fd.append("image", f); identify(fd, true);
    e.target.value = "";
  });
  $("btnManual").addEventListener("click", () => {
    show($("ocrBox"), false);
    renderCandidates(profiles.map((p) => ({ profile_id: p.profile_id, part_number: p.part_number, package: p.package, score: null })));
  });

  async function start(unable) {
    err("");
    const body = { profile_id: selected, operator: $("operator").value, mode: $("mode").value, scenario: $("scenario").value,
      ocr_text: ocr.text, ocr_confidence: ocr.confidence, image_token: ocr.image_token, unable,
      confirmed: $("confirm").checked, visual_record_id: visualRecord };
    $("btnStart").disabled = $("btnUnable").disabled = true;
    try {
      const res = await fetch("/api/sessions", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const d = await res.json();
      if (!res.ok) throw new Error(d.error || "could not start the test");
      location.href = d.url;
    } catch (e) { err(e.message); update(); $("btnUnable").disabled = false; }
  }

  const OUT = { PASS: ["pass", "VISUAL PASS"], FAIL: ["fail", "VISUAL FAIL"], UNABLE: ["unable", "UNABLE TO INSPECT"] };
  const SEV = { reject: ["fail", "Reject"], rework: ["rework", "Rework"], retest: ["unable", "Retest"], note: ["plain", "Note"] };
  function renderResult(d) {
    const [cls, txt] = OUT[d.outcome] || ["unable", d.outcome];
    const v = d.verdict;
    const faults = (v.faults || []).slice(0, 4).map((f) => `
      <details class="fault sev-${esc(f.severity)}"><summary><span class="t"><b>${esc(f.title)}${f.count > 1 ? " ×" + f.count : ""}</b><small>${esc(f.where)}</small></span>
        <span class="tag ${SEV[f.severity][0]}">${SEV[f.severity][1]}</span></summary>
        <dl class="body"><dt>Means</dt><dd>${esc(f.meaning)}</dd><dt>Affects</dt><dd>${esc(f.affects)}</dd><dt>Action</dt><dd><b>${esc(f.action)}</b></dd></dl></details>`).join("");
    const dets = d.detections.length ? d.detections.slice(0, 8).map((x) => `<li><span>${esc(x.label)}</span><b class="mono">${x.confidence.toFixed(2)}</b></li>`).join("") : "";
    $("visualResult").innerHTML = `
      <div class="banner ${cls}" style="margin:0">
        <div><p class="eyebrow">${esc(d.record_id)}</p><h1>${txt}</h1><p>${esc(d.reason || "")}</p></div>
        <div class="actions"><a class="btn primary" href="${esc(d.url)}">Open full record &amp; QR</a></div>
      </div>
      <div class="grid2">
        <div>${d.annotated ? `<button type="button" class="zoomphoto" data-zoom="/r/${esc(d.record_id)}/annotated" aria-label="Open the inspected photo to zoom in"><img class="annot" src="${esc(d.annotated)}" alt="Annotated inspection photo"><span class="m-zoom"><svg class="i sm" aria-hidden="true"><use href="#i-maximize"/></svg>Click to zoom</span></button>` : `<div class="empty-state"><b>No annotated image</b>The photo could not be inspected.</div>`}
          ${dets ? `<ul class="ranked small" style="margin-top:10px">${dets}</ul>` : ""}</div>
        <div>
          <div class="card verdict ${v.css}" style="grid-template-columns:1fr;box-shadow:none">
            <div><p class="small muted" style="margin:0">Reuse verdict so far</p><div class="vt">${esc(v.text)}</div>
            <ul>${v.reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>
            <div class="basis">${v.based_on.map((b) => `<span class="chip">${esc(b)}</span>`).join("")}${v.missing.map((m) => `<span class="chip miss">Not run: ${esc(m)}</span>`).join("")}</div>
            <p class="small muted" style="margin-top:8px">Evidence: <b>${esc(v.confidence)}</b> (not a probability)</p></div>
          </div>
          ${faults ? `<div class="faults" style="margin-top:12px">${faults}</div>` : ""}
          <p class="hint">Next: run the electrical tests (step 3). They will be linked to this inspection.</p>
        </div>
      </div>`;
    show($("visualResult"), true);
    $("visualResult").scrollIntoView({ behavior: "smooth", block: "start" });
  }

  async function inspectPhoto() {
    err("");
    $("btnInspect").disabled = true; show($("inspectMsg"), true);
    const body = { profile_id: selected, operator: $("operator").value, image_token: ocr.image_token,
      ocr_text: ocr.text, ocr_confidence: ocr.confidence, confirmed: $("confirm").checked };
    try {
      const res = await fetch("/api/inspect", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const d = await res.json();
      if (!res.ok) throw new Error(d.error || "inspection failed");
      visualRecord = d.record_id;
      ocr.image_token = null;  // the photo now belongs to the record
      $("previewBtn").dataset.zoom = `/r/${d.record_id}/image`;
      renderResult(d);
    } catch (e) { err(e.message); }
    finally { show($("inspectMsg"), false); update(); }
  }
  $("btnInspect").addEventListener("click", inspectPhoto);
  $("btnStart").addEventListener("click", () => start(false));
  $("btnUnable").addEventListener("click", () => start(true));
  if (location.hash === "#stepVisual") $("stepVisual").scrollIntoView();
  update();
})();
