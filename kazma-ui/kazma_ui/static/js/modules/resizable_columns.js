/**
 * Resizable columns: one resizer for every side-by-side layout of the web UI.
 *
 * The owner, 2026-12-04: "can we make all the columns in kazma resizable?
 * like the side menus and also the chat sessions column". A layout declares
 * a column once in COLUMNS below; its template marks the column
 * (`data-col-panel="<id>"`) and puts a handle on the column's edge
 * (`<div class="col-resizer" data-col="<id>" ...>`); its CSS sizes the
 * column by the column's variable (`var(--col-<id>, <default>px)`). That is
 * all a page does: dragging (mouse, pen, touch), the keyboard, the reset,
 * the stored width and the aria values are this file's, for every page.
 *
 * - A width is the browser's own choice, kept in localStorage under one key
 *   per page and column (`kazma.col.<page>-<column>`). No server setting.
 * - Unset, a column has its layout's own width (the CSS variable's
 *   fallback): the reset (double click, Enter) forgets the stored width.
 * - The stored widths apply before first paint: base.html loads this file
 *   in <head>, and it writes one <style> of `--col-*` values at once, so a
 *   column never opens at its default and jumps.
 * - A stored value that is not a number, or is outside the column's range,
 *   is dropped and the default stands.
 * - A width is clamped to the column's min and max, and to what leaves the
 *   main area at least `mainMin` pixels, so no drag can push it off screen.
 *   A stored width is fitted to that room once the page is laid out, and
 *   again whenever a layout's box changes size (the window, a tab shown,
 *   the side menu folded); the stored value is kept for a wider window.
 * - In a right-to-left page the drag follows the layout: dragging the handle
 *   towards the column's own side narrows it, in either direction.
 * - Where a layout stacks (phone widths), its CSS hides the handle and does
 *   not read the variable; this file never measures a hidden handle.
 *
 * Keyboard (the handle is a focusable `role="separator"`): Left/Right move
 * it by STEP pixels in the direction pressed (Shift: BIG_STEP), Home and End
 * go to the column's min and max, Enter resets to the layout's own width.
 * A double click also resets.
 *
 * Gates: tests/js/test_resizable_columns.js (clamping, RTL, keyboard, a
 * broken stored value), tests/test_resizable_columns_gate.py (every
 * side-by-side layout a template declares has a handle, its CSS reads its
 * variable; planted layouts as negative controls),
 * tests/e2e/test_resizable_columns_browser.py (by the sidebar, EN and AR).
 */
