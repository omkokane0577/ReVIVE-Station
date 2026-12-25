/* Small helpers loaded on every page (also the login and setup pages):
   - an eye button on every password field to show or hide what was typed
   - the light/dark button on pages that do not load app.js */
(function () {
  const EYE = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>';
  const EYE_OFF = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94"/><path d="M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19"/><path d="M14.12 14.12a3 3 0 1 1-4.24-4.24"/><path d="M1 1l22 22"/></svg>';

  function addToggle(input) {
    if (input.dataset.pwToggle) return;
    input.dataset.pwToggle = "1";
    const wrap = document.createElement("span");
    wrap.className = "pwwrap";
    input.parentNode.insertBefore(wrap, input);
    wrap.appendChild(input);
    const b = document.createElement("button");
    b.type = "button";
    b.className = "pwtoggle";
    const set = (shown) => {
      input.type = shown ? "text" : "password";
      b.innerHTML = shown ? EYE_OFF : EYE;
      b.setAttribute("aria-label", shown ? "Hide password" : "Show password");
      b.setAttribute("aria-pressed", String(shown));
      b.title = shown ? "Hide password" : "Show password";
    };
    set(false);
    // keep the cursor in the field when the button is clicked
    b.addEventListener("mousedown", (e) => e.preventDefault());
    b.addEventListener("click", () => { set(input.type === "password"); input.focus(); });
    wrap.appendChild(b);
    // never leave a password readable after the form is sent
    input.form && input.form.addEventListener("submit", () => set(false));
  }

  function init() {
    document.querySelectorAll('input[type="password"]').forEach(addToggle);
    if (document.body.classList.contains("authpage")) {
      const d = document.documentElement;
      const btn = document.querySelector("[data-theme-toggle]");
      if (btn) btn.addEventListener("click", () => {
        const v = ["dark", "midnight"].includes(d.dataset.theme) ? "light" : "dark";
        d.dataset.theme = v;
        try { localStorage.setItem("revive_theme", v); } catch (e) {}
      });
    }
  }
  document.readyState === "loading" ? document.addEventListener("DOMContentLoaded", init) : init();
})();
