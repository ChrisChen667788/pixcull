  (function setupAnnotationExplainer() {
    const KEY = "pixcull_seen_rubric_intro_v1";
    const am = document.getElementById("annModal");
    if (!am) return;
    let injected = false;
    function _seen() {
      try { return localStorage.getItem(KEY) === "1"; }
      catch (_e) { return true; }   // privacy mode → treat as seen
    }
    function _markSeen() {
      try { localStorage.setItem(KEY, "1"); } catch (_e) {}
    }
    function _inject() {
      if (injected) return;
      injected = true;
      const layer = document.createElement("div");
      layer.id = "rubricIntroLayer";
      layer.setAttribute("role", "dialog");
      layer.setAttribute("aria-modal", "true");
      layer.setAttribute("aria-labelledby", "rubricIntroTitle");
      const card = document.createElement("div");
      card.innerHTML = `
        <h2 id="rubricIntroTitle">${esc(_t("rubric.title", "给照片评分"))}</h2>
        <p>${esc(_t("rubric.intro", "从技术、主体、构图、光线、时刻和美感六个维度记录选择理由。"))}</p>
        <div class="rubricKeys"><kbd>Tab</kbd> ${esc(_t("rubric.next", "切换维度"))} <kbd>1 – 5</kbd> ${esc(_t("rubric.rate", "评分"))}</div>
        <button id="rubricIntroDismiss" type="button">${esc(_t("rubric.start", "开始评分"))}</button>`;
      if (window.PixCullUI) card.querySelector("h2").prepend(PixCullUI.icon("star"));
      layer.appendChild(card);
      document.body.appendChild(layer);
      const dismiss = document.getElementById("rubricIntroDismiss");
      dismiss.focus({preventScroll:true});
      function _dismiss() {
        _markSeen();
        document.removeEventListener("keydown", _onKey, true);
        layer.remove();
        am.querySelector(".axis-row [tabindex], .axis-row input, #annOverall")?.focus({preventScroll:true});
      }
      // Persistent CAPTURE-phase key handling. The old `{ once:true }`
      // Escape listener was consumed by the FIRST keypress of ANY key —
      // a keyboard-flow user (1/2/3/Tab mid-cull) burned it instantly,
      // Escape went dead and the veil read as a frozen UI. While the
      // veil is up we also swallow every other shortcut, so keys can't
      // silently annotate/navigate the photos behind it.
      function _onKey(ev) {
        if (!document.body.contains(layer)) {
          document.removeEventListener("keydown", _onKey, true);
          return;
        }
        if (ev.key === "Escape" || ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault(); ev.stopPropagation();
          _dismiss();
          return;
        }
        if (ev.key === "Tab") { ev.preventDefault(); dismiss.focus(); }
        ev.stopPropagation();               // veil up → no shortcuts behind it
      }
      document.getElementById("rubricIntroDismiss")
              .addEventListener("click", _dismiss);
      layer.addEventListener("click", ev => {
        if (ev.target === layer) _dismiss();
      });
      document.addEventListener("keydown", _onKey, true);
    }
    // Hook: watch for .ann-modal getting .show — that's the "first open"
    // trigger.  Mutation observer keeps us decoupled from the existing
    // openAnnotationModal callsites.
    const mo = new MutationObserver(() => {
      if (am.classList.contains("show") && !_seen()) {
        _inject();
      }
    });
    mo.observe(am, { attributes: true, attributeFilter: ["class"] });
  })();
