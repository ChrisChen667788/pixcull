  (function _initLibraryPanel() {
    const panel = document.getElementById("libraryPanel");
    const backdrop = document.getElementById("libraryPanelBackdrop");
    const btn = document.getElementById("lpCollapseBtn");
    if (!panel || !btn) return;
    const showLibrary = document.getElementById("showLibrary");
    const more = document.getElementById("moreReviewTools");
    if (more) {
      if (document.documentElement.lang?.startsWith("en")) more.setAttribute("aria-label", "More tools");
      more.addEventListener("click", () => {
        const open = document.getElementById("filters").classList.toggle("expanded-tools");
        more.setAttribute("aria-expanded", String(open));
      });
    }
    const _LP_KEY = "pixcull_lib_panel";
    const isMobile = () => window.matchMedia("(max-width: 900px)").matches;

    function _apply(state) {
      const mobile = isMobile();
      const opened = state === "open";
      if (mobile && !opened && panel.contains(document.activeElement)) showLibrary?.focus();
      if (showLibrary) showLibrary.setAttribute("aria-expanded", String(mobile && opened));
      panel.inert = mobile && !opened;
      btn.setAttribute("aria-expanded", String(mobile ? opened : state !== "collapsed"));
      if (mobile) {
        // Mobile: "open" shows the drawer, anything else hides it
        panel.classList.toggle("open", state === "open");
        if (backdrop) backdrop.classList.toggle("show", state === "open");
        panel.classList.remove("collapsed");
      } else {
        // Desktop: "collapsed" shrinks to rail, default expanded
        panel.classList.toggle("collapsed", state === "collapsed");
        panel.classList.remove("open");
        if (backdrop) backdrop.classList.remove("show");
      }
    }
    let _state = "expanded";
    try { _state = localStorage.getItem(_LP_KEY) || "expanded"; }
    catch (e) {}
    if (_state === "open") _state = "expanded";
    _apply(_state);
    showLibrary?.addEventListener("click", () => {
      _state = "open";
      _apply(_state);
      btn.focus({preventScroll:true});
    });
    panel.addEventListener("keydown", event => {
      if (event.key === "Escape" && isMobile()) {
        event.stopPropagation();
        btn.click();
      }
    });
    panel.addEventListener("focusout", event => {
      if (isMobile() && event.relatedTarget && !panel.contains(event.relatedTarget)) {
        _state = "expanded";
        _apply(_state);
      }
    });

    btn.addEventListener("click", () => {
      if (isMobile()) {
        // Mobile click closes the drawer
        _state = "expanded";   // i.e. "not open"
      } else {
        _state = _state === "collapsed" ? "expanded" : "collapsed";
      }
      try { localStorage.setItem(_LP_KEY, _state); } catch (e) {}
      _apply(_state);
    });
    // Mobile: tap backdrop to close
    if (backdrop) {
      backdrop.addEventListener("click", () => {
        _state = "expanded";   // i.e. not "open"
        try { localStorage.setItem(_LP_KEY, _state); } catch (e) {}
        _apply(_state);
      });
    }
    // Keyboard: "B" toggles the panel (LR-style)
    document.addEventListener("keydown", e => {
      // Ignore when typing in inputs
      if (e.isComposing || e.target.isContentEditable || e.target.matches("input, textarea, select")) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "b" || e.key === "B") {
        e.preventDefault();
        if (isMobile()) {
          // Open / close drawer
          _state = panel.classList.contains("open") ? "expanded" : "open";
        } else {
          _state = _state === "collapsed" ? "expanded" : "collapsed";
        }
        if (!isMobile()) try { localStorage.setItem(_LP_KEY, _state); } catch (e) {}
        _apply(_state);
        if (isMobile() && _state === "open") btn.focus({preventScroll:true});
      }
    });
    // Re-apply on viewport changes so the same persisted state
    // makes sense after a resize across the mobile breakpoint.
    window.addEventListener("resize", () => _apply(_state));
  })();
