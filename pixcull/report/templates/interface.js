// Local, stroke-based UI artwork. No remote fonts or icon loader.
(() => {
  'use strict';
  const symbols = {
    question: 'M8 8a4 4 0 0 1 8 0q0 2-2 3l-2 2v1M12 19h.1',
    volume: 'M4 9h4l5-4v14l-5-4H4zM16 9q3 3 0 6m2-9q6 6 0 12',
    rotateL: 'M4 4v6h6M4 10a8 8 0 1 1 1 7',
    rotateR: 'M20 4v6h-6M20 10a8 8 0 1 0-1 7',
    screen: 'M3 4h18v13H3zM12 17v3M8 20h8',
    zoom: 'M15 15l6 6M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M7 10h6M10 7v6',
    grid: 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
    crop: 'M8 4H4v4m12-4h4v4m0 8v4h-4M8 20H4v-4M8 8h8v8H8z',
    compare: 'M3 5h7v14H3zM14 5h7v14h-7z',
    layers: 'M12 3 2 8l10 5 10-5zM2 12l10 5 10-5M2 16l10 5 10-5',
    camera: 'M3 7h4l2-3h6l2 3h4v13H3zM16 13a4 4 0 1 1-8 0 4 4 0 1 1 8 0',
    folder: 'M2.5 5h7l2 2h10v12h-19zM3 10h18',
    history: 'M3 4v6h6M3 10a9 9 0 1 1 2 8M12 7v5l3 2',
    chat: 'M8 10h8M8 14h4M6 19l-3 2V6q0-3 3-3h12q3 0 3 3v10q0 3-3 3z',
    check: 'M8 4H4v17h16V4h-4M8 2h8v5H8zM8 13l3 3 5-5',
    sliders: 'M3 6h3m4 0h11M3 12h10m4 0h4M3 18h5m4 0h9M6 4h4v4H6zM13 10h4v4h-4zM8 16h4v4H8z',
    filter: 'M3 5h18M6 12h12M9 19h6',
    tag: 'M3 3h9l9 9-9 9-9-9zM9 8a1 1 0 1 1-2 0 1 1 0 0 1 2 0',
    download: 'M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5',
    key: 'M14 13a5.5 5.5 0 1 0-3-3l-8 8v3h4v-3h3l1-2zM17 7h.1',
    privacy: 'M12 2 4 5v6q0 7 8 11 8-4 8-11V5zM8 12l3 3 5-6',
    theme: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 3v18m3-17v16m3-14v12',
    command: 'M9 9H6a3 3 0 1 1 3-3v12a3 3 0 1 1-3-3h12a3 3 0 1 1-3 3V6a3 3 0 1 1 3 3z',
    panel: 'M3 4h18v16H3zM15 4v16',
    photo: 'M3 4h18v16H3zM3 17l6-6 4 4 3-3 5 5M17 8h.1',
    star: 'M12 2.8l2.9 5.9 6.5 1-4.7 4.5 1.1 6.5-5.8-3-5.8 3 1.1-6.5-4.7-4.5 6.5-1z',
    search: 'M17 10.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 1 1 13 0ZM15 15l5 5',
    import: 'M12 15V3m-5 5 5-5 5 5M4 15v4q0 2 2 2h12q2 0 2-2v-4',
    close: 'M6 6l12 12M6 18 18 6',
    left: 'M15 5l-7 7 7 7',
    right: 'M9 5l7 7-7 7',
    plus: 'M5 12h14M12 5v14',
    subtract: 'M5 12h14',
    ok: 'M4.5 12.5l5 5 10-11',
    clear: 'M4 6h16M9 6V3h6v3m-9 0 1 14h10l1-14M10 10v6m4-6v6',
    undo: 'M4 4v6h6m-6 0c7-10 20-1 15 7-1 2-3 3-6 3',
    refresh: 'M20 10a8 8 0 0 0-14-3l-2 3m0-5v5h5m-5 4a8 8 0 0 0 14 3l2-3m0 5v-5h-5',
    save: 'M4 4h12l4 4v12H4zM8 4v6h7V4m-7 16v-6h8v6',
    print: 'M7 8V3h10v5M7 17H3V8h18v9h-4M7 14h10v7H7zM17 11h.5',
    guide: 'M12 3a9 9 0 1 0 0 18 9 9 0 1 0 0-18ZM9 9a3 3 0 1 1 5 2.3c-1.5 1-2 1.4-2 2.7M12 17h.1',
    eye: 'M2 12C7 3 17 3 22 12 17 21 7 21 2 12ZM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
    columns: 'M5 4h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V6q0-2 2-2ZM9 4v16m6-16v16',
    film: 'M3 4h18v16H3zM3 8h18M3 16h18M7 4v4m5-4v4m5-4v4M7 16v4m5-4v4m5-4v4',
    library: 'M4 5v14M9 5v14M14 6l5 13',
    time: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 7v5l3 2',
    link: 'M10 14a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-2 2M14 10a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l2-2',
    globe: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M3 12h18M12 3c-5 5-5 13 0 18 5-5 5-13 0-18Z',
    up: 'M12 20V4m-7 7 7-7 7 7',
    down: 'M12 4v16m-7-7 7 7 7-7',
    previous: 'M5 5v14M19 5 8 12l11 7z',
    next: 'M19 5v14M5 5l11 7-11 7z',
    reverse: 'M18 5 7 12l11 7z',
    play: 'M6 5l11 7-11 7z',
    pause: 'M8 5v14m8-14v14',
    pulse: 'M2 13h5l3-9 4 16 3-10 2 3h3',
    disk: 'M3 13l3-9h12l3 9v5q0 2-2 2H5q-2 0-2-2zM3 13h18m-4 3.5h.2M7 16.5h3',
    chart: 'M4 20h16M6 15v-4M12 15V4M18 15V8',
    activity: 'M3 19h18M4 14l5-5 4 3 7-8m-5 0h5v5',
    calibrate: 'M18.5 12a6.5 6.5 0 1 1-13 0 6.5 6.5 0 1 1 13 0ZM12 2v5M12 17v5M2 12h5M17 12h5',
    palette:
      'M21 12a9 9 0 1 0-9 9c3 0 3.5-2.2 2-4-1-1.2.2-2.7 2-2.7 3 0 5-.2 5-2.3ZM7 12h.2M9 8h.2M14 7h.2m2.8 3h.2',
    people: 'M14 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM3 20q1-5 7-5t7 5M17 5q5 3 0 6m1 4q3 1 3 5',
    person: 'M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM4 20q2-5 8-5t8 5',
    more: 'M5 12h.3m6.5 0h.3m6.5 0h.3',
    landscape: 'M2 19 10 6l4 7 3-4 5 10ZM7 11l3 2 2-2M18 4h.2',
    wildlife: 'M4 4v5l4 3M20 4v5l-4 3M4 7h4l1-4m11 4h-4l-1-4M8 11h8l-2 9h-4z',
    bird: 'M3 19c6-1 6-15 14-14l4 3-3 1q0 11-15 10ZM7 17l6-3',
    wedding: 'M13 13a5 5 0 1 1-10 0 5 5 0 1 1 10 0ZM21 13a5 5 0 1 1-10 0 5 5 0 1 1 10 0ZM10 4l2 2 2-2',
    travel: 'M4 7h16v13H4zM9 7V4h6v3M8 8v12m8-12v12',
    cosplay: 'M4 5q8 4 16 0 0 13-8 16-8-3-8-16ZM8 11l2 1m4 0 2-1m-6 5h4',
    kids: 'M20 12a8 8 0 1 1-16 0 8 8 0 1 1 16 0ZM12 4v4l2-1M8.5 11h.1m6.8 0h.1M9 15q3 3 6 0',
    pet: 'M6 17q6-12 12 0 0 4-6 2-6 2-6-2ZM4 9l.5 1M9 5v1m6-1v1m5 3-.5 1',
    event: 'M4 4h16v16H4zM4 9h16M8 3v3m8-3v3M8 14h2m4 0h2',
    sports: 'M20 12a8 8 0 1 1-16 0 8 8 0 1 1 16 0ZM4 12h16M12 4v16M7 6q6 6 0 12m10-12q-6 6 0 12',
  };
  function icon(key) {
    if (!Object.hasOwn(symbols, key)) throw Error('Unknown interface symbol: ' + key);
    const ns = 'http://www.w3.org/2000/svg',
      svg = document.createElementNS(ns, 'svg'),
      path = document.createElementNS(ns, 'path');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('focusable', 'false');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.classList.add('pcIcon');
    path.setAttribute('d', symbols[key]);
    svg.append(path);
    return svg;
  }
  function decorate(el, key, only = false) {
    if (!el || el.querySelector(':scope > .pcIcon')) return;
    if (only) {
      if (!el.hasAttribute('aria-label') && el.title) el.setAttribute('aria-label', el.title);
      el.replaceChildren(icon(key));
    } else el.prepend(icon(key));
  }
  window.PixCullUI = Object.freeze({
    icon,
    decorate,
    has: (key) => Object.hasOwn(symbols, key),
    keys: Object.freeze(Object.keys(symbols)),
  });
  function mount() {
    const root = document.body;
    const id = (s) => document.getElementById(s);
    const add = (map, only = false) => {
      for (const [name, key] of Object.entries(map)) decorate(id(name), key, only);
    };
    const page = root.dataset.surface;
    if (page === 'vertical_bulk') root.querySelector('h1 span')?.remove();
    const lang = document.documentElement.lang.slice(0, 2);
    for (const btn of root.querySelectorAll('#pixcullLangSwitch button')) {
      btn.setAttribute(
        'aria-pressed',
        String((btn.textContent.trim().toLowerCase().startsWith('en') ? 'en' : 'zh') === lang),
      );
    }
    if (
      [
        'timeline',
        'video_review',
        'admin',
        'tether',
        'library',
        'history',
        'verticals',
        'vertical_bulk',
        'disagreement',
        'privacy',
      ].includes(page)
    ) {
      const header = root.querySelector(':scope > header');
      const controls = [id('pixcullLangSwitch'), root.querySelector('.pc-theme-fab')].filter(Boolean);
      if (header && controls.length) {
        const group = document.createElement('div');
        group.className = 'pcPreferences';
        group.append(...controls);
        header.append(group);
      }
    }
    if (page === 'admin') {
      for (const [selector, key] of [
        ['#prefsCard', 'calibrate'],
        ['.card:has(#totalRuns)', 'disk'],
        ['.card:has(#axisModelsTable)', 'sliders'],
      ]) {
        decorate(root.querySelector(selector + ' h2'), key);
      }
      decorate(id('refresh'), 'refresh');
    }
    if (page === 'verticals') add({ szClose: 'close', szPrev: 'left', szNext: 'right' }, true);
    if (page === 'studio') {
      const map = {
        startWork: 'grid',
        libraryLink: 'photo',
        pastLink: 'history',
        tetherLink: 'camera',
        openCopilot: 'chat',
        openDelivery: 'check',
        privacyLink: 'privacy',
        gridView: 'grid',
        detailView: 'sliders',
        theme: 'theme',
        modelHub: 'key',
        askPhoto: 'chat',
        panelToggle: 'panel',
        presetToggle: 'palette',
        quickStyles: 'palette',
        hidePresets: 'close',
        configure: 'sliders',
        multi: 'filter',
        sets: 'layers',
        pickPair: 'compare',
        applyTag: 'tag',
        download: 'download',
        focus: 'crop',
        info: 'panel',
        pair: 'compare',
        actions: 'command',
        pickRail: 'sliders',
        verifyDelivery: 'check',
        assistantTitle: 'chat',
        proofBlank: 'check',
        undo: 'undo',
        rescan: 'refresh',
        exportEdit: 'download',
        saveEdit: 'ok',
        restoreEdit: 'undo',
        getModels: 'refresh',
        openFolder: 'folder',
        writeOut: 'download',
      };
      for (const [name, key] of Object.entries(map)) {
        if (!id(name)) continue;
        const svg = icon(key);
        svg.classList.add('studioIcon');
        id(name).prepend(svg);
      }
      document.querySelectorAll('button[data-close][aria-label],#closePanel').forEach((el) => {
        if (/^[×✕]$/.test(el.textContent.trim())) decorate(el, 'close', true);
      });
    }
    if (page === 'review') {
      add(
        {
          cmpClose: 'close',
          semSearchClearBtn: 'close',
          lbRotL: 'rotateL',
          lbRotR: 'rotateR',
          lbRotReset: 'undo',
          lbZoomToggle: 'zoom',
          lbZenToggle: 'crop',
          lbCompanionToggle: 'screen',
        },
        true,
      );
      const tourIcons = {
        search: 'search',
        keys: 'command',
        burst: 'layers',
        personal: 'calibrate',
        sheet: 'grid',
        heatmap: 'chart',
      };
      for (const label of root.querySelectorAll('#tourModal .keys[data-i18n]')) {
        const symbol = tourIcons[label.dataset.i18n.split('.').pop()];
        if (symbol) label.before(icon(symbol));
      }
      decorate(id('exportMenuBtn'), 'download');
      add(
        {
          saveViewBtn: 'star',
          exportPresetsBtn: 'download',
          importPresetsBtn: 'import',
          tourBtn: 'guide',
          kbdHelpBtn: 'command',
          shortcutsClose: 'close',
          tourClose: 'close',
          presenceClose: 'close',
          shareUrlClose: 'close',
          bucketsCloseBtn: 'close',
          lbPrev: 'left',
          lbNext: 'right',
          lbClose: 'close',
          moreReviewTools: 'more',
        },
        true,
      );
      add({
        showLibrary: 'library',
        exportZipBtn: 'download',
        exportAlongsideBtn: 'folder',
        exportEmbeddedBtn: 'disk',
        csvBtn: 'grid',
        csvStructuredBtn: 'columns',
        jsonStructuredBtn: 'layers',
        galleryBtn: 'library',
        shareLinkBtn: 'link',
        styleTrainBtn: 'palette',
        syncEventBtn: 'people',
        captionBtn: 'chat',
        lrSyncBtn: 'refresh',
        cmpZoomToggle: 'zoom',
        cmpPrev: 'left',
        newBucketBtn: 'plus',
        annNextBtn: 'next',
        batchBtn: 'sliders',
      });
      id('cmpNext')?.append(icon('right'));
      for (const [selector, key] of [
        ['#shareDetailsTitle', 'link'],
        ['#batchScoreTitle', 'sliders'],
        ['#bucketsPanel h3', 'folder'],
      ])
        decorate(root.querySelector(selector), key);
      for (const [action, glyph] of Object.entries({
        keep: 'check',
        maybe: 'time',
        cull: 'clear',
        bucket: 'folder',
        clear: 'close',
      }))
        decorate(
          root.querySelector('.bulk-btn[data-action="' + action + '"]'),
          glyph,
          action === 'clear',
        );
      const customer = id('clientPresentBtn');
      customer?.querySelector('svg')?.replaceWith(icon('eye'));
      const faces = id('lbFacesToggle');
      if (faces?.firstChild?.nodeType === Node.TEXT_NODE) faces.firstChild.replaceWith(icon('person'));
    }
    if (page === 'video_review') {
      const grade = root.querySelector('.gradewrap');
      if (grade?.firstChild?.nodeType === 3) grade.firstChild.replaceWith(icon('palette'));
      add({ bPrev: 'previous', bNext: 'next' }, true);
      for (const [name, key, shortcut] of [
        ['bJ', 'reverse', 'J'],
        ['bK', 'pause', 'K'],
        ['bL', 'play', 'L'],
      ]) {
        const button = id(name);
        if (!button) continue;
        button.setAttribute('aria-label', button.title);
        const k = document.createElement('kbd');
        k.textContent = shortcut;
        button.replaceChildren(icon(key), k);
      }
    }
    if (page === 'portfolio') add({ phLbClose: 'close', phLbNext: 'right', phLbPrev: 'left' }, true);
    document.querySelectorAll('[data-pc-icon]').forEach((el) => decorate(el, el.dataset.pcIcon));
    add({
      goBtn: 'search',
      startBtn: 'camera',
      dtColsBtn: 'columns',
      dtResetBtn: 'undo',
      refreshBtn: 'refresh',
      scan: 'folder',
    });
    const headings = {
      history: 'history',
      tether: 'camera',
      privacy: 'privacy',
      admin: 'disk',
      admin_perf: 'pulse',
      library: 'search',
      verticals: 'calibrate',
      vertical_bulk: 'layers',
      timeline: 'time',
      video_review: 'film',
      bias: 'chart',
      disagreement: 'compare',
      face_audit: 'people',
      delivery_audit: 'check',
      first_run: 'sliders',
    };
    if (Object.hasOwn(headings, page)) {
      const h = root.querySelector('h1');
      if (h) {
        if (
          ['timeline', 'video_review', 'face_audit', 'delivery_audit'].includes(page) &&
          h.firstChild.nodeType === 3
        )
          h.firstChild.textContent = h.firstChild.textContent.replace(/^[^\p{L}\p{N}]+/u, '');
        h.classList.add('pcHeading');
        decorate(h, headings[page]);
      }
    }
  }
  if (document.readyState === 'loading')
    document.addEventListener('DOMContentLoaded', mount, { once: true });
  else mount();
})();
