  // v2.20(#8) — the last loose subsystem gets its module walls:
  // everything ⌘K lives here; internals are invisible outside.
  (function setupCmdkPalette() {
    // ============================================================
    // v0.9-P0-4 — Cmd+K command palette.
    //
    // Linear/Raycast/Notion-grade keyboard-first action entry.
    // Builds a static action registry on boot, augmented at
    // open-time with dynamic items (view presets, buckets) read
    // from localStorage.  Fuzzy matcher is a simple subsequence
    // scorer with contiguous + prefix bonuses — no library, ~60
    // lines.  Keyboard: ⌘K / Ctrl+K opens; ↑↓ moves; ↵ fires;
    // Esc closes; click on a row fires.
    // ============================================================
    const cmdkModal   = document.getElementById("cmdkModal");
    const cmdkInput   = document.getElementById("cmdkInput");
    const cmdkResults = document.getElementById("cmdkResults");
    const _CMDK_RECENT_KEY = "pixcull_cmdk_recent";
    let _cmdkOpen = false;
    let _cmdkItems = [];        // current filtered+sorted items
    let _cmdkActiveIdx = 0;

    // --- Static action registry (built once) ---
    // group ordering shapes the "primary surface" of the palette;
    // dynamic items (presets / buckets) appended at open-time.
    function _cmdkStaticActions() {
      return [
        // Decisions
        { id: "dec.all",   label: _t("cmd.all", "全部照片"), group: _uiText("buckets.action.filter", "筛选"),
          hint: "", icon: "filter",
          run: () => _cmdkPickDecision("all") },
        { id: "dec.keep",  label: _t("cmd.keep", "只看保留"), group: _uiText("buckets.action.filter", "筛选"),
          hint: "1", icon: "check",
          run: () => _cmdkPickDecision("keep") },
        { id: "dec.maybe", label: _t("cmd.maybe", "只看待定"), group: _uiText("buckets.action.filter", "筛选"),
          hint: "2", icon: "time",
          run: () => _cmdkPickDecision("maybe") },
        { id: "dec.cull",  label: _t("cmd.cull", "只看淘汰"), group: _uiText("buckets.action.filter", "筛选"),
          hint: "3", icon: "close",
          run: () => _cmdkPickDecision("cull") },
        { id: "filter.reset", label: _uiText("library.filter.reset", "重置所有筛选"), group: _uiText("buckets.action.filter", "筛选"),
          hint: "", icon: "undo",
          run: () => _cmdkResetFilters() },
        // Sort
        { id: "sort.default",     label: _uiText("sort.default", "默认顺序"),          group: _uiText("cmd.sort", "排序"),
          hint: "", icon: "sliders", run: () => _cmdkPickSort("default") },
        { id: "sort.score_desc",  label: _uiText("sort.score_desc", "总分从高到低"),    group: _uiText("cmd.sort", "排序"),
          hint: "", icon: "down", run: () => _cmdkPickSort("score_desc") },
        { id: "sort.score_asc",   label: _uiText("sort.score_asc", "总分从低到高"),    group: _uiText("cmd.sort", "排序"),
          hint: "", icon: "up", run: () => _cmdkPickSort("score_asc") },
        { id: "sort.cluster",     label: _uiText("sort.cluster", "按连拍分组"),      group: _uiText("cmd.sort", "排序"),
          hint: "", icon: "layers", run: () => _cmdkPickSort("cluster") },
        { id: "sort.style_dist",  label: _uiText("sort.style_distance_asc", "优先显示相近风格"), group: _uiText("cmd.sort", "排序"),
          hint: "", icon: "palette", run: () => _cmdkPickSort("style_distance_asc") },
        // Language
        { id: "lang.zh", label: "中文",   group: _uiText("lang.switcher.aria", "语言"),
          hint: "", icon: "globe", run: () => _cmdkApplyLang("zh_CN") },
        { id: "lang.en", label: "English", group: _uiText("lang.switcher.aria", "语言"),
          hint: "", icon: "globe", run: () => _cmdkApplyLang("en_US") },
        { id: "lang.ja", label: "日本語",   group: _uiText("lang.switcher.aria", "语言"),
          hint: "", icon: "globe", run: () => _cmdkApplyLang("ja_JP") },
        // Actions
        { id: "act.train_style", label: _uiText("export.style_train", "训练风格模型"), group: _uiText("card.actions", "操作"),
          hint: "", icon: "palette",
          run: () => document.getElementById("styleTrainBtn")?.click() },
        { id: "act.share_link",  label: _uiText("export.share_link", "生成客户分享链接"), group: _uiText("card.actions", "操作"),
          hint: "", icon: "link",
          run: () => document.getElementById("shareLinkBtn")?.click() },
        { id: "act.sync_event",  label: _uiText("export.sync_event", "生成协作会话"), group: _uiText("card.actions", "操作"),
          hint: "", icon: "people",
          run: () => document.getElementById("syncEventBtn")?.click() },
        { id: "act.toggle_library", label: _uiText("library.title", "切换图库侧栏"), group: _uiText("card.actions", "操作"),
          hint: "B", icon: "panel",
          run: () => document.getElementById("lpCollapseBtn")?.click() },
        { id: "act.toggle_buckets", label: _uiText("buckets.title", "切换交付桶"), group: _uiText("card.actions", "操作"),
          hint: "", icon: "folder",
          run: () => document.getElementById("bucketsToggleBtn")?.click() },
        { id: "act.shortcuts",   label: _uiText("shortcuts.title", "显示所有快捷键"), group: _uiText("card.actions", "操作"),
          hint: "?", icon: "command",
          run: () => showShortcuts() },
        // Export
        { id: "exp.xmp",   label: _uiText("export.xmp_zip", "下载 XMP zip"), group: _uiText("export.menu", "导出"),
          hint: "", icon: "download",
          run: () => document.getElementById("exportZipBtn")?.click() },
        { id: "exp.csv",   label: _uiText("export.csv", "下载 CSV"),     group: _uiText("export.menu", "导出"),
          hint: "", icon: "download",
          run: () => document.getElementById("csvBtn")?.click() },
        { id: "exp.json",  label: _uiText("export.json", "导出结构化 JSON"),  group: _uiText("export.menu", "导出"),
          hint: "", icon: "download",
          run: () => document.getElementById("jsonStructuredBtn")?.click() },
        { id: "exp.gallery", label: _uiText("export.gallery", "导出HTML 相册"),   group: _uiText("export.menu", "导出"),
          hint: "", icon: "library",
          run: () => document.getElementById("galleryBtn")?.click() },
        // Navigation
        { id: "nav.history", label: _uiText("footer.history", "打开历史时间线"), group: _uiText("shortcuts.section.browse", "导航"),
          hint: "", icon: "history", run: () => { location.href = "/history"; } },
        { id: "nav.tether",  label: _uiText("footer.tether", "打开Tethered Live"), group: _uiText("shortcuts.section.browse", "导航"),
          hint: "", icon: "camera", run: () => { location.href = "/tether"; } },
        { id: "nav.upload",  label: _uiText("workspace.crumb.upload_again", "打开上传新一批"),  group: _uiText("shortcuts.section.browse", "导航"),
          hint: "", icon: "import", run: () => { location.href = "/"; } },
        { id: "nav.admin",   label: _uiText("footer.admin", "打开存储管理"),     group: _uiText("shortcuts.section.browse", "导航"),
          hint: "", icon: "disk", run: () => { location.href = "/admin"; } },
      ];
    }

    // Dynamic items: view presets + bucket assignments — read at
    // open-time so palette stays fresh as the user creates more.
    function _cmdkDynamicActions() {
      const out = [];
      // View presets
      try {
        const presets = JSON.parse(
          localStorage.getItem("pixcull_view_presets_v1") || "{}");
        Object.keys(presets).sort().forEach(name => {
          out.push({
            id: "preset." + name,
            label: _uiText("view_preset.dropdown", "视图预设") + " · " + name,
            group: _uiText("view_preset.dropdown", "视图预设"),
            hint: "",
            icon: "star",
            run: () => {
              if (typeof _applyView === "function") _applyView(presets[name]);
              else showToast(_t("cmd.failed", "操作失败"), "error");
            },
          });
        });
      } catch (_e) {}
      // Buckets
      try {
        const buckets = JSON.parse(
          localStorage.getItem(`pixcull_buckets:${run_id}`) || "{}");
        Object.keys(buckets).sort().forEach(name => {
          const n = (buckets[name] || []).length;
          out.push({
            id: "bucket." + name,
            label: _bucketLabel(name) + " · " + n,
            group: _uiText("buckets.title", "桶"),
            hint: "",
            icon: "folder",
            run: () => {
              // Reuse the existing "filter by bucket" handler logic
              if (typeof filterState !== "undefined") {
                filterState.semSearch = {
                  q: _bucketLabel(name),
                  filenames: new Set(buckets[name] || []),
                };
                const sin = document.getElementById("semSearchInput");
                const sclr = document.getElementById("semSearchClearBtn");
                if (sin) sin.value = _bucketLabel(name);
                if (sclr) sclr.style.display = "";
                render();
              }
            },
          });
        });
      } catch (_e) {}
      return out;
    }

    // --- Fuzzy matcher (subsequence + contiguous + prefix bonuses) ---
    function _cmdkScore(query, target) {
      if (!query) return 0.001;   // tiny non-zero to keep stable order
      const q = query.toLowerCase();
      const t = target.toLowerCase();
      if (t === q) return 1000;                                  // exact
      if (t.startsWith(q)) return 800 - (t.length - q.length);   // prefix
      if (t.includes(q))   return 600 - (t.length - q.length);   // substring
      // Subsequence + contiguous bonus
      let qi = 0, score = 0, lastMatch = -2;
      for (let ti = 0; ti < t.length && qi < q.length; ti++) {
        if (t[ti] === q[qi]) {
          score += 10;
          if (ti === lastMatch + 1) score += 18;  // contiguous bonus
          if (ti === 0) score += 12;              // start-of-string bonus
          lastMatch = ti;
          qi++;
        }
      }
      return qi === q.length ? score : 0;
    }

    function _cmdkSnapshot() {
      // The visible action set at any given open: static + dynamic
      return _cmdkStaticActions().concat(_cmdkDynamicActions());
    }

    function _cmdkReadRecent() {
      try {
        return JSON.parse(localStorage.getItem(_CMDK_RECENT_KEY) || "[]")
          .slice(0, 5);
      } catch (_e) { return []; }
    }
    function _cmdkPushRecent(id) {
      try {
        const cur = _cmdkReadRecent().filter(x => x !== id);
        cur.unshift(id);
        localStorage.setItem(_CMDK_RECENT_KEY,
                              JSON.stringify(cur.slice(0, 5)));
      } catch (_e) {}
    }

    function _cmdkRender(query) {
      const all = _cmdkSnapshot();
      let items;
      if (!query || !query.trim()) {
        // Empty query → recent-used first, then full list grouped
        const recents = _cmdkReadRecent();
        const recentObjs = recents
          .map(id => all.find(a => a.id === id))
          .filter(Boolean)
          .map(a => Object.assign({}, a, { _recent: true }));
        const recentIds = new Set(recents);
        items = recentObjs.concat(all.filter(a => !recentIds.has(a.id)));
      } else {
        items = all
          .map(a => Object.assign({}, a, { _s: _cmdkScore(query, [a.group, a.label, a.hint, a.id].join(" ")) }))
          .filter(a => a._s > 0)
          .sort((a, b) => b._s - a._s);
      }
      _cmdkItems = items;
      if (!items.length) {
        cmdkInput.removeAttribute("aria-activedescendant");
        cmdkResults.innerHTML = `<div class="cmdk-empty" role="option" aria-disabled="true">${esc(_t("cmd.empty", "没有匹配的操作，试试其他关键词"))}</div>`;
        _cmdkActiveIdx = 0;
        return;
      }
      // Group-render (only when no query active, to preserve grouping
      // semantics — when querying, ranked-flat is the right UX)
      const rows = [];
      if (!query || !query.trim()) {
        let lastGroup = null;
        items.forEach((it, i) => {
          const g = it._recent ? _t("cmd.recent", "最近使用") : it.group;
          if (g !== lastGroup) {
            rows.push(`<div class="cmdk-group">${esc(g)}</div>`);
            lastGroup = g;
          }
          rows.push(_cmdkItemHtml(it, i));
        });
      } else {
        items.forEach((it, i) => rows.push(_cmdkItemHtml(it, i)));
      }
      cmdkResults.innerHTML = rows.join("");
      cmdkResults.querySelectorAll(".cmdk-item-icon").forEach((el, i) => {
        const svg = window.PixCullUI?.icon(items[i].icon);
        if (svg) el.append(svg);
      });
      _cmdkActiveIdx = 0;
      _cmdkApplyActive();
    }

    const cmdkVerdicts = new Map([["dec.keep", "keep"], ["dec.maybe", "maybe"], ["dec.cull", "cull"]]);
    function _cmdkItemHtml(it, i) {
      const verdict = cmdkVerdicts.get(it.id);
      const alias = verdict && I18N_CURRENT === "zh_CN" ? `<small lang="en">${verdict}</small>` : "";
      const prefix = I18N_CURRENT === "zh_CN" && /^(dec|sort)\./.test(it.id) ? esc(it.group) + " · " : "";
      const hint = it.hint ? `<span class="cmdk-item-hint">${esc(it.hint)}</span>` : "";
      return `<div class="cmdk-item" id="cmdkOption${i}" data-idx="${i}" data-verdict="${verdict || ""}" role="option">
        <span class="cmdk-item-icon" aria-hidden="true"></span>
        <span class="cmdk-item-label" dir="auto">${prefix}${esc(it.label)}${alias}</span>
        ${hint}
      </div>`;
    }

    function _cmdkApplyActive() {
      cmdkResults.querySelectorAll(".cmdk-item").forEach(el => {
        el.classList.toggle("active",
          parseInt(el.dataset.idx, 10) === _cmdkActiveIdx);
      });
      // Scroll active into view
      const a = cmdkResults.querySelector(".cmdk-item.active");
      if (a) {
        cmdkInput.setAttribute("aria-activedescendant", a.id);
        a.scrollIntoView({ block: "nearest" });
      }
      cmdkResults.querySelectorAll(".cmdk-item").forEach(el =>
        el.setAttribute("aria-selected", String(el === a)));
    }

    let commandOrigin;
    function openCmdk() {
      commandOrigin = document.activeElement;
      _cmdkOpen = true;
      cmdkModal.classList.add("show");
      cmdkModal.setAttribute("aria-hidden", "false");
      cmdkInput.value = "";
      _cmdkRender("");
      // Defer focus so the keydown that triggered ⌘K doesn't leak in
      cmdkInput.focus({preventScroll:true});
    }
    function closeCmdk() {
      _cmdkOpen = false;
      cmdkModal.classList.remove("show");
      commandOrigin?.focus({preventScroll:true});
      cmdkModal.setAttribute("aria-hidden", "true");
    }
    function _cmdkFire(idx) {
      const it = _cmdkItems[idx];
      if (!it) return;
      _cmdkPushRecent(it.id);
      closeCmdk();
      try { it.run(); }
      catch (e) { showToast(_t("cmd.failed", "操作失败") + " · " + e.message, "error"); }
    }

    // --- Helper closures used by the registered actions ---
    function _cmdkPickDecision(d) {
      const pill = document.querySelector(`#decisionPills .pill[data-d="${d}"]`);
      if (pill) pill.click();
    }
    function _cmdkPickSort(s) {
      const sortSel = document.getElementById("sortBy");
      if (sortSel) {
        sortSel.value = s;
        sortSel.dispatchEvent(new Event("change", { bubbles: true }));
      }
    }
    async function _cmdkApplyLang(lang) {
      if (await _applyLang(lang)) _rememberCookieLang(lang);
      else showToast(_t("cmd.failed", "操作失败"), "error");
    }
    function _cmdkResetFilters() {
      if (typeof filterState !== "undefined") {
        _exitResolveMaybesSilently();   // v2.15 — ⌘K reset replaces the filter
        filterState.decision = "all";
        filterState.scenes = new Set();
        filterState.styles = new Set();
        filterState.faceClusters = new Set();
        filterState.locationClusters = new Set();
        filterState.cullReason = null;
        filterState.burstPeakOnly = false;
        filterState.locationBestOnly = false;
        filterState.weddingMoments = new Set();
        filterState.semSearch = null;
        document.querySelectorAll("#decisionPills .pill").forEach(el =>
          el.classList.toggle("active", el.dataset.d === "all"));
        _rebuildFilterControls();   // clear burst/location/face/view pill highlights too
        render();
      }
    }

    // --- Wiring ---
    document.addEventListener("pixcull:locale", () => { if (_cmdkOpen) _cmdkRender(cmdkInput.value); });
    cmdkInput?.addEventListener("input", () => _cmdkRender(cmdkInput.value));
    cmdkModal?.addEventListener("keydown", e => {
      if (e.isComposing) return;
      if (e.key === "Tab") {
        e.preventDefault();
        (e.target === cmdkInput ? cmdkResults : cmdkInput).focus({preventScroll:true});
        return;
      }
      if (["ArrowDown", "ArrowUp", "Enter", "Escape"].includes(e.key)) e.stopPropagation();
      if (e.key === "ArrowDown") {
        e.preventDefault();
        if (_cmdkItems.length) {
          _cmdkActiveIdx = (_cmdkActiveIdx + 1) % _cmdkItems.length;
          _cmdkApplyActive();
        }
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        if (_cmdkItems.length) {
          _cmdkActiveIdx = (_cmdkActiveIdx - 1 + _cmdkItems.length) % _cmdkItems.length;
          _cmdkApplyActive();
        }
      } else if (e.key === "Enter") {
        e.preventDefault();
        _cmdkFire(_cmdkActiveIdx);
      } else if (e.key === "Escape") {
        e.preventDefault();
        closeCmdk();
      }
    });
    cmdkResults?.addEventListener("click", e => {
      const it = e.target.closest(".cmdk-item");
      if (!it) return;
      _cmdkFire(parseInt(it.dataset.idx, 10));
    });
    cmdkModal?.addEventListener("click", e => {
      if (e.target === cmdkModal) closeCmdk();
    });
    // Global ⌘K / Ctrl+K toggle (works from any focus state).
    document.addEventListener("keydown", e => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k"
          && !e.shiftKey && !e.altKey) {
        e.preventDefault();
        _cmdkOpen ? closeCmdk() : openCmdk();
      }
    });
  })();
