  (function setupLightboxKeyHint() {
    const key = "pixcull_seen_lightbox_keys_v0_13";
    const lb = document.getElementById("lightbox");
    const info = document.getElementById("lbInfo");
    if (!lb || !info || matchMedia("(max-width: 800px), (pointer: coarse)").matches) return;
    try { if (localStorage.getItem(key) === "1") return; } catch (_) { return; }
    // A first-use hint belongs after the controls. It must never cover the photo,
    // move an action under the pointer or compete with the review decision bar.
    const observer = new MutationObserver(() => {
      if (!lb.classList.contains("show") || !info.firstElementChild) return;
      observer.disconnect();
      const hint = document.createElement("div");
      hint.className = "pcKeyHint";
      const en = document.documentElement.lang.startsWith("en");
      hint.innerHTML = (en ? "Two PixCull shortcuts" : "两个 PixCull 专属键位") +
        "<span><kbd style='font-family:inherit'>H</kbd> " +
        (en ? "EXIF and histogram" : "EXIF 和直方图") + "</span>" +
        "<span><kbd style='font-family:inherit'>\\</kbd> " +
        (en ? "Compare burst" : "连拍对比") + "</span>";
      info.append(hint);
      try { localStorage.setItem(key, "1"); } catch (_) {}
      function dismiss() {
        hint.remove();
        clearTimeout(timeout);
        document.removeEventListener("keydown", dismiss);
        document.removeEventListener("pointerdown", dismiss);
      }
      const timeout = setTimeout(dismiss, 6000);
      document.addEventListener("keydown", dismiss);
      document.addEventListener("pointerdown", dismiss);
    });
    observer.observe(lb, { attributes: true, attributeFilter: ["class"] });
    observer.observe(info, { childList: true });
  })();
