/* The Memory page's map, drawn with Cytoscape.js (queue item 27, 2026-12-14).
 *
 * The owner chose the design (the prototype in G:\KazmaGraphSpike\proto):
 * "Rings" by default -- you in the centre, the major things on a ring, each
 * smaller thing in its major's sector -- and "Organic" (a force layout) as
 * the second; a thing and what it touches come forward on hover; and eight
 * effects, each with a switch in the Effects menu: bloom on open, hover
 * lift, turn the ring, new facts pulse, watch it grow, how are these
 * connected, ring guides, photo and icons.
 *
 * This file is the drawing only. The model (the things and facts, the
 * filters, the details panel and every clean-up action) stays in
 * memory_console.js, which hands the map its things (`setGraph`) and the
 * marks to show (`setMarks`), and hears taps, hovers and drags back through
 * the callbacks it passes to `create`.
 *
 * Colours are the theme's tokens, resolved by memory_console.js for the
 * theme on screen; words come from the catalog (window.kazmaT).
 *
 * The library is vendored (static/vendor/cytoscape, scripts/vendor_cytoscape.py)
 * and loaded here, once, from this server only.
 */
(function () {
  'use strict';

  var CY_SRC = '/static/vendor/cytoscape/cytoscape.min.js?v=3.35.1';
  var DAY = 86400000;
  // How long a fact counts as new: learned within the week before the newest.
  var NEW_SPAN = 7 * DAY;
  // The new-facts pulse beats this many times, then rests (no idle animation).
  var PULSE_BEATS = 6;
  var LANE = 46;

  function _w(key, fallback, vars) {
    if (typeof window.kazmaT === 'function') return window.kazmaT(key, fallback, vars);
    var text = fallback;
    if (vars) for (var k in vars) text = text.split('{' + k + '}').join(String(vars[k]));
    return text;
  }

  function reducedMotion() {
    try { return !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches); }
    catch (e) { return false; }
  }

  // Load the vendored library once (a page visit by the sidebar runs this
  // file again; the library stays).
  var _loading = null;
  function ready() {
    if (window.cytoscape) return Promise.resolve(window.cytoscape);
    if (_loading) return _loading;
    _loading = new Promise(function (resolve, reject) {
      var s = document.createElement('script');
      s.src = CY_SRC;
      s.async = true;
      s.onload = function () { window.cytoscape ? resolve(window.cytoscape) : reject(new Error('cytoscape')); };
      s.onerror = function () { _loading = null; reject(new Error('cytoscape')); };
      document.head.appendChild(s);
    });
    return _loading;
  }

  function withAlpha(hex, a) {
    var m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(String(hex || '').trim());
    if (!m) return hex;
    return 'rgba(' + parseInt(m[1], 16) + ',' + parseInt(m[2], 16) + ',' + parseInt(m[3], 16) + ',' + a + ')';
  }

  // Icons: a line drawing per kind, in the card colour on the dot (8. photo
  // and icons). Built at draw time from the theme, so they follow it.
  var ICON_PATHS = {
    person: '<circle cx="12" cy="8" r="3.6"/><path d="M5 20c0-3.6 3.1-5.6 7-5.6s7 2 7 5.6"/>',
    project: '<path d="M3.5 7.5h6l2 2h9v9.5h-17z"/>',
    location: '<path d="M12 20.5s-6.5-6-6.5-11a6.5 6.5 0 0 1 13 0c0 5-6.5 11-6.5 11z"/><circle cx="12" cy="9.5" r="2.3"/>',
    tool: '<circle cx="12" cy="12" r="3.2"/><path d="M12 3.5v3M12 17.5v3M3.5 12h3M17.5 12h3M6 6l2.1 2.1M15.9 15.9 18 18M6 18l2.1-2.1M15.9 8.1 18 6"/>',
    concept: '<path d="M9.5 17.5h5M10.5 20.5h3"/><path d="M12 3.5a5.6 5.6 0 0 0-3.6 9.9c.7.6 1.1 1.4 1.1 2.4h5c0-1 .4-1.8 1.1-2.4A5.6 5.6 0 0 0 12 3.5z"/>',
    organization: '<rect x="5.5" y="3.5" width="13" height="17" rx="1"/><path d="M9 7.5h1.5M13.5 7.5H15M9 11.5h1.5M13.5 11.5H15M10.5 20.5v-4h3v4"/>',
    event: '<rect x="3.5" y="5.5" width="17" height="15" rx="2"/><path d="M3.5 10h17M8 3.5v4M16 3.5v4"/>',
    entity: '<circle cx="12" cy="12" r="3"/>',
  };
  function svgUri(body) { return 'data:image/svg+xml;utf8,' + encodeURIComponent(body); }
  function iconUri(kind, ink) {
    return svgUri('<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="' + ink +
      '" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' + (ICON_PATHS[kind] || ICON_PATHS.entity) + '</svg>');
  }
  // The hub without a photo: the account's initial on the hub's colour.
  function initialUri(letter, fill, ink, font) {
    var esc = String(letter || '').replace(/[&<>"]/g, '');
    var face = String(font || '').replace(/"/g, "'");
    return svgUri('<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100" viewBox="0 0 100 100"><rect width="100" height="100" fill="' + fill +
      '"/><text x="50" y="50" dy=".35em" text-anchor="middle" font-family="' + face + '" font-size="52" font-weight="700" fill="' +
      ink + '">' + esc + '</text></svg>');
  }

  function fold(s) {
    return typeof window.kazmaSearchFold === 'function' ? window.kazmaSearchFold(s) : String(s || '').toLowerCase();
  }

  function create(opts) {
    var container = opts.container;
    var guides = opts.guides;
    var badge = opts.badge;
    var hintEl = opts.hint;
    var theme = opts.theme();
    var cy = null;
    var layoutName = 'rings';
    var ringFocus = null, ringGeo = null, rankInfo = { hub: null, majors: [], r2: 0, r3: 0, lanes: 1 };
    var pinned = {};            // id -> {x, y}: a dot the person placed stays there
    var userView = false;       // the person moved or zoomed the map
    var runToken = 0, running = false, currentLayout = null;  // the layout in progress (settled when none)
    var blooming = false, growing = false;
    var marks = {};
    var fx = { bloom: true, lift: true, turn: true, pulse: true, path: false, guides: true, photo: true };
    var hubPhoto = '', hubInitial = '';
    var pulseTimer = 0, pulseLeft = 0, dashTimer = 0, growRaf = 0;
    var timers = [];
    var pathA = null, pathEls = null;
    var labelFont = 'sans-serif';
    var destroyed = false;

    // A layout or a turn begins: the one before it stops where it is. The
    // returned function ends it (once; a later run has taken over if the
    // token moved on). A run that never reports its end ends anyway.
    function beginRun(layout) {
      // The moves still under way jump to their end (a layout's own stop()
      // can leave a dot's queued move behind, and the dot never arrives).
      if (currentLayout) cy.nodes().not(cy.nodes('[?recent]')).stop(true, true);
      currentLayout = layout || null;
      var tk = ++runToken;
      running = true;
      var ended = false;
      var end = function () {
        if (ended || tk !== runToken) return false;
        ended = true;
        running = false;
        currentLayout = null;
        return true;
      };
      later(function () { if (end()) { drawGuides(); startPulse(); } }, 5000);
      return end;
    }
    function later(fn, ms) { var t = setTimeout(function () { timers = timers.filter(function (x) { return x !== t; }); if (!destroyed) fn(); }, ms); timers.push(t); return t; }
    function motion() { return !reducedMotion(); }

    try {
      var ff = getComputedStyle(container).fontFamily;
      if (ff && ff.indexOf('var(') < 0) labelFont = ff;
    } catch (e) { /* default */ }

    cy = window.cytoscape({
      container: container,
      minZoom: 0.15,
      maxZoom: 4,
      wheelSensitivity: 0.35,
      boxSelectionEnabled: false,
      autounselectify: true,
      style: [],
    });
    cy.style(styleFor(theme));

    // ── Data ────────────────────────────────────────────────────────────

    function kindOf(p) {
      if (p.isHub) return 'hub';
      if (p.isEpisode) return 'episode';
      if (p.isBlob) return 'blob';
      return ICON_PATHS[p.type] ? p.type : 'entity';
    }

    function colorFor(p) {
      if (p.isEpisode) return theme.secondary;
      return opts.nodeColor(p);
    }

    // The ranks: you (1), the major things (2) -- marked, or when none is
    // marked the hub's five most connected neighbours -- and the rest (3).
    function rankNodes(pts, edges) {
      var hub = null, i;
      for (i = 0; i < pts.length && !hub; i++) if (pts[i].isHub && String(pts[i].id).toLowerCase() === 'user') hub = pts[i];
      for (i = 0; i < pts.length && !hub; i++) if (pts[i].isHub) hub = pts[i];
      var degree = {};
      edges.forEach(function (ed) {
        degree[ed.sourceId] = (degree[ed.sourceId] || 0) + 1;
        degree[ed.targetId] = (degree[ed.targetId] || 0) + 1;
      });
      var majors = pts.filter(function (p) { return p !== hub && p.isMajor && !p.isHub; });
      var auto = false;
      if (!majors.length && hub) {
        var near = {};
        edges.forEach(function (ed) {
          if (ed.sourceId === hub.id) near[ed.targetId] = true;
          if (ed.targetId === hub.id) near[ed.sourceId] = true;
        });
        majors = pts.filter(function (p) {
          return near[p.id] && !p.isValue && !p.isVirtual && !p.isEpisode && !p.isBlob && (degree[p.id] || 0) >= 3;
        }).sort(function (a, b) { return (degree[b.id] || 0) - (degree[a.id] || 0); }).slice(0, 5);
        auto = true;
      }
      var majorSet = {};
      majors.forEach(function (m) { majorSet[m.id] = true; });
      var maxBc = 1;
      pts.forEach(function (p) { maxBc = Math.max(maxBc, p.beliefCount || 1); });
      pts.forEach(function (p) {
        p.degree = degree[p.id] || 0;
        p.rank = p === hub ? 1 : (majorSet[p.id] ? 2 : 3);
        p.autoMajor = auto && p.rank === 2;
        var share = Math.sqrt((p.beliefCount || 1) / maxBc);
        var size;
        if (p.rank === 1) size = 52;
        else if (p.rank === 2) size = 26 + 10 * share;
        else if (p.isBlob) size = 10;
        else if (p.isEpisode) size = 12;
        else size = 12 + 10 * share;
        p.r = size / 2;
      });
      return { hub: hub ? hub.id : null, majors: majors.map(function (m) { return m.id; }) };
    }

    function elementsFor(pts, edges) {
      var ink = theme.card;
      var els = [];
      var newest = 0;
      edges.forEach(function (ed) { if (ed.t > newest) newest = ed.t; });
      var firstSeen = {};
      edges.forEach(function (ed) {
        if (!ed.t) return;
        [ed.sourceId, ed.targetId].forEach(function (id) {
          if (!firstSeen[id] || ed.t < firstSeen[id]) firstSeen[id] = ed.t;
        });
      });
      pts.forEach(function (p) {
        var kind = kindOf(p);
        var size = p.r * 2;
        els.push({ group: 'nodes', data: {
          id: String(p.id), name: opts.displayName(p), label: labelFor(p), notes: (p.notes || []).length,
          notesText: fold((p.notes || []).map(function (nt) { return nt.text; }).join(' ')),
          kind: kind, type: p.type || 'entity',
          hub: p.rank === 1, major: p.rank === 2, rank: p.rank, size: size, sizeLift: size * 1.32,
          color: colorFor(p), icon: kind === 'hub' ? hubImage() : iconUri(ICON_PATHS[kind] ? kind : 'entity', ink),
          episode: kind === 'episode', blob: kind === 'blob',
          stakes: !!p.isHighStakes, isolated: !!p.isolated,
          recent: p.rank !== 1 && !!firstSeen[p.id] && newest > 0 && firstSeen[p.id] >= newest - NEW_SPAN,
          t: firstSeen[p.id] || 0,
        } });
      });
      edges.forEach(function (ed, idx) {
        els.push({ group: 'edges', data: {
          id: 'e' + idx, idx: idx, source: String(ed.sourceId), target: String(ed.targetId),
          label: opts.predicateWord(ed.fullLabel || ed.label || ''), ptype: ed.type || 'set',
          conf: Number(ed.confidence) || 0.5, old: !!ed.superseded, t: ed.t || 0,
        } });
      });
      return els;
    }

    // A dot's label: its name, and under it how many notes it holds.
    function labelFor(p) {
      var name = opts.displayName(p);
      var n = (p.notes || []).length;
      if (!n) return name;
      if (name.length > 28) name = name.slice(0, 27) + '…';
      return name + '\n' + opts.notesWord(n);
    }

    function hubImage() {
      if (hubPhoto) return hubPhoto;
      return initialUri(hubInitial, theme.hub, theme.card, labelFont);
    }

    var _pts = [], _edges = [];

    // Hand the map its things. A rename only changes names; anything else
    // places the map again (a dot the person placed keeps its place).
    function setGraph(pts, edges, o) {
      o = o || {};
      _pts = pts; _edges = edges;
      var info = rankNodes(pts, edges);
      rankInfo.hub = info.hub; rankInfo.majors = info.majors;
      var els = elementsFor(pts, edges);
      var first = cy.nodes().empty();
      stopPulse();
      clearPath(false);
      // Moves under way end first: a dot removed while it moves and added
      // again under its id would never be moved again (Cytoscape keeps the
      // removed one in its running set).
      cancelBloom();
      cy.elements().stop(true, true);
      cy.batch(function () {
        var want = {};
        els.forEach(function (el) { want[el.data.id] = el; });
        cy.elements().forEach(function (el) { if (!want[el.id()]) el.remove(); });
        els.forEach(function (el) {
          var have = cy.getElementById(el.data.id);
          if (have.nonempty() && el.group === 'edges' &&
              (have.data('source') !== el.data.source || have.data('target') !== el.data.target)) {
            have.remove();
            have = cy.collection();
          }
          if (have.nonempty()) have.data(el.data);
          else { cy.add(el); if (el.group === 'nodes') fresh[el.data.id] = true; }
        });
        cy.nodes().toggleClass('iconed', fx.photo);
      });
      pts.forEach(function (p) { if (pinned[p.id]) cy.getElementById(String(p.id)).position(pinned[p.id]); });
      applyMarks();
      if (o.labelsOnly) { startPulse(); return; }
      run(layoutName, { first: first, fit: first });
    }

    // ── Layouts ─────────────────────────────────────────────────────────

    // Rings: the hub at the centre, the major things on the inner ring, each
    // other thing in its major's sector on up to four lanes. A turned ring
    // (3. turn the ring) puts one major at the top and gives it more room.
    function ringLayout(focusId) {
      var hubId = rankInfo.hub;
      var majors = rankInfo.majors.map(function (id) { return cy.getElementById(String(id)); })
        .filter(function (n) { return n.nonempty(); });
      majors.sort(function (a, b) { return b.degree() - a.degree() || (a.id() < b.id() ? -1 : 1); });
      var M = Math.max(1, majors.length);
      var groupOf = {};
      _pts.forEach(function (p) {
        if (p.groupParentId && p.groupParentId !== p.id && cy.getElementById(String(p.groupParentId)).nonempty()) groupOf[p.id] = p;
      });
      var majorIds = {};
      majors.forEach(function (m) { majorIds[m.id()] = true; });
      var minors = cy.nodes().filter(function (n) { return n.id() !== hubId && !majorIds[n.id()] && !groupOf[n.id()]; });
      var byMajor = {};
      majors.forEach(function (m) { byMajor[m.id()] = []; });
      var loose = [];
      minors.sort(function (a, b) { return b.degree() - a.degree() || (a.id() < b.id() ? -1 : 1); }).forEach(function (n) {
        var count = {};
        n.connectedEdges().forEach(function (e) {
          var o = e.source().id() === n.id() ? e.target().id() : e.source().id();
          if (majorIds[o]) count[o] = (count[o] || 0) + 1;
        });
        var best = null, most = 0;
        Object.keys(count).forEach(function (k) {
          if (count[k] > most || (count[k] === most && best && cy.getElementById(k).degree() > cy.getElementById(best).degree())) { most = count[k]; best = k; }
        });
        if (best) byMajor[best].push(n); else loose.push(n);
      });
      loose.forEach(function (n, i) { if (majors.length) byMajor[majors[i % M].id()].push(n); });
      var most = 1;
      Object.keys(byMajor).forEach(function (k) { most = Math.max(most, byMajor[k].length); });
      var lanes = Math.max(1, Math.min(4, Math.ceil(most / 10)));
      var R2 = Math.max(170, M * 26, (M * 160) / (2 * Math.PI));
      var R3 = R2 + 120 + Math.min(most, 40) * 4;
      var weights = majors.map(function (m) { return m.id() === focusId ? 2.3 : 1; });
      var total = weights.reduce(function (a, b) { return a + b; }, 0) || 1;
      var spans = weights.map(function (w) { return (2 * Math.PI * w) / total; });
      var fi = -1;
      majors.forEach(function (m, i) { if (m.id() === focusId) fi = i; });
      function before(i) { return spans.slice(0, i).reduce(function (a, b) { return a + b; }, 0); }
      var start = -Math.PI / 2 - (fi >= 0 ? before(fi) + spans[fi] / 2 : (spans[0] || 0) / 2);
      var pos = {}, sectors = [];
      if (hubId) pos[hubId] = { x: 0, y: 0 };
      majors.forEach(function (m, i) {
        var a0 = start + before(i), a1 = a0 + spans[i], a = (a0 + a1) / 2;
        pos[m.id()] = { x: R2 * Math.cos(a), y: R2 * Math.sin(a) };
        sectors.push({ a0: a0, a1: a1, color: opts.typeColor(m.data('type')) });
        var kids = byMajor[m.id()];
        var span = spans[i] * 0.86;
        kids.forEach(function (k, j) {
          var f = kids.length === 1 ? 0.5 : j / (kids.length - 1);
          var ang = a - span / 2 + span * f;
          var r = R3 + (j % lanes) * LANE;
          pos[k.id()] = { x: r * Math.cos(ang), y: r * Math.sin(ang) };
        });
      });
      if (!majors.length) {
        // Nothing to hang the rest on: one ring around the centre.
        minors.forEach(function (n, i) {
          var ang = -Math.PI / 2 + (i * 2 * Math.PI) / Math.max(1, minors.length);
          pos[n.id()] = { x: R2 * Math.cos(ang), y: R2 * Math.sin(ang) };
        });
      }
      // A grouped thing orbits its parent at its tier's distance.
      var orbit = {};
      Object.keys(groupOf).forEach(function (id) {
        var p = groupOf[id];
        var parentPos = pos[p.groupParentId] || pinned[p.groupParentId] || { x: 0, y: 0 };
        orbit[p.groupParentId] = (orbit[p.groupParentId] || 0) + 1;
        var ang = orbit[p.groupParentId] * 2.39996;
        var dist = 60 + (p.tier >= 0 ? p.tier : 1) * 34;
        pos[id] = { x: parentPos.x + Math.cos(ang) * dist, y: parentPos.y + Math.sin(ang) * dist };
      });
      Object.keys(pinned).forEach(function (id) { if (pos[id] || cy.getElementById(id).nonempty()) pos[id] = pinned[id]; });
      rankInfo.r2 = R2; rankInfo.r3 = R3; rankInfo.lanes = lanes;
      return { positions: pos, geo: { R2: R2, R3: R3, lanes: lanes, sectors: sectors } };
    }

    function inViewCount() {
      var w = container.clientWidth, h = container.clientHeight, k = 0;
      cy.nodes().forEach(function (n) {
        var p = n.renderedPosition();
        if (p.x >= 0 && p.y >= 0 && p.x <= w && p.y <= h) k++;
      });
      return k;
    }

    function settleDone(o, end) {
      if (!end()) return;
      if (fitMatchesNext) {
        fitMatchesNext = false;
        fitMatches();
      } else if (cy.nodes().nonempty() && inViewCount() === 0) {
        // A filter left nothing where the view is: show what is drawn.
        cy.fit(cy.elements(), 30);
      } else if (o && o.fit && !userView) {
        if (container.clientWidth < 640 && cy.nodes('[?hub], [?major]').nonempty()) {
          cy.fit(cy.nodes('[?hub], [?major]'), 36);
        } else {
          cy.fit(cy.elements(), 30);
        }
      }
      drawGuides();
      startPulse();
      opts.onSettled && opts.onSettled();
    }

    // A bloom cut short by a new layout: everything shows at once.
    var bloomId = 0;
    function cancelBloom() {
      if (!blooming) return;
      bloomId++;
      blooming = false;
      cy.elements().stop(true, false);
      cy.elements().removeStyle('opacity');
    }

    function run(name, o) {
      o = o || {};
      cancelBloom();
      layoutName = name;
      opts.onLayout && opts.onLayout(name);
      stopPulse();
      hideGuides();
      if (cy.nodes().empty()) { drawGuides(); return; }
      var animate = motion() && !o.first;
      if (name === 'rings') {
        if (!o.keepFocus) ringFocus = null;
        var r = ringLayout(ringFocus);
        ringGeo = r.geo;
        if (o.first && fx.bloom && motion()) {
          var endBloom = beginRun(null);
          bloom(r.positions, function () { settleDone(o, endBloom); });
          return;
        }
        var endRings = beginRun({});
        place(r.positions, animate ? 650 : 0, function () { settleDone(o, endRings); });
      } else {
        ringGeo = null;
        // A grouped thing stays near its parent: a hidden spring for the layout only.
        var springs = cy.collection();
        _pts.forEach(function (p) {
          if (p.groupParentId && cy.getElementById(String(p.groupParentId)).nonempty() && cy.getElementById(String(p.id)).nonempty()) {
            springs = springs.union(cy.add({ group: 'edges', classes: 'grp', data: { id: 'grp:' + p.id, source: String(p.id), target: String(p.groupParentId) } }));
          }
        });
        var locked = cy.nodes().filter(function (n) { return !!pinned[n.id()]; });
        locked.lock();
        var lc = cy.layout({ name: 'cose', animate: animate ? 'end' : false, animationDuration: 650, animationEasing: 'ease-in-out-cubic',
          randomize: false, nodeRepulsion: function () { return 9000; }, idealEdgeLength: function (e) { return e.hasClass('grp') ? 40 : 70; },
          edgeElasticity: function (e) { return e.hasClass('grp') ? 200 : 100; }, gravity: 0.3, numIter: 1200,
          nodeDimensionsIncludeLabels: true, componentSpacing: 60, fit: false, padding: 30 });
        var endCose = beginRun(lc);
        lc.one('layoutstop', function () {
          springs.remove();
          locked.unlock();
          settleDone(Object.assign({}, o, { fit: o.fit || !userView }), endCose);
        });
        lc.run();
      }
    }

    // 1. Bloom: the map opens from you, the major things first, then the
    // rest around the ring in order, then the lines.
    function bloom(pos, done) {
      blooming = true;
      var id = ++bloomId;
      var hub = cy.nodes('[?hub]');
      cy.batch(function () { cy.nodes().forEach(function (n) { n.position(pos[n.id()] || n.position()); }); });
      if (!userView) {
        if (container.clientWidth < 640 && cy.nodes('[?hub], [?major]').nonempty()) cy.fit(cy.nodes('[?hub], [?major]'), 36);
        else cy.fit(cy.elements(), 30);
      }
      var c = hub.nonempty() ? pos[hub.id()] : { x: 0, y: 0 };
      var majors = cy.nodes('[?major]');
      var rest = cy.nodes().not(majors).not(hub).sort(function (a, b) {
        var pa = pos[a.id()] || c, pb = pos[b.id()] || c;
        return Math.atan2(pa.y - c.y, pa.x - c.x) - Math.atan2(pb.y - c.y, pb.x - c.x);
      });
      cy.batch(function () {
        cy.nodes().not(hub).forEach(function (n) { if (!pinned[n.id()]) n.position({ x: c.x, y: c.y }); n.style('opacity', 0); });
        cy.edges().style('opacity', 0);
      });
      majors.forEach(function (m, i) {
        m.delay(80 + i * 40).animate({ position: pos[m.id()] || m.position(), style: { opacity: 1 } }, { duration: 640, easing: 'ease-out-cubic' });
      });
      var SPAN = 950;
      rest.forEach(function (n, i) {
        n.delay(520 + Math.round((i * SPAN) / Math.max(1, rest.length)))
          .animate({ position: pos[n.id()] || n.position(), style: { opacity: 1 } }, { duration: 560, easing: 'ease-out-cubic' });
      });
      later(function () { if (id === bloomId) cy.edges().animate({ style: { opacity: 1 } }, { duration: 600 }); }, 760);
      later(function () {
        if (id !== bloomId) return;
        cy.elements().stop(true, true);
        cy.batch(function () {
          cy.nodes().forEach(function (n) { if (pos[n.id()]) n.position(pos[n.id()]); });
          cy.elements().removeStyle('opacity');
        });
        blooming = false;
        applyMarks();
        done();
      }, 520 + SPAN + 700);
    }

    // 3. Turn the ring: a major thing comes to the top, its sector opens.
    function turnTo(id) {
      if (layoutName !== 'rings') return;
      ringFocus = id;
      hideGuides();
      var r = ringLayout(id);
      ringGeo = r.geo;
      var end = beginRun({});
      place(r.positions, motion() ? 800 : 0, function () { if (end()) drawGuides(); });
    }

    // Move the dots to *pos* over *ms* (0: at once), then *done*. A dot
    // added in this round is put in place, never moved: Cytoscape keeps a
    // removed dot's move in its running set, and a dot added again under
    // its id would wait behind it forever.
    var fresh = {};
    function place(pos, ms, done) {
      cy.nodes().forEach(function (n) {
        var to = pos[n.id()];
        if (!to) return;
        if (!ms || fresh[n.id()]) n.position(to);
        else n.animate({ position: to }, { duration: ms, easing: 'ease-in-out-cubic' });
      });
      fresh = {};
      if (!ms) { done(); return; }
      later(done, ms + 40);
    }

    // ── Marks: what is chosen, hovered, picked, searched ───────────────

    // The console's marks; the hover is the map's own and stays.
    function setMarks(m) {
      var hover = marks.hover;
      marks = m || {};
      marks.hover = hover;
      applyMarks();
    }

    function applyMarks() {
      if (blooming || growing) return;
      cy.batch(function () {
        cy.elements().removeClass('faded hl sel ops-src ops-tgt ops-edge belief qpath isolated-dim match');
        if (marks.src) cy.getElementById(String(marks.src)).addClass('ops-src');
        if (marks.tgt) cy.getElementById(String(marks.tgt)).addClass('ops-tgt');
        if (marks.src && marks.tgt) {
          cy.getElementById(String(marks.src)).edgesWith(cy.getElementById(String(marks.tgt))).addClass('ops-edge');
        }
        if (marks.qpath) {
          cy.nodes().forEach(function (n) { if (marks.qpath[n.id()]) n.addClass('qpath'); });
          cy.edges().forEach(function (e) { if (marks.qpath[e.source().id()] && marks.qpath[e.target().id()]) e.addClass('qpath'); });
        }
        cy.nodes('[?isolated]').addClass('isolated-dim');
        if (marks.search) {
          cy.nodes().forEach(function (n) {
            if (fold(n.data('name')).indexOf(marks.search) >= 0 || n.data('notesText').indexOf(marks.search) >= 0) n.addClass('match');
          });
        }
        var focus = null;
        if (marks.edgeIdx != null && marks.edgeIdx >= 0) {
          var e = cy.getElementById('e' + marks.edgeIdx);
          if (e.nonempty()) focus = e.union(e.connectedNodes());
          e.addClass('sel');
        } else if (marks.subj && marks.obj) {
          var a = cy.getElementById(String(marks.subj)), b = cy.getElementById(String(marks.obj));
          var be = a.edgesWith(b);
          be.addClass('belief');
          focus = a.union(b).union(be);
        }
        var sel = marks.selected ? cy.getElementById(String(marks.selected)) : cy.collection();
        sel.addClass('sel');
        var hov = marks.hover ? cy.getElementById(String(marks.hover)) : cy.collection();
        var center = sel.nonempty() ? sel : hov;
        if (center.nonempty()) focus = (focus || cy.collection()).union(center.closedNeighborhood());
        if (pathEls) focus = pathEls.union(pathA || cy.collection());
        if (focus && focus.nonempty()) {
          cy.elements().addClass('faded');
          focus.removeClass('faded');
          focus.edges().addClass('hl');
          focus.nodes().addClass('hl');
        }
      });
    }

    function hoverStart(n) {
      if (blooming || growing) return;
      cy.nodes('.lift').removeClass('lift');
      if (fx.lift) n.addClass('lift');
      if (!marks.selected && !pathEls && !fx.path) { marks.hover = n.id(); applyMarks(); }
    }
    function hoverEnd(n) {
      n.removeClass('lift');
      if (marks.hover) { marks.hover = null; applyMarks(); }
    }

    // ── Events ──────────────────────────────────────────────────────────

    cy.on('mouseover', 'node', function (e) {
      hoverStart(e.target);
      container.style.cursor = 'pointer';
      opts.onHover && opts.onHover('node', e.target.id(), e.renderedPosition || e.target.renderedPosition());
    });
    cy.on('mouseout', 'node', function (e) {
      hoverEnd(e.target);
      container.style.cursor = '';
      opts.onHoverOut && opts.onHoverOut();
    });
    cy.on('mouseover', 'edge', function (e) {
      if (e.target.hasClass('grp')) return;
      container.style.cursor = 'pointer';
      opts.onHover && opts.onHover('edge', e.target.data('idx'), e.renderedPosition);
    });
    cy.on('mouseout', 'edge', function () {
      container.style.cursor = '';
      opts.onHoverOut && opts.onHoverOut();
    });
    cy.on('tap', 'node', function (e) {
      if (blooming || growing) return;
      var n = e.target;
      var shift = !!(e.originalEvent && e.originalEvent.shiftKey);
      if (fx.path && !shift) { pathTap(n); return; }
      var consumed = opts.onNodeTap(n.id(), { shift: shift });
      if (consumed) return;
      // The map moves a moment later, so a second click of a double-click
      // still lands on the dot (a double-click cancels the move).
      clearTimeout(tapMove);
      tapMove = later(function () {
        if (n.removed()) return;
        if (fx.turn && layoutName === 'rings' && (n.data('major') || n.data('hub'))) {
          var id = n.data('hub') ? null : n.id();
          if (id !== ringFocus) { turnTo(id); return; }
        }
        if (!n.data('hub') && !n.data('major')) easeTo(n, Math.max(cy.zoom(), 1.1));
      }, 320);
    });
    var tapMove = 0;
    // A double-click on a dot: the browser's own event (a person's two
    // clicks do not always reach Cytoscape as two taps), the dot under it.
    // Picking a path's two ends is not one.
    function onDblClick(ev) {
      if (fx.path || blooming || growing || !opts.onNodeDblTap) return;
      var r = container.getBoundingClientRect();
      var x = ev.clientX - r.left, y = ev.clientY - r.top;
      var hit = cy.nodes().filter(function (n) {
        var b = n.renderedBoundingBox({ includeLabels: false });
        return x >= b.x1 && x <= b.x2 && y >= b.y1 && y <= b.y2;
      });
      if (hit.empty()) return;
      clearTimeout(tapMove);
      opts.onNodeDblTap(hit[hit.length - 1].id());
    }
    container.addEventListener('dblclick', onDblClick);
    cy.on('tap', 'edge', function (e) {
      if (blooming || growing || e.target.hasClass('grp')) return;
      opts.onEdgeTap(e.target.data('idx'));
    });
    cy.on('tap', function (e) {
      if (e.target !== cy || blooming || growing) return;
      if (fx.path) clearPath(true);
      opts.onBackgroundTap && opts.onBackgroundTap();
    });
    // A dot the person places stays there, through reloads and layouts.
    cy.on('dragfree', 'node', function (e) {
      var n = e.target;
      pinned[n.id()] = { x: n.position('x'), y: n.position('y') };
      drawGuides();
    });
    // Moved by a person (a drag of the background, the wheel, a pinch): a
    // later layout keeps their view instead of fitting the map again.
    var userGesture = false;
    cy.on('pan zoom', function () { if (userGesture) userView = true; });
    container.addEventListener('pointerdown', function () { userGesture = true; });
    container.addEventListener('wheel', function () { userGesture = true; userView = true; }, { passive: true });
    function gestureEnd() { userGesture = false; }
    window.addEventListener('pointerup', gestureEnd);
    cy.on('viewport', function () { if (!blooming) drawGuides(); });

    // ── 4. New facts pulse ───────────────────────────────────────────────

    function startPulse() {
      stopPulse();
      if (!fx.pulse || !motion() || growing || blooming || document.hidden) return;
      if (cy.nodes('[?recent]').empty()) return;
      pulseLeft = PULSE_BEATS;
      var beat = function () {
        if (destroyed) return;
        cy.nodes('[?recent].faded').stop(true).removeStyle('underlay-opacity underlay-padding');
        var r = cy.nodes('[?recent]').not('.faded');
        r.stop(true);
        r.style({ 'underlay-opacity': 0.5, 'underlay-padding': 2 });
        r.animate({ style: { 'underlay-opacity': 0, 'underlay-padding': 18 } }, { duration: 1500, easing: 'ease-out-cubic' });
        pulseLeft--;
        if (pulseLeft <= 0) { clearInterval(pulseTimer); pulseTimer = 0; }
      };
      beat();
      pulseTimer = setInterval(beat, 1800);
    }
    function stopPulse() {
      clearInterval(pulseTimer);
      pulseTimer = 0;
      if (cy) cy.nodes('[?recent]').stop(true).removeStyle('underlay-opacity underlay-padding');
    }

    // ── 5. Watch it grow ─────────────────────────────────────────────────

    function grow() {
      if (growing || blooming || cy.edges().empty()) return false;
      stopPulse(); clearPath(false);
      growing = true;
      cy.elements().removeClass('faded hl lift');
      var hub = cy.nodes('[?hub]');
      var edges = cy.edges().sort(function (a, b) { return a.data('t') - b.data('t'); });
      cy.batch(function () { cy.elements().not(hub).style('opacity', 0); });
      var shown = {};
      hub.forEach(function (n) { shown[n.id()] = true; });
      var D = motion() ? 7000 : 0, t0 = performance.now();
      var i = 0;
      if (badge) badge.hidden = false;
      var step = function () {
        if (destroyed) return;
        var k = D ? Math.min(edges.length, Math.ceil(((performance.now() - t0) / D) * edges.length)) : edges.length;
        for (; i < k; i++) {
          var e = edges[i];
          [e.source(), e.target()].forEach(function (n) {
            if (shown[n.id()]) return;
            shown[n.id()] = true;
            n.style({ 'opacity': 0, 'underlay-opacity': 0.55, 'underlay-padding': 14 });
            n.animate({ style: { 'opacity': 1, 'underlay-opacity': 0, 'underlay-padding': 4 } }, { duration: 650, easing: 'ease-out-cubic' });
          });
          e.animate({ style: { opacity: 1 } }, { duration: 350 });
          if (e.data('t') && badge) badge.textContent = opts.formatDay(e.data('t') / 1000);
        }
        if (i < edges.length) { growRaf = requestAnimationFrame(step); return; }
        later(function () {
          cy.elements().stop(true, true).removeStyle('opacity underlay-opacity underlay-padding');
          if (badge) badge.hidden = true;
          growing = false;
          applyMarks();
          startPulse();
        }, 900);
      };
      growRaf = requestAnimationFrame(step);
      return true;
    }

    // ── 6. How are these connected ──────────────────────────────────────

    function hint(text) { if (hintEl) { hintEl.textContent = text || ''; hintEl.hidden = !text; } }
    function clearPath(keepMode) {
      clearInterval(dashTimer);
      dashTimer = 0;
      if (pathEls) pathEls.edges().removeStyle('line-dash-offset');
      cy.elements().removeClass('path path-end');
      var had = !!(pathA || pathEls);
      pathA = null; pathEls = null;
      if (keepMode && fx.path) hint(_w('memory.page.map_path_pick1', 'Pick the first thing'));
      else hint('');
      if (had) { applyMarks(); opts.onPathClear && opts.onPathClear(); }
    }
    function pathTap(n) {
      if (!pathA || pathEls) {
        clearPath(true);
        pathA = n; n.addClass('path-end');
        hint(_w('memory.page.map_path_pick2', 'Now pick the second'));
        return;
      }
      if (n.same(pathA)) return;
      var res = cy.elements().not('.grp').aStar({ root: pathA, goal: n, directed: false });
      if (!res.found) { hint(_w('memory.page.map_path_none', 'These two are not connected')); return; }
      pathEls = res.path;
      var arr = res.path.toArray();
      arr.forEach(function (el, i) { if (el.isEdge()) el.data('fwd', el.source().same(arr[i - 1])); });
      n.addClass('path-end');
      res.path.addClass('path');
      applyMarks();
      var steps = res.path.edges().length;
      hint(window.kazmaCount ? window.kazmaCount('memory.page.map_path_steps', steps) : String(steps));
      if (motion()) {
        var off = 0;
        dashTimer = setInterval(function () {
          off = (off + 1) % 600;
          cy.batch(function () { res.path.edges().forEach(function (e) { e.style('line-dash-offset', e.data('fwd') ? -off : off); }); });
        }, 40);
      }
      cy.animate({ fit: { eles: res.path, padding: 90 } }, { duration: motion() ? 500 : 0, easing: 'ease-in-out-cubic' });
      opts.onPath && opts.onPath(arr.filter(function (x) { return x.isNode(); }).map(function (x) { return x.id(); }),
        arr.filter(function (x) { return x.isEdge(); }).map(function (x) { return x.data('idx'); }));
    }

    // ── 7. Ring guides ──────────────────────────────────────────────────

    function hideGuides() { if (guides) guides.style.opacity = '0'; }
    function drawGuides() {
      if (!guides || destroyed) return;
      var r = guides.getBoundingClientRect();
      var dpr = window.devicePixelRatio || 1;
      if (guides.width !== Math.round(r.width * dpr) || guides.height !== Math.round(r.height * dpr)) {
        guides.width = Math.round(r.width * dpr); guides.height = Math.round(r.height * dpr);
      }
      var ctx = guides.getContext('2d');
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, r.width, r.height);
      if (!fx.guides || layoutName !== 'rings' || !ringGeo || blooming) return;
      var hub = rankInfo.hub ? cy.getElementById(String(rankInfo.hub)) : cy.collection();
      if (hub.empty()) return;
      var c = hub.renderedPosition(), z = cy.zoom();
      var inner = Math.max(10, (ringGeo.R2 - 70) * z), outer = (ringGeo.R3 + (ringGeo.lanes - 1) * LANE + 34) * z;
      ringGeo.sectors.forEach(function (s, i) {
        ctx.beginPath();
        ctx.arc(c.x, c.y, outer, s.a0, s.a1);
        ctx.arc(c.x, c.y, inner, s.a1, s.a0, true);
        ctx.closePath();
        ctx.fillStyle = withAlpha(s.color, i % 2 ? 0.05 : 0.085);
        ctx.fill();
      });
      ctx.strokeStyle = withAlpha(theme.muted, 0.3);
      ctx.lineWidth = 1;
      ctx.setLineDash([3, 6]);
      [ringGeo.R2, ringGeo.R3 + ((ringGeo.lanes - 1) * LANE) / 2].forEach(function (R) {
        ctx.beginPath(); ctx.arc(c.x, c.y, R * z, 0, 2 * Math.PI); ctx.stroke();
      });
      ctx.setLineDash([]);
      guides.style.opacity = '1';
    }

    // ── Style (from the theme's tokens) ─────────────────────────────────

    function styleFor(p) {
      var font = labelFont;
      return [
        { selector: 'node', style: {
          'width': 'data(size)', 'height': 'data(size)', 'background-color': 'data(color)',
          'background-opacity': function (n) { return n.data('major') || n.data('hub') ? 1 : 0.92; },
          'border-width': function (n) { return n.data('hub') ? 4 : n.data('major') ? 2 : 1.5; }, 'border-color': p.card,
          'label': 'data(label)', 'font-family': font,
          'font-size': function (n) { return n.data('hub') ? 15 : n.data('major') ? 12.5 : 10.5; },
          'font-weight': function (n) { return n.data('hub') || n.data('major') ? 700 : 400; },
          'color': p.ink, 'text-valign': 'bottom', 'text-halign': 'center', 'text-margin-y': 5,
          'text-outline-color': p.well, 'text-outline-width': 2.5, 'text-outline-opacity': 1,
          'text-wrap': 'ellipsis', 'text-max-width': function (n) { return n.data('hub') || n.data('major') ? '170px' : '120px'; },
          'min-zoomed-font-size': 11.5,
          'underlay-color': 'data(color)', 'underlay-opacity': 0, 'underlay-padding': 4, 'underlay-shape': 'ellipse',
          'overlay-opacity': 0,
          'transition-property': 'opacity, border-width, border-color, width, height, underlay-opacity, underlay-padding',
          'transition-duration': '200ms', 'transition-timing-function': 'ease-out-cubic',
        } },
        { selector: 'node[?major], node[?hub]', style: { 'min-zoomed-font-size': 0 } },
        { selector: 'node[notes > 0]', style: { 'text-wrap': 'wrap', 'line-height': 1.25 } },
        { selector: 'node[?episode]', style: { 'background-color': p.card, 'border-width': 2, 'border-style': 'dashed', 'border-color': 'data(color)', 'color': p.muted } },
        { selector: 'node[?blob]', style: { 'shape': 'round-rectangle', 'width': 22, 'height': 13, 'background-color': p.card,
          'border-width': 1.5, 'border-style': 'dashed', 'border-color': 'data(color)', 'color': p.muted } },
        { selector: 'node[?stakes]', style: { 'outline-width': 1.5, 'outline-color': p.danger, 'outline-offset': 3, 'outline-style': 'dashed' } },
        { selector: 'node.isolated-dim', style: { 'opacity': 0.4, 'outline-width': 1.5, 'outline-color': p.warning, 'outline-offset': 2, 'outline-style': 'dashed' } },
        // 8. Photo and icons.
        { selector: 'node.iconed[size >= 19][!episode][!blob][!hub]', style: { 'background-image': 'data(icon)', 'background-width': '62%',
          'background-height': '62%', 'background-clip': 'none', 'background-image-containment': 'over', 'background-image-opacity': 0.95 } },
        { selector: 'node.iconed[?hub]', style: { 'background-image': 'data(icon)', 'background-fit': 'cover',
          'background-width': '100%', 'background-height': '100%', 'background-clip': 'node', 'border-color': p.hub, 'border-width': 4 } },
        { selector: 'edge', style: {
          'width': function (e) { return 0.8 + e.data('conf') * 1.2; },
          'line-color': function (e) { return e.data('ptype') === 'functional' ? p.accent : p.muted; },
          'line-opacity': function (e) { return e.data('ptype') === 'functional' ? 0.5 : 0.42; },
          'curve-style': 'bezier', 'line-style': function (e) { return e.data('old') ? 'dashed' : 'solid'; },
          'target-arrow-shape': 'triangle', 'target-arrow-color': function (e) { return e.data('ptype') === 'functional' ? p.accent : p.muted; },
          'arrow-scale': 0.7,
          'transition-property': 'opacity, line-color, width', 'transition-duration': '180ms',
        } },
        { selector: 'edge.grp', style: { 'opacity': 0, 'events': 'no' } },
        { selector: '.faded', style: { 'opacity': 0.14 } },
        { selector: 'edge.faded', style: { 'opacity': 0.05 } },
        { selector: 'edge.hl', style: { 'line-color': p.accent, 'target-arrow-color': p.accent, 'line-opacity': 0.9, 'width': 2.2,
          'label': 'data(label)', 'font-family': font, 'font-size': 9.5, 'color': p.ink2, 'text-rotation': 'autorotate',
          'text-background-color': p.well, 'text-background-opacity': 0.9, 'text-background-padding': '2px',
          'text-background-shape': 'round-rectangle' } },
        { selector: 'node.hl', style: { 'min-zoomed-font-size': 0 } },
        // 2. Hover lift.
        { selector: 'node.lift', style: { 'width': 'data(sizeLift)', 'height': 'data(sizeLift)', 'underlay-opacity': 0.3,
          'underlay-padding': 9, 'z-index': 50, 'min-zoomed-font-size': 0, 'font-weight': 700 } },
        { selector: 'node.match', style: { 'border-width': 3, 'border-color': p.accent, 'min-zoomed-font-size': 0 } },
        { selector: 'node.qpath', style: { 'border-width': 3, 'border-color': p.accent, 'min-zoomed-font-size': 0 } },
        { selector: 'edge.qpath', style: { 'line-color': p.accent, 'target-arrow-color': p.accent, 'line-opacity': 1, 'width': 2.6 } },
        { selector: 'node.sel', style: { 'border-width': 4, 'border-color': p.accent, 'min-zoomed-font-size': 0 } },
        { selector: 'edge.sel, edge.belief', style: { 'line-color': p.accent, 'target-arrow-color': p.accent, 'line-opacity': 1, 'width': 3,
          'label': 'data(label)', 'font-family': font, 'font-size': 10, 'color': p.ink, 'text-rotation': 'autorotate',
          'text-background-color': p.well, 'text-background-opacity': 0.92, 'text-background-padding': '3px', 'text-background-shape': 'round-rectangle' } },
        { selector: 'node.ops-src', style: { 'outline-width': 2.4, 'outline-color': p.accent, 'outline-offset': 5, 'outline-style': 'solid', 'min-zoomed-font-size': 0 } },
        { selector: 'node.ops-tgt', style: { 'outline-width': 2, 'outline-color': p.secondary, 'outline-offset': 7, 'outline-style': 'dashed', 'min-zoomed-font-size': 0 } },
        { selector: 'edge.ops-edge', style: { 'line-color': p.hub, 'target-arrow-color': p.hub, 'line-opacity': 1, 'width': 2.6 } },
        // 6. How are these connected.
        { selector: 'edge.path', style: { 'line-color': p.accent, 'target-arrow-color': p.accent, 'line-opacity': 1, 'width': 3.4, 'line-style': 'dashed',
          'line-dash-pattern': [9, 6], 'z-index': 40, 'label': 'data(label)', 'font-family': font, 'font-size': 10, 'color': p.ink,
          'text-rotation': 'autorotate', 'text-background-color': p.well, 'text-background-opacity': 0.92, 'text-background-padding': '3px',
          'text-background-shape': 'round-rectangle' } },
        { selector: 'node.path, node.path-end', style: { 'border-width': 3, 'border-color': p.accent, 'min-zoomed-font-size': 0,
          'underlay-opacity': 0.22, 'underlay-padding': 8, 'z-index': 45 } },
      ];
    }

    function restyle() {
      theme = opts.theme();
      var ink = theme.card;
      cy.batch(function () {
        _pts.forEach(function (p) {
          var n = cy.getElementById(String(p.id));
          if (n.empty()) return;
          n.data('color', colorFor(p));
          n.data('icon', n.data('kind') === 'hub' ? hubImage() : iconUri(ICON_PATHS[n.data('kind')] ? n.data('kind') : 'entity', ink));
        });
      });
      cy.style(styleFor(theme));
      if (layoutName === 'rings' && ringGeo) ringGeo = ringLayout(ringFocus).geo;
      drawGuides();
    }

    // ── The Effects menu ────────────────────────────────────────────────

    function setEffect(k, on) {
      if (!(k in fx)) return;
      fx[k] = !!on;
      if (k === 'bloom' && fx.bloom && layoutName === 'rings') run('rings', { first: true, fit: !userView });
      if (k === 'turn' && !fx.turn && ringFocus) turnTo(null);
      if (k === 'pulse') { if (fx.pulse) startPulse(); else stopPulse(); }
      if (k === 'path') { clearPath(true); if (!fx.path) hint(''); opts.onPathMode && opts.onPathMode(fx.path); }
      if (k === 'guides') { if (fx.guides) drawGuides(); else hideGuides(); }
      if (k === 'photo') cy.nodes().toggleClass('iconed', fx.photo);
      if (k === 'lift' && !fx.lift) cy.nodes('.lift').removeClass('lift');
    }

    // ── View ────────────────────────────────────────────────────────────

    // A manual view change supersedes a pending tap, search or focus.
    // Stop only the viewport, leaving node layouts and effects alone.
    function stopViewMotion() {
      clearTimeout(tapMove);
      fitMatchesNext = false;
      cy.stop(true, false);
    }

    function zoomBy(f) {
      stopViewMotion();
      var w = container.clientWidth, h = container.clientHeight;
      var z = Math.max(cy.minZoom(), Math.min(cy.maxZoom(), cy.zoom() * f));
      cy.zoom({ level: z, renderedPosition: { x: w / 2, y: h / 2 } });
      userView = true;
    }
    function panBy(dx, dy) {
      stopViewMotion();
      cy.panBy({ x: dx, y: dy });
      userView = true;
    }
    function fit() {
      stopViewMotion();
      cy.fit(cy.elements().not('.grp'), 30);
      userView = false;
      drawGuides();
    }
    // Ease the view to a dot, in the part of the map a phone's details
    // sheet leaves open.
    function easeTo(n, zoom) {
      var w = container.clientWidth, h = container.clientHeight;
      var covered = opts.coveredBelow ? Math.min(h - 40, opts.coveredBelow()) : 0;
      var p = n.position();
      cy.animate({ zoom: zoom, pan: { x: w / 2 - p.x * zoom, y: (h - covered) / 2 - p.y * zoom } },
        { duration: motion() ? 420 : 0, easing: 'ease-in-out-cubic' });
    }
    function focusOn(id, zoom) {
      var n = cy.getElementById(String(id));
      if (n.empty()) return false;
      easeTo(n, zoom || 2.2);
      userView = true;
      return true;
    }
    var fitMatchesNext = false;
    function fitMatches() {
      // Asked while the map is being placed (a search that changed what is
      // drawn): once it is placed.
      if (running) { fitMatchesNext = true; return; }
      var hits = cy.nodes('.match');
      if (hits.nonempty()) cy.animate({ fit: { eles: hits.closedNeighborhood(), padding: 80 } }, { duration: motion() ? 420 : 0 });
    }

    function view() {
      var pan = cy.pan();
      return { scale: cy.zoom(), ox: pan.x, oy: pan.y, dots: cy.nodes().length, inView: inViewCount(),
        // The new-facts pulse is a mark, not movement: it does not count.
        settled: !running && !blooming && !growing && !cy.animated() &&
          !cy.elements().not(cy.nodes('[?recent]')).some(function (el) { return el.animated(); }),
        layout: layoutName, effects: Object.assign({}, fx), ringFocus: ringFocus };
    }

    function nodePos(id) {
      var n = cy.getElementById(String(id));
      if (n.empty()) return null;
      var p = n.position();
      var pt = null;
      for (var i = 0; i < _pts.length; i++) if (String(_pts[i].id) === String(id)) { pt = _pts[i]; break; }
      return { x: p.x, y: p.y, rank: pt ? pt.rank : 3, r: n.data('size') / 2, tier: pt ? pt.tier : -1,
        groupParent: pt ? pt.groupParentId || null : null, pinned: !!pinned[n.id()],
        rendered: n.renderedPosition(), classes: n.classes() };
    }

    function rings() {
      return { r2: rankInfo.r2, r3: rankInfo.r3, lanes: rankInfo.lanes, hub: rankInfo.hub, majors: rankInfo.majors.slice() };
    }

    // The export: what is on screen, on the theme's well.
    function png(bg) { return cy.png({ bg: bg, full: false, scale: Math.max(1, window.devicePixelRatio || 1) }); }
    function svg(t) {
      var w = container.clientWidth || 800, h = container.clientHeight || 500;
      var esc = function (s) { return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;'); };
      var parts = ['<?xml version="1.0" encoding="UTF-8"?>',
        '<svg xmlns="http://www.w3.org/2000/svg" width="' + w + '" height="' + h + '" viewBox="0 0 ' + w + ' ' + h + '">',
        '<rect width="100%" height="100%" fill="' + (t.well || t.card) + '"/>'];
      cy.edges().not('.grp').forEach(function (e) {
        var a = e.source().renderedPosition(), b = e.target().renderedPosition();
        parts.push('<line x1="' + a.x.toFixed(1) + '" y1="' + a.y.toFixed(1) + '" x2="' + b.x.toFixed(1) + '" y2="' + b.y.toFixed(1) +
          '" stroke="' + (e.data('ptype') === 'functional' ? t.accent : t.muted) + '" stroke-opacity="0.6" stroke-width="1.5"' +
          (e.data('old') ? ' stroke-dasharray="5 4"' : '') + '/>');
      });
      var z = cy.zoom();
      cy.nodes().forEach(function (n) {
        var p = n.renderedPosition(), r = (n.data('size') / 2) * z;
        parts.push('<circle cx="' + p.x.toFixed(1) + '" cy="' + p.y.toFixed(1) + '" r="' + r.toFixed(1) + '" fill="' + n.data('color') + '"/>');
        parts.push('<text x="' + p.x.toFixed(1) + '" y="' + (p.y + r + 12).toFixed(1) + '" fill="' + t.ink +
          '" font-size="11" text-anchor="middle" font-family="' + esc(labelFont) + '">' + esc(n.data('name')) + '</text>');
      });
      parts.push('</svg>');
      return parts.join('');
    }

    function setHub(photoUrl, initial) {
      hubPhoto = photoUrl || '';
      hubInitial = initial || '';
      var hub = cy.nodes('[?hub]');
      if (hub.nonempty()) hub.data('icon', hubImage());
    }

    function resize() { cy.resize(); drawGuides(); }

    function destroy() {
      destroyed = true;
      stopPulse();
      clearInterval(dashTimer);
      cancelAnimationFrame(growRaf);
      timers.forEach(clearTimeout);
      window.removeEventListener('pointerup', gestureEnd);
      try { cy.destroy(); } catch (e) { /* gone */ }
    }

    return {
      setGraph: setGraph, setMarks: setMarks, run: function (name) { run(name, { fit: true }); },
      layout: function () { return layoutName; }, setEffect: setEffect, effects: function () { return Object.assign({}, fx); },
      grow: grow, turnTo: turnTo, clearPath: function () { clearPath(fx.path); },
      pathBetween: function (a, b) { clearPath(true); pathTap(cy.getElementById(String(a))); pathTap(cy.getElementById(String(b))); },
      zoomBy: zoomBy, panBy: panBy, fit: fit, focusOn: focusOn, fitMatches: fitMatches,
      view: view, nodePos: nodePos, rings: rings, png: png, svg: svg, restyle: restyle, setHub: setHub,
      resize: resize, destroy: destroy, cy: function () { return cy; },
    };
  }

  window.KazmaMemoryMap = { ready: ready, create: create };
})();