(function (root) {
  'use strict';

  /**
   * Every resizable column. `cssVar` is the variable its CSS reads (always
   * with the layout's own track as the fallback, so an unset width looks as
   * the page always did). `side` is where the column sits relative to its
   * handle in the reading direction: 'start' (the column comes first) or
   * 'end'. `min`/`max` are its range in pixels; `mainMin` is the least the
   * rest of its layout keeps. A layout that stacks hides its handle there,
   * and its stacked CSS does not read the variable.
   */
  var COLUMNS = {
    // The side menu (expanded; the folded menu keeps its icon width) and the
    // chat page's session list: the shell's own columns.
    'shell-sidebar': { cssVar: '--col-shell-sidebar', min: 200, max: 480, side: 'start', mainMin: 640 },
    'chat-details': { cssVar: '--col-chat-details', min: 230, max: 480, side: 'end', mainMin: 360 },
    'chat-sessions': { cssVar: '--col-chat-sessions', min: 180, max: 480, side: 'start', mainMin: 420 },
    // Settings: the section list beside the page, and Providers' list beside
    // the open provider (its handle track, 12px, is inside mainMin).
    'settings-nav': { cssVar: '--col-settings-nav', min: 180, max: 420, side: 'start', mainMin: 600 },
    'settings-providers': { cssVar: '--col-settings-providers', min: 280, max: 900, side: 'start', mainMin: 380 },
    'ide-tree': { cssVar: '--col-ide-tree', min: 160, max: 520, side: 'start', mainMin: 320 },
    'ide-chat': { cssVar: '--col-ide-chat', min: 250, max: 700, side: 'end', mainMin: 320 },
    'documents-list': { cssVar: '--col-documents-list', min: 260, max: 760, side: 'start', mainMin: 300 },
    'xstudio-collections': { cssVar: '--col-xstudio-collections', min: 160, max: 480, side: 'start', mainMin: 320 },
    'xstudio-composer': { cssVar: '--col-xstudio-composer', min: 280, max: 1000, side: 'start', mainMin: 300 },
    'swarm-task': { cssVar: '--col-swarm-task', min: 260, max: 1000, side: 'start', mainMin: 300 },
    'swarm-workflow': { cssVar: '--col-swarm-workflow', min: 260, max: 1000, side: 'start', mainMin: 300 },
    'swarm-playground': { cssVar: '--col-swarm-playground', min: 260, max: 1000, side: 'start', mainMin: 300 },
    'swarm-workers': { cssVar: '--col-swarm-workers', min: 260, max: 1000, side: 'start', mainMin: 300 },
    'swarm-templates': { cssVar: '--col-swarm-templates', min: 260, max: 1000, side: 'start', mainMin: 300 },
    'agents-tools': { cssVar: '--col-agents-tools', min: 260, max: 1000, side: 'start', mainMin: 300 },
    'agents-runtime': { cssVar: '--col-agents-runtime', min: 260, max: 1000, side: 'start', mainMin: 300 },
  };

  var STORAGE_PREFIX = 'kazma.col.';
  var STEP = 16;
  var BIG_STEP = 64;

  /** The CSS variable a column's width is written to: `--col-ide-tree`. */
  function cssVar(id) {
    return COLUMNS[id] ? COLUMNS[id].cssVar : '';
  }

  /** The localStorage key of a column: one per page and column. */
  function storageKey(id) {
    return STORAGE_PREFIX + id;
  }

  /**
   * A stored value as a width the column may take, or null: a value that is
   * not a whole number of pixels, or that is outside [min, max], is broken
   * and the default stands.
   */
  function parseStored(id, raw) {
    var spec = COLUMNS[id];
    if (!spec || raw === null || raw === undefined) return null;
    var text = String(raw).trim();
    if (!/^\d{1,5}$/.test(text)) return null;
    var n = Number(text);
    if (!Number.isFinite(n) || n < spec.min || n > spec.max) return null;
    return n;
  }

  /**
   * The widest the column may be now: its own max, and no more than leaves
   * the rest of its layout `mainMin` pixels. `available` is the layout's
   * whole width (the column and the rest); unknown (0) means only the max.
   */
  function maxFor(id, available) {
    var spec = COLUMNS[id];
    if (!spec) return 0;
    var cap = spec.max;
    if (available > 0) cap = Math.min(cap, Math.floor(available - spec.mainMin));
    return Math.max(spec.min, cap);
  }

  /** A width held inside the column's range (and the layout's room). */
  function clampWidth(id, width, available) {
    var spec = COLUMNS[id];
    if (!spec) return 0;
    var w = Number(width);
    if (!Number.isFinite(w)) return spec.min;
    return Math.round(Math.min(maxFor(id, available), Math.max(spec.min, w)));
  }

  /**
   * How much a pointer move of `dx` screen pixels (rightwards positive)
   * widens the column. A column at the start of an LTR layout sits on the
   * left of its handle: moving right widens it. In RTL the start is on the
   * right, so moving right narrows it; a column at the end flips both.
   */
  function widthDelta(side, dir, dx) {
    var sign = dir === 'rtl' ? -1 : 1;
    if (side === 'end') sign = -sign;
    return sign * dx;
  }

  /**
   * The width a key asks for, or null when the key is not the resizer's.
   * Left/Right move the handle on screen; Home/End are the min and the max.
   * (Enter is the reset: the layout's own width, which is the CSS's.)
   */
  function keyWidth(id, key, shift, current, dir, available) {
    var spec = COLUMNS[id];
    if (!spec) return null;
    var step = shift ? BIG_STEP : STEP;
    if (key === 'ArrowRight') return clampWidth(id, current + widthDelta(spec.side, dir, step), available);
    if (key === 'ArrowLeft') return clampWidth(id, current + widthDelta(spec.side, dir, -step), available);
    if (key === 'Home') return spec.min;
    if (key === 'End') return maxFor(id, available);
    return null;
  }

  function storage() {
    try { return root.localStorage || null; } catch (e) { return null; }
  }

  function readStored(id) {
    var ls = storage();
    if (!ls) return null;
    var raw = null;
    try { raw = ls.getItem(storageKey(id)); } catch (e) { return null; }
    if (raw === null) return null;
    var n = parseStored(id, raw);
    if (n === null) {
      // Broken or out of range: drop it, so the default stands for good.
      try { ls.removeItem(storageKey(id)); } catch (e2) { /* private mode */ }
    }
    return n;
  }

  function writeStored(id, width) {
    var ls = storage();
    if (!ls) return;
    try {
      if (width === null) ls.removeItem(storageKey(id));
      else ls.setItem(storageKey(id), String(width));
    } catch (e) { /* storage full or refused: the width holds until reload */ }
  }

  // The applied widths, by column id: what the one <style> element says.
  var applied = {};

  /** The CSS text of the applied widths (html:root outranks :root). */
  function styleText() {
    var parts = [];
    Object.keys(applied).sort().forEach(function (id) {
      parts.push(cssVar(id) + ':' + applied[id] + 'px');
    });
    return parts.length ? 'html:root{' + parts.join(';') + '}' : '';
  }

  function writeStyle() {
    var doc = root.document;
    if (!doc) return;
    var el = doc.getElementById('kazma-column-widths');
    if (!el) {
      el = doc.createElement('style');
      el.id = 'kazma-column-widths';
      (doc.head || doc.documentElement).appendChild(el);
    }
    el.textContent = styleText();
  }

  function apply(id, width) {
    if (width === null) delete applied[id];
    else applied[id] = width;
    writeStyle();
  }

  /** Before first paint: every stored width that is still good. */
  function applyStored() {
    Object.keys(COLUMNS).forEach(function (id) {
      var n = readStored(id);
      if (n !== null) applied[id] = n;
    });
    writeStyle();
  }

  // ---- the handles ---------------------------------------------------------

  function panelFor(id) {
    var doc = root.document;
    return doc ? doc.querySelector('[data-col-panel="' + id + '"]') : null;
  }

  function directionOf(el) {
    try {
      var d = root.getComputedStyle(el).direction;
      if (d === 'rtl' || d === 'ltr') return d;
    } catch (e) { /* no layout */ }
    var doc = root.document;
    return doc && doc.documentElement && doc.documentElement.getAttribute('dir') === 'rtl' ? 'rtl' : 'ltr';
  }

  /**
   * The room the column shares with the rest of its layout: the layout's
   * width less the other resizable columns beside it (the IDE's tree and
   * its chat share one row). The side menu sits beside the whole window.
   */
  function availableFor(panel) {
    var host = panel && panel.parentElement;
    if (!host) return 0;
    if (panel.classList.contains('sidebar')) return root.innerWidth || 0;
    if (panel.classList.contains('chat-sidebar') && host.classList.contains('sidebar')) return root.innerWidth || 0;
    var w = host.getBoundingClientRect().width;
    var kids = host.children;
    for (var i = 0; i < kids.length; i++) {
      var k = kids[i];
      if (k !== panel && k.hasAttribute('data-col-panel')) w -= k.getBoundingClientRect().width;
    }
    return w;
  }

  function currentWidth(id, panel) {
    if (applied[id] !== undefined) return applied[id];
    var w = panel ? Math.round(panel.getBoundingClientRect().width) : 0;
    return w > 0 ? w : COLUMNS[id].min;
  }

  function isHidden(handle) {
    if (!handle.getClientRects || !handle.getClientRects().length) return true;
    return false;
  }

  function syncAria(handle) {
    var id = handle.getAttribute('data-col');
    var spec = COLUMNS[id];
    if (!spec) return;
    var panel = panelFor(id);
    var avail = availableFor(panel);
    handle.setAttribute('aria-valuemin', String(spec.min));
    handle.setAttribute('aria-valuemax', String(maxFor(id, avail)));
    handle.setAttribute('aria-valuenow', String(clampWidth(id, currentWidth(id, panel), avail)));
  }

  /** Give every handle under `scope` its role, focus and aria values. */
  function bind(scope) {
    var doc = root.document;
    if (!doc) return;
    var list = (scope || doc).querySelectorAll('.col-resizer[data-col]');
    for (var i = 0; i < list.length; i++) {
      var h = list[i];
      if (!COLUMNS[h.getAttribute('data-col')]) continue;
      if (!h.hasAttribute('role')) h.setAttribute('role', 'separator');
      if (!h.hasAttribute('aria-orientation')) h.setAttribute('aria-orientation', 'vertical');
      if (!h.hasAttribute('tabindex')) h.setAttribute('tabindex', '0');
      syncAria(h);
    }
  }

  function setWidth(id, width, persist) {
    apply(id, width);
    if (persist) writeStored(id, width);
    var doc = root.document;
    var hs = doc ? doc.querySelectorAll('.col-resizer[data-col="' + id + '"]') : [];
    for (var i = 0; i < hs.length; i++) syncAria(hs[i]);
  }

  function reset(id) {
    setWidth(id, null, true);
  }

  var drag = null;

  function onPointerDown(ev) {
    var h = ev.target && ev.target.closest ? ev.target.closest('.col-resizer[data-col]') : null;
    if (!h || (ev.button !== undefined && ev.button !== 0)) return;
    var id = h.getAttribute('data-col');
    if (!COLUMNS[id] || isHidden(h)) return;
    var panel = panelFor(id);
    if (!panel) return;
    ev.preventDefault();
    drag = {
      id: id, handle: h, startX: ev.clientX, pointerId: ev.pointerId,
      startW: Math.round(panel.getBoundingClientRect().width),
      dir: directionOf(h), avail: availableFor(panel), moved: false,
    };
    try { h.setPointerCapture(ev.pointerId); } catch (e) { /* synthetic */ }
    root.document.documentElement.classList.add('col-resizing');
    h.classList.add('is-dragging');
  }

  function onPointerMove(ev) {
    if (!drag || (drag.pointerId !== undefined && ev.pointerId !== drag.pointerId)) return;
    var dx = ev.clientX - drag.startX;
    if (!drag.moved && Math.abs(dx) < 2) return;
    drag.moved = true;
    var spec = COLUMNS[drag.id];
    var w = clampWidth(drag.id, drag.startW + widthDelta(spec.side, drag.dir, dx), drag.avail);
    setWidth(drag.id, w, false);
  }

  function onPointerUp(ev) {
    if (!drag) return;
    if (ev && drag.pointerId !== undefined && ev.pointerId !== undefined && ev.pointerId !== drag.pointerId) return;
    var d = drag;
    drag = null;
    root.document.documentElement.classList.remove('col-resizing');
    d.handle.classList.remove('is-dragging');
    if (d.moved && applied[d.id] !== undefined) setWidth(d.id, applied[d.id], true);
  }

  function onKeyDown(ev) {
    var h = ev.target && ev.target.closest ? ev.target.closest('.col-resizer[data-col]') : null;
    if (!h) return;
    var id = h.getAttribute('data-col');
    if (!COLUMNS[id] || isHidden(h)) return;
    if (ev.key === 'Enter') { ev.preventDefault(); reset(id); return; }
    var panel = panelFor(id);
    var avail = availableFor(panel);
    var cur = clampWidth(id, currentWidth(id, panel), avail);
    var w = keyWidth(id, ev.key, !!ev.shiftKey, cur, directionOf(h), avail);
    if (w === null) return;
    ev.preventDefault();
    setWidth(id, w, true);
  }

  function onDblClick(ev) {
    var h = ev.target && ev.target.closest ? ev.target.closest('.col-resizer[data-col]') : null;
    if (!h || !COLUMNS[h.getAttribute('data-col')]) return;
    ev.preventDefault();
    reset(h.getAttribute('data-col'));
  }

  /**
   * Hold every stored width inside the room its layout has now. A width
   * stored on a wide monitor would squeeze the other column to nothing on a
   * laptop: it is applied as the most the room allows (the stored value is
   * kept, and comes back when there is room again). A layout that is not
   * shown (a hidden tab, width 0) is left until it is.
   *
   * The column being dragged is the pointer's, not the stored value's: its
   * drag resizes its layout's box, the box's observer asks for a fit, and a
   * fit to the stored width would put the last drag's width back every
   * frame (the owner, 2026-12-05: the first drag took, every later one
   * shook in place). Its width is stored when the drag ends.
   */
  function fitToRoom() {
    Object.keys(COLUMNS).forEach(function (id) {
      if (drag && drag.id === id) return;
      var stored = readStored(id);
      if (stored === null) return;
      var panel = panelFor(id);
      if (!panel) return;
      var fit = clampWidth(id, stored, availableFor(panel));
      if (fit !== applied[id]) apply(id, fit);
    });
  }

  function refresh() {
    fitToRoom();
    bind();
  }

  // Each layout's box: when it changes size (the window, a tab shown, the
  // side menu folded), its columns are fitted again.
  var watchedHosts = typeof WeakSet === 'function' ? new WeakSet() : null;
  var sizeObserver = null;
  function watchHosts() {
    if (!root.ResizeObserver || !watchedHosts) return;
    if (!sizeObserver) sizeObserver = new root.ResizeObserver(queueRefresh);
    var panels = root.document.querySelectorAll('[data-col-panel]');
    for (var i = 0; i < panels.length; i++) {
      var host = panels[i].parentElement;
      if (host && !watchedHosts.has(host)) {
        watchedHosts.add(host);
        sizeObserver.observe(host);
      }
    }
  }

  var refreshQueued = false;
  function queueRefresh() {
    if (refreshQueued) return;
    refreshQueued = true;
    var run = function () { refreshQueued = false; refresh(); watchHosts(); };
    if (root.requestAnimationFrame) root.requestAnimationFrame(run);
    else root.setTimeout(run, 0);
  }

  /** True when a mutation brought a handle in (soft navigation's swap). */
  function bringsHandle(mutations) {
    for (var i = 0; i < mutations.length; i++) {
      var added = mutations[i].addedNodes || [];
      for (var j = 0; j < added.length; j++) {
        var n = added[j];
        if (n.nodeType !== 1) continue;
        if ((n.matches && n.matches('.col-resizer')) || (n.querySelector && n.querySelector('.col-resizer'))) return true;
      }
    }
    return false;
  }

  /** A handle that gets focus reads its column again (it may have been hidden when bound). */
  function onFocusIn(ev) {
    var h = ev.target && ev.target.closest ? ev.target.closest('.col-resizer[data-col]') : null;
    if (h && COLUMNS[h.getAttribute('data-col')]) syncAria(h);
  }

  function start() {
    var doc = root.document;
    if (!doc || !doc.addEventListener) return;
    applyStored();
    doc.addEventListener('pointerdown', onPointerDown);
    doc.addEventListener('pointermove', onPointerMove);
    doc.addEventListener('pointerup', onPointerUp);
    doc.addEventListener('pointercancel', onPointerUp);
    // A capture lost without a pointerup (the window lost focus, the handle
    // was swapped out) ends the drag too: no drag is left open.
    doc.addEventListener('lostpointercapture', onPointerUp, true);
    doc.addEventListener('keydown', onKeyDown);
    doc.addEventListener('dblclick', onDblClick);
    doc.addEventListener('focusin', onFocusIn);
    root.addEventListener('resize', queueRefresh);
    var watch = function () {
      refresh();
      watchHosts();
      // A page reached by the sidebar brings its handles in a swap: bind
      // them. Only a swap that brings a handle counts: a streaming reply
      // adds nodes every frame and must not make every frame measure.
      if (root.MutationObserver) {
        new root.MutationObserver(function (mutations) {
          if (bringsHandle(mutations)) queueRefresh();
        }).observe(doc.body, { childList: true, subtree: true });
      }
    };
    if (doc.readyState === 'loading') doc.addEventListener('DOMContentLoaded', watch);
    else watch();
  }

  var api = {
    COLUMNS: COLUMNS,
    STEP: STEP,
    BIG_STEP: BIG_STEP,
    cssVar: cssVar,
    storageKey: storageKey,
    parseStored: parseStored,
    maxFor: maxFor,
    clampWidth: clampWidth,
    widthDelta: widthDelta,
    keyWidth: keyWidth,
    readStored: readStored,
    styleText: function () { return styleText(); },
    applyStored: applyStored,
    setWidth: setWidth,
    reset: reset,
    bind: bind,
    fitToRoom: fitToRoom,
  };

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  } else if (root) {
    if (root.KazmaColumns) return;  // loaded once per page (base.html's <head>)
    root.KazmaColumns = api;
    start();
  }
})(typeof window !== 'undefined' ? window : this);
