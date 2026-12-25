/* Records and recycle bin: selection, "select all", and a confirm box before anything is deleted. */
(function () {
  const bulk = document.querySelector("form[data-bulk]");
  const boxes = () => bulk ? Array.from(document.querySelectorAll(`input[name="rid"][form="${bulk.id}"]`)) : [];
  const count = () => boxes().filter((b) => b.checked).length;
  const words = (n) => n + (n === 1 ? " record" : " records");

  if (bulk) {
    const label = bulk.querySelector("[data-bulk-count]"), idle = label.textContent;
    const all = document.querySelector(`[data-select-all="${bulk.id}"]`);
    const refresh = () => {
      const n = count(), list = boxes();
      label.textContent = n ? words(n) + " selected" : idle;
      bulk.querySelectorAll("[data-need-selection]").forEach((b) => { b.disabled = !n; });
      list.forEach((b) => b.closest("tr").classList.toggle("picked", b.checked));
      if (all) { all.checked = n > 0 && n === list.length; all.indeterminate = n > 0 && n < list.length; }
    };
    document.addEventListener("change", (e) => {
      if (e.target === all) boxes().forEach((b) => { b.checked = all.checked; });
      if (e.target === all || e.target.name === "rid") refresh();
    });
    window.addEventListener("pageshow", refresh);  // Back button: the browser may bring old ticks back
    refresh();
  }

  function ask(title, text, ok, done) {
    const d = document.createElement("dialog");
    d.className = "ringdlg askdlg";
    d.innerHTML = '<h2 id="askT"></h2><p class="muted"></p><div class="popactions"><button type="button" class="btn small" data-no>Cancel</button><button type="button" class="btn small danger solid" data-yes></button></div>';
    d.setAttribute("aria-labelledby", "askT");
    d.querySelector("h2").textContent = title;
    d.querySelector("p").textContent = text;
    d.querySelector("[data-yes]").textContent = ok;
    d.querySelector("[data-no]").onclick = () => d.close();
    d.querySelector("[data-yes]").onclick = () => { d.close(); done(); };
    d.addEventListener("close", () => d.remove());
    document.body.appendChild(d);
    d.showModal();
    d.querySelector("[data-no]").focus();
  }

  // capture phase: runs before the loading bar and spinner start
  document.addEventListener("submit", (e) => {
    const b = e.submitter;
    if (!b || !b.dataset.confirm || b.dataset.confirmed) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    ask(b.dataset.confirm.replace("{n}", words(count())), b.dataset.confirmText, b.dataset.confirmOk, () => {
      b.dataset.confirmed = "1";
      e.target.requestSubmit(b);
      delete b.dataset.confirmed;
    });
  }, true);
})();
