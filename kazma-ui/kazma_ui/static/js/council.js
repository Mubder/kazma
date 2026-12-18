/* The Council page: several models discuss one subject in rounds, and the
 * person joins as the tenth seat ("Me").
 *
 * Routes: kazma_ui/council_api.py (/api/council/*); the rows and every rule
 * about them: kazma_core/council/ (store, steps, points, spend, view). The
 * page only draws what the server says: statuses of points are worked out by
 * the server's code, never here, and nothing on the page claims the models
 * agree -- stage 1 has no sources, so every agreement reads "not proven".
 *
 * Models are letters A to I with their real names beside them; the person is
 * "Me". Text a model or the person wrote follows its own language (dir and
 * lang from the text, translate="no"); model names, sums and addresses stay
 * left to right in <bdi>. Every word comes from the catalog
 * (i18n/catalog/council.py), counts through window.kazmaCount.
 *
 * The script runs on every visit (soft navigation): everything is inside
 * this function, listeners sit on the page's own root (new on every visit),
 * and the window's are taken off by the leave hook.
 */
(function () {
  'use strict';

  var root = document.getElementById('council-root');
  if (!root) return;

  /* ── Words ─────────────────────────────────────────────────────── */
  function W(key, vars) {
    return window.kazmaT ? window.kazmaT(key, key, vars) : key;
  }
  function isAr() { return (document.documentElement.lang || 'en').slice(0, 2) === 'ar'; }
  var MAP = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return MAP[c]; }); }
  function ltr(s, cls) { return '<bdi dir="ltr" translate="no"' + (cls ? ' class="' + cls + '"' : '') + '>' + esc(s) + '</bdi>'; }
  /* A text follows its own language, not the page's. */
  function dirOf(text) {
    var t = String(text || '');
    var a = (t.match(/[؀-ۿ]/g) || []).length;
    var l = (t.match(/[A-Za-z]/g) || []).length;
    return a >= l * 0.5 && a > 0 ? 'rtl' : 'ltr';
  }
  function own(text) {
    var d = dirOf(text);
    return 'dir="' + d + '" lang="' + (d === 'rtl' ? 'ar' : 'en') + '" translate="no"';
  }
  function para(text, cls) {
    return '<p class="' + (cls || '') + '" ' + own(text) + '>' + esc(text).replace(/\n/g, '<br>') + '</p>';
  }
  function num(n) {
    return window.KazmaFormat ? window.KazmaFormat.number(n) : String(n);
  }
  function usd(v) {
    var n = Number(v) || 0;
    return ltr('$' + (n > 0 && n < 0.01 ? n.toFixed(3) : n.toFixed(2)), 'num');
  }
  function when(ts) {
    if (!ts) return '';
    var ms = Number(ts) * 1000;
    return window.KazmaFormat ? window.KazmaFormat.dateTime(ms) : new Date(ms).toISOString();
  }
  function toast(text, type) {
    if (typeof window.showToast === 'function') window.showToast(text, type || 'info', 5000);
  }

  /* ── Icons: the product's own line icons ───────────────────────── */
  var IC = {
    x: '<path d="M18 6L6 18M6 6l12 12"/>', check: '<path d="M20 6L9 17l-5-5"/>', plus: '<path d="M12 5v14M5 12h14"/>',
    up: '<path d="M12 19V5M5 12l7-7 7 7"/>', left: '<path d="M15 18l-6-6 6-6"/>', down: '<path d="M6 9l6 6 6-6"/>',
    right: '<path d="M9 18l6-6-6-6"/>', go: '<path d="M5 12h14M13 6l6 6-6 6"/>',
    search: '<circle cx="11" cy="11" r="8"/><path d="M21 21l-4.35-4.35"/>',
    stop: '<rect x="6" y="6" width="12" height="12" rx="1"/>', play: '<path d="M5 3l14 9-14 9z"/>',
    pause: '<path d="M8 5v14M16 5v14"/>', lock: '<rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
    alert: '<circle cx="12" cy="12" r="10"/><path d="M12 8v4M12 16h.01"/>',
    trash: '<path d="M3 6h18M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>',
    hush: '<path d="M4 12h16" stroke-dasharray="3 4"/>', list: '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
  };
  function ic(n, cls) {
    return '<svg class="i ' + (cls || '') + '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + IC[n] + '</svg>';
  }

  /* ── State ─────────────────────────────────────────────────────── */
  var LETTERS = 'ABCDEFGHI';
  var phoneQ = window.matchMedia('(max-width: 820px)');
  function freshForm() {
    return { subject: '', picks: [], rounds: 0, cap: 2, seal: false, view: '', sealed: false, limits: false, error: '', busy: false };
  }
  var S = {
    view: 'list',
    list: { loaded: false, failed: false, councils: [], options: [], no_key: [], suggested: [], limits: {}, unavailable: false },
    find: '', form: freshForm(), est: null, estFailed: false,
    id: '', c: null, cLoaded: false, cFailed: false,
    tab: 'discussion', work: null, open: null, filter: 'all', fold: {}, full: {}, to: 'all', draft: '', raise: 0,
    es: null, busy: false,
  };

  /* ── Reading the server ───────────────────────────────────────── */
  async function loadList() {
    var data = window.kazmaGetJson ? await window.kazmaGetJson('/api/council') : null;
    if (!data || !Array.isArray(data.councils)) {
      S.list.failed = true;
      paint();
      return;
    }
    S.list = {
      loaded: true, failed: false, councils: data.councils, options: data.options || [], no_key: data.no_key || [],
      suggested: data.suggested || [], limits: data.limits || {}, unavailable: !!data.unavailable,
    };
    if (S.form.cap === 2 && S.list.limits.cap_usd) S.form.cap = Number(S.list.limits.cap_usd) || 2;
    /* A model its provider's location does not serve cannot sit
       (council/seat.py check_seat): a pick of one is let go. */
    S.form.picks = S.form.picks.filter(function (r) { var o = optionOf(r); return !o || o.served !== false; });
    paint();
    if (S.view === 'new') estimateSoon();
  }

  async function loadCouncil(id) {
    S.cLoaded = false;
    S.cFailed = false;
    var data = window.kazmaGetJson ? await window.kazmaGetJson(`/api/council/${encodeURIComponent(id)}`) : null;
    if (S.id !== id) return;
    if (!data || !data.council) {
      S.cFailed = true;
      paint();
      return;
    }
    S.c = data;
    S.cLoaded = true;
    if (!S.tabChosen) S.tab = defaultTab();
    paint();
    atNow();
    listen(id, data.rev || 0);
  }

  function listen(id, rev) {
    stopListening();
    if (typeof window.EventSource !== 'function') return;
    var es = new EventSource(`/api/council/${encodeURIComponent(id)}/stream?after=${rev}`);
    es.addEventListener('state', function (e) {
      var p;
      try { p = JSON.parse(e.data); } catch (err) { return; }
      if (S.id === id) merge(p);
    });
    es.addEventListener('gone', function () {
      stopListening();
      if (S.id === id) go('');
    });
    es.addEventListener('ended', function () { stopListening(); });
    window.__kazmaEventSources = window.__kazmaEventSources || [];
    window.__kazmaEventSources.push(es);
    S.es = es;
  }
  function stopListening() {
    if (S.es) {
      try { S.es.close(); } catch (e) { /* already closed */ }
      S.es = null;
    }
  }

  function merge(p) {
    var wasOver = !!(S.c && ['done', 'cancelled', 'failed'].indexOf(S.c.council.status) >= 0);
    if (!S.c || p.full) {
      S.c = p;
    } else {
      var byId = {};
      S.c.messages.forEach(function (m) { byId[m.id] = m; });
      (p.messages || []).forEach(function (m) { byId[m.id] = m; });
      S.c.messages = Object.keys(byId).map(function (k) { return byId[k]; }).sort(function (a, b) { return a.seq - b.seq; });
      S.c.council = p.council;
      S.c.seats = p.seats;
      S.c.points = p.points;
      S.c.waiting = p.waiting;
      S.c.rev = p.rev;
    }
    S.cLoaded = true;
    if (S.c.council.status !== 'paused') S.raise = 0;
    var over = ['done', 'cancelled'].indexOf(S.c.council.status) >= 0;
    /* A council that has just ended opens on its result. */
    if (over && !wasOver) { S.tab = 'result'; S.work = null; }
    paintSoon();
  }

  var paintQueued = false;
  function paintSoon() {
    if (paintQueued) return;
    paintQueued = true;
    window.requestAnimationFrame(function () { paintQueued = false; paint(); });
  }

  function errText(err) {
    var body = (err && err.body) || {};
    var code = body.code || 'failed';
    /* The refusal's facts (council_api._refused `info`), worded from the catalog. */
    var d = body.info || {};
    if (code === 'seat_refused') {
      return W('council.err.seat_refused', { seat: d.seat || '', model: d.model || '', why: window.tOr('council.why.' + d.why, W('council.why.other')) });
    }
    if (code === 'cap_too_low') return W('council.err.cap_too_low', { need: '$' + (Math.ceil((Number(d.need_usd) || 0) * 100) / 100).toFixed(2) });
    if (err && err.status === 429 && code === 'failed') code = 'busy';
    return window.tOr('council.err.' + code, W('council.err.failed'));
  }

  async function act(url, method, body, after) {
    if (S.busy) return null;
    S.busy = true;
    paint();
    try {
      var out = await window.kazmaSave(url, { method: method, body: body });
      if (after) after(out);
      return out;
    } catch (err) {
      toast(errText(err), 'error');
      return null;
    } finally {
      S.busy = false;
      paint();
    }
  }

  /* ── The seats ─────────────────────────────────────────────────── */
  function seats() { return (S.c && S.c.seats) || []; }
  function seat(k) { return seats().find(function (s) { return s.letter === k; }) || { letter: k, label: k, model: k, provider: '' }; }
  function active() { return seats().filter(function (s) { return s.status === 'active'; }).map(function (s) { return s.letter; }); }
  function count() { return seats().length; }
  function band() { var n = count(); return n <= 3 ? 2 : n <= 6 ? 5 : 9; }
  function nm(k) { return k === 'me' ? W('council.me') : ltr(seat(k).label, 'nm'); }
  function plain(k) { return k === 'me' ? W('council.me') : seat(k).label; }
  function tile(k, cls) {
    if (k === 'me') return '<span class="me-av ' + (cls || '') + '" data-person-colour="sky" aria-hidden="true">' + esc(W('council.me')) + '</span>';
    var s = seat(k);
    return '<span class="tile ' + (cls || '') + (s.status === 'resting' ? ' is-rest' : '') + (S.work === k && /sm/.test(cls || '') ? ' is-seen' : '') + '" data-seat="' + k + '" aria-hidden="true">' + k + '</span>';
  }
  function tiles(list, cls) {
    return '<span class="tiles ' + (cls || '') + '">' + list.map(function (k) { return tile(k, 'sm'); }).join('') +
      '<span class="sr-only">' + list.map(function (k) { return esc(plain(k)); }).join(', ') + '</span></span>';
  }
  function doing(k) {
    var d = seat(k).doing || 'waiting';
    return [d, window.tOr('council.doing.' + d, W('council.doing.waiting'))];
  }
  function writingSeat() {
    var w = (S.c ? S.c.messages : []).filter(function (m) { return m.state === 'writing' && m.seat; });
    return w.length ? w[0].seat : '';
  }

  /* ── Marks and statuses ────────────────────────────────────────── */
  var STANCE_KEY = { agree: 'a', disagree: 'd', unsure: 'u' };
  function mark(s) {
    return '<span class="mk mk-' + s + '" aria-hidden="true">' + (s === 'a' ? ic('check') : s === 'd' ? ic('x') : s === 'u' ? ic('hush') : '') + '</span>';
  }
  function stanceWord(s) { return W('council.stance.' + s); }
  var STATUS = { agreed_unproven: 'unproven', dispute: 'dispute', standing: 'standing', open: 'open' };
  function statusOf(p) { return STATUS[p.status] || 'open'; }
  function statusTag(p) {
    var s = statusOf(p);
    return '<span class="st st-' + s + '"><i class="st-band" aria-hidden="true"></i>' + esc(W('council.status.' + s)) + '</span>';
  }
  function stanceOf(p, k) {
    var st = (p.stances || {})[k];
    return st ? STANCE_KEY[st.stance] || 'n' : 'n';
  }
  function points() { return (S.c && S.c.points) || []; }
  function point(n) { return points().find(function (p) { return p.number === n; }); }
  function pid(n) { return W('council.point_no', { n: n }); }
  function pChip(n) {
    var p = point(n);
    var name = p ? p.name : '';
    return '<button type="button" class="ref" data-do="point" data-id="' + n + '" title="' + esc(name) + '" aria-label="' + esc(W('council.point_label', { n: n })) + '"><bdi>' + esc(pid(n)) + '</bdi></button>';
  }
  var RANK = { standing: 0, dispute: 1, open: 2, unproven: 3 };
  function splitOf(p) {
    var a = 0, d = 0;
    active().forEach(function (k) { var s = stanceOf(p, k); if (s === 'a') a++; else if (s === 'd') d++; });
    return Math.min(a, d);
  }
  function ordered() {
    return points().slice().sort(function (a, b) {
      return RANK[statusOf(a)] - RANK[statusOf(b)] || splitOf(b) - splitOf(a) || a.number - b.number;
    });
  }

  /* ── What it has cost ──────────────────────────────────────────── */
  function costs() {
    var c = S.c.council;
    return {
      /* keepLeft: what is still kept back for the final views (the store's
         share_left_usd); once they are reserved or counted they hold it
         themselves, so the whole share is never drawn on top of them. */
      sum: Number(c.spent_usd) || 0, cap: Number(c.cap_usd) || 0, unlimited: !!c.cap_unlimited,
      held: Number(c.reserved_usd) || 0, keepLeft: c.share_left_usd != null ? Number(c.share_left_usd) || 0 : Number(c.close_reserve_usd) || 0,
      least: !!c.at_least, estimated: !!c.estimated, tokens: Number(c.spent_tokens) || 0,
      capTokens: Number(c.cap_tokens) || 0, ended: ['done', 'cancelled', 'failed'].indexOf(c.status) >= 0,
    };
  }
  /* The store's own total. "At least": some model has no price, so the
     dollars are a floor. "Up to": some call is counted at its worst case (cut,
     failed, or no usage came back), so they may be more than was charged.
     "About": both. */
  function spentLine(saved) {
    var c = saved ? { sum: saved.spent_usd, least: saved.at_least, estimated: saved.estimated, unlimited: saved.cap_unlimited } : costs();
    if (c.unlimited) {
      var unlimitedKey = c.least && c.estimated ? 'council.spent_unlimited_about' : c.least ? 'council.spent_unlimited_least' : c.estimated ? 'council.spent_unlimited_upto' : 'council.spent_unlimited';
      return esc(W(unlimitedKey)).replace('{sum}', usd(c.sum));
    }
    var key = c.least && c.estimated ? 'council.spent_about' : c.least ? 'council.spent_least' : c.estimated ? 'council.spent_upto' : 'council.spent';
    return esc(W(key)).replace('{sum}', usd(c.sum)).replace('{cap}', usd(c.cap));
  }
  function meter(cls) {
    var c = costs();
    if (c.unlimited || !c.cap) return '';
    var w = function (v) { return Math.max(0, Math.min(100, v / c.cap * 100)).toFixed(2) + '%'; };
    var bars = seats().filter(function (s) { return s.cost_usd > 0; }).map(function (s) { return '<i style="width:' + w(s.cost_usd) + '"></i>'; }).join('');
    return '<span class="meter ' + (cls || '') + '" aria-hidden="true">' + bars + (c.ended ? '' : '<i class="keep" style="width:' + w(c.keepLeft) + '"></i>') + '</span>';
  }

  /* ── Round names and steps ─────────────────────────────────────── */
  function roundName(r) { return Number(r) <= 1 ? W('council.opening') : W('council.round_n', { n: r }); }
  function stateLine() {
    var c = S.c.council;
    var r = '<small class="only-phone">' + esc(roundName(c.round)) + '</small>';
    if (c.status === 'done') return '<span class="state">' + mark('a') + '<span>' + esc(window.kazmaCount('council.finished_after', c.round)) + '</span></span>';
    if (c.status === 'cancelled') return '<span class="state">' + ic('stop') + '<span>' + esc(W('council.state.ended')) + '</span></span>';
    if (c.status === 'failed') return '<span class="state is-paused">' + ic('alert') + '<span>' + esc(W('council.state.failed')) + '</span></span>';
    if (c.status === 'paused') {
      return '<span class="state is-paused">' + ic('pause') + '<span>' + esc(window.tOr('council.paused.' + c.pause_reason, W('council.paused.other'))) + r + '</span></span>';
    }
    if (c.status === 'closing') return '<span class="state is-on"><i class="pulse" aria-hidden="true"></i><span>' + esc(W('council.state.closing')) + '</span></span>';
    var k = writingSeat();
    if (k) return '<span class="state is-on"><i class="pulse" aria-hidden="true"></i><span>' + esc(W('council.state.writing')).replace('{name}', nm(k)) + r + '</span></span>';
    return '<span class="state is-on"><i class="pulse" aria-hidden="true"></i><span>' + esc(W('council.state.working')) + r + '</span></span>';
  }
  function steps() {
    var c = S.c.council;
    var at = c.status === 'closing' ? 2 : ['done', 'cancelled', 'failed'].indexOf(c.status) >= 0 ? 3 : Number(c.round) <= 1 ? 0 : 1;
    var list = [W('council.opening'), Number(c.round) <= 1 ? W('council.rounds_later') : roundName(c.round), W('council.closing')];
    return '<ol class="steps" aria-label="' + esc(W('council.steps_label')) + '">' + list.map(function (s, i) {
      return '<li class="' + (i < at ? 'is-done' : i === at ? 'is-now' : '') + '"' + (i === at ? ' aria-current="step"' : '') + '>' + esc(s) + '</li>';
    }).join('') + '</ol>';
  }
  function live() { var s = S.c.council.status; return s === 'running' || s === 'closing'; }
  function ended() { return ['done', 'cancelled', 'failed'].indexOf(S.c.council.status) >= 0; }
  /* Stop or Continue: in the bar on a computer, beside the Me box on a phone. */
  function stopBtn(where) {
    var cls = where === 'bar' ? 'btn-sm only-wide' : 'only-phone';
    var c = S.c.council;
    if (ended()) return '';
    if (c.status === 'paused') {
      /* At the cap, and after an overrun, the panel's own choices stand in for Continue. */
      if (c.pause_reason === 'cap' || c.pause_reason === 'overrun') return '';
      return '<button type="button" class="btn btn-primary ' + cls + '" data-do="resume"' + (S.busy ? ' disabled' : '') + '>' + ic('play') + esc(W('council.continue')) + '</button>';
    }
    return '<button type="button" class="btn btn-danger ' + cls + '" data-do="stop"' + (S.busy ? ' disabled' : '') + '>' + ic('stop') + esc(W('council.stop')) + '</button>';
  }
  function defaultTab() {
    if (!S.c) return 'discussion';
    if (S.c.council.status === 'done' || S.c.council.status === 'cancelled') return 'result';
    return band() === 9 && !phoneQ.matches ? 'points' : 'discussion';
  }
  function tabs() {
    var list = [];
    if (ended()) list.push(['result', W('council.tab.result')]);
    list.push(['discussion', W('council.tab.discussion')]);
    list.push(['points', W('council.tab.points'), points().length]);
    list.push(['costs', W('council.tab.costs')]);
    return '<div class="areas" role="tablist" aria-label="' + esc(W('council.areas')) + '">' + list.map(function (t) {
      return '<button type="button" role="tab" id="cn-tab-' + t[0] + '" aria-selected="' + (S.tab === t[0]) + '" tabindex="' + (S.tab === t[0] ? 0 : -1) + '" data-do="tab" data-to="' + t[0] + '">' + esc(t[1]) + (t[2] ? '<span class="n">' + num(t[2]) + '</span>' : '') + '</button>';
    }).join('') + '</div>';
  }
  function bar() {
    var c = S.c.council;
    return '<div class="cbar"><div class="cbar-top"><button type="button" class="btn btn-ghost btn-sm" data-do="home">' + ic('left', 'flip') + esc(W('council.all')) + '</button>' +
      '<h2 class="cbar-subject" title="' + esc(c.subject) + '"><span ' + own(c.title || c.subject) + '>' + esc(c.title || c.subject) + '</span></h2>' +
      '<button type="button" class="btn-icon btn-sm" data-do="delete" data-id="' + esc(c.id) + '" aria-label="' + esc(W('council.delete')) + '" title="' + esc(W('council.delete')) + '">' + ic('trash') + '</button></div>' +
      '<div class="cbar-row">' + stateLine() + steps() +
      '<button type="button" class="cost" data-do="tab" data-to="costs" aria-label="' + esc(W('council.tab.costs')) + '"><span>' + spentLine() + '</span>' + meter() + '</button>' + stopBtn('bar') + '</div>' +
      tabs() + '</div>';
  }

  /* Every seat as a place card in one row: the phone's list of seats. */
  function strip() {
    var me = live() || S.c.council.status === 'paused';
    return '<div class="strip" role="group" aria-label="' + esc(W('council.seats')) + '">' + seats().map(function (s) {
      var d = doing(s.letter);
      return '<button type="button" data-do="work" data-k="' + s.letter + '" class="is-' + d[0] + '" aria-pressed="' + (S.work === s.letter) + '" aria-label="' + esc(s.label + ', ' + d[1]) + '">' + tile(s.letter) + '</button>';
    }).join('') + (me ? '<button type="button" class="strip-me" data-do="me" aria-label="' + esc(W('council.me_write')) + '">' + tile('me') + '</button>' : '') + '</div>';
  }

  /* ── Seats, beside the discussion ──────────────────────────────── */
  function tally(s) {
    return '<span class="tally"><span>' + mark('a') + '<span class="sr-only">' + esc(stanceWord('a')) + '</span>' + num(s.agrees) + '</span><span>' + mark('d') + '<span class="sr-only">' + esc(stanceWord('d')) + '</span>' + num(s.disputes) + '</span></span>';
  }
  function money(s) {
    if (!s.cost_known) return '<span class="muted">' + esc(W('council.no_price')) + '</span>';
    return s.estimated ? esc(W('council.up_to')) + ' ' + usd(s.cost_usd) : usd(s.cost_usd);
  }
  /* One message's cost as the store counted it: "up to" when counted at its
     worst case, and the tokens counted (its reservation when no usage came
     back), never "0 tokens" for an estimate. */
  function msgMoney(m) {
    var upTo = m.estimated ? esc(W('council.up_to')) + ' ' : '';
    var amount = m.cost_known ? upTo + usd(m.cost_usd) : '<span class="muted">' + esc(W('council.no_price')) + '</span>';
    var reported = (m.tokens_in || 0) + (m.tokens_out || 0);
    var n = Number(m.counted_tokens) || reported;
    var tokens = (m.estimated && !reported ? upTo : '') + esc(window.kazmaCount('council.n_tokens', n, { n: num(n) }));
    return '<p class="facts">' + amount + '<span>' + tokens + '</span></p>';
  }
  /* A cut turn's words: whether it was counted (refused before it was sent:
     nothing), and whether the council goes on. */
  function cutWords(m) {
    var counted = !!m.estimated || Number(m.cost_usd) > 0 || Number(m.counted_tokens) > 0;
    if (!counted) return ended() ? 'council.cut_unsent_ended' : 'council.cut_unsent';
    if (ended()) return 'council.cut_ended';
    var notes = m.notes || [m.note];
    if (notes.indexOf('cut_no_room') >= 0) return 'council.cut_no_room';
    return notes.indexOf('cut_restart') >= 0 ? 'council.cut_restart' : 'council.cut';
  }
  function seatsCol() {
    var b = band();
    var order = seats().slice();
    var rank = function (s) { var d = s.doing; return d === 'writing' ? 0 : d === 'next' || d === 'failed' ? 1 : 2; };
    if (b === 9) order.sort(function (x, y) { return rank(x) - rank(y); });
    var canAct = !ended();
    return '<aside class="seats n' + b + '" aria-label="' + esc(W('council.seats')) + '"><h2>' + esc(W('council.seats')) + '</h2>' + order.map(function (s) {
      var d = doing(s.letter);
      return '<button type="button" class="seat is-' + d[0] + '" data-do="work" data-k="' + s.letter + '">' + tile(s.letter) +
        '<span class="seat-who">' + nm(s.letter) + '<span class="seat-do">' + (d[0] === 'writing' ? '<i class="pulse" aria-hidden="true"></i>' : '') + esc(d[1]) + '</span></span>' +
        '<span class="seat-end">' + money(s) + (b === 9 ? '' : tally(s)) + '</span></button>' +
        (b === 2 && canAct && s.status !== 'out' ? '<div class="seat-acts"><button type="button" class="btn btn-secondary btn-xs" data-do="ask" data-k="' + s.letter + '">' + esc(W('council.ask_it')) + '</button><button type="button" class="btn btn-ghost btn-xs" data-do="rest" data-k="' + s.letter + '">' + esc(W(s.status === 'resting' ? 'council.bring_back' : 'council.rest_it')) + '</button></div>' : '');
    }).join('') +
      '<div class="seat is-me">' + tile('me') + '<span class="seat-who"><span class="nm">' + esc(W('council.me')) + '</span><span class="seat-do">' + esc(W('council.me_any_time')) + '</span></span></div></aside>';
  }

  /* ── The discussion ────────────────────────────────────────────── */
  function posRow(m) {
    var pos = m.positions || [];
    if (!pos.length) return '';
    return '<ul class="pos">' + pos.map(function (x) {
      var p = point(x.point);
      var s = STANCE_KEY[x.stance] || 'u';
      return '<li>' + pChip(x.point) + ' <span class="pos-name" ' + own(p ? p.name : '') + '>' + esc(p ? p.name : '') + '</span>' +
        '<span class="sv sv-' + s + '">' + mark(s) + esc(stanceWord(s)) + '</span>' +
        (x.changed ? (x.why ? ' <span class="because">' + esc(W('council.changed')) + '</span>' : ' <span class="because warn">' + esc(W('council.changed_no_reason')) + '</span>') : '') + '</li>';
    }).join('') + '</ul>';
  }
  function notesOf(m) {
    return (m.notes || []).map(function (n) {
      var text = window.tOr('council.note.' + n, '');
      return text ? '<span class="tag' + (n === 'wrong_language' ? '' : '') + '">' + esc(text) + '</span>' : '';
    }).join('');
  }
  function answered(m) {
    if (!m.model_answered || !m.model_asked || m.model_answered === m.model_asked) return '';
    return '<span class="tag">' + esc(W('council.answered_by')).replace('{model}', ltr(m.model_answered)) + '</span>';
  }
  /* An answer's words after its first line, which is shown as its gist. */
  function bodyOf(m) {
    var gist = m.gist || '';
    var text = m.text || '';
    if (gist && text.indexOf(gist) === 0) text = text.slice(gist.length).replace(/^[\s.:-]+/, '');
    return text;
  }
  function msg(m, opts) {
    opts = opts || {};
    var k = m.seat;
    var s = seat(k);
    if (m.state === 'writing') {
      return '<article class="msg is-live" aria-label="' + esc(s.label) + '">' + tile(k) + '<div class="msg-in"><header>' + nm(k) +
        '<span class="msg-meta"><i class="pulse" aria-hidden="true"></i>' + esc(W(m.kind === 'direct' ? 'council.writing_to_you' : 'council.writing_now')) + '</span></header></div></article>';
    }
    if (m.state === 'cut') {
      return '<p class="quiet">' + tiles([k]) + ' ' + esc(W(cutWords(m))) + '</p>';
    }
    if (m.state === 'failed' || m.state === 'refused') {
      return '<article class="msg is-fail" aria-label="' + esc(s.label) + '">' + tile(k) + '<div class="msg-in"><header>' + nm(k) +
        '<span class="tag tag-bad">' + ic('alert') + esc(W(m.state === 'refused' ? 'council.refused' : 'council.no_answer')) + '</span>' + notesOf(m) + '</header>' +
        (m.error ? '<p class="body muted" dir="auto" translate="no">' + esc(m.error) + '</p>' : '') +
        '<p class="body">' + esc(W(s.status === 'out' ? 'council.left_council' : 'council.went_on')) + '</p>' +
        (!ended() && s.status === 'active' ? '<div class="row"><button type="button" class="btn btn-ghost btn-sm" data-do="rest" data-k="' + k + '">' + esc(W('council.rest_it')) + '</button></div>' : '') +
        '</div></article>';
    }
    var id = m.id;
    var b = band();
    var open = opts.open || S.full[id] || b === 2;
    var gist = m.gist || '';
    var bodyText = bodyOf(m);
    var head = m.kind === 'direct' ? '<span class="tag">' + esc(W('council.answered_you')) + '</span>' : '';
    return '<article class="msg" aria-label="' + esc(s.label) + '">' + tile(k) + '<div class="msg-in"><header>' + nm(k) +
      '<span class="msg-meta">' + (m.done_at ? ltr(window.KazmaFormat ? window.KazmaFormat.time(m.done_at * 1000) : '') : '') + '</span>' + head + answered(m) + notesOf(m) + '</header>' +
      (gist ? para(gist, 'gist') : '') + (bodyText && open ? para(bodyText, 'body') : '') + posRow(m) +
      (bodyText && b !== 2 && !opts.open ? '<button type="button" class="more" data-do="full" data-id="' + id + '" aria-expanded="' + !!S.full[id] + '">' + esc(W(S.full[id] ? 'council.show_less' : 'council.read_whole')) + '</button>' : '') +
      '</div></article>';
  }
  function meMsg(m) {
    var to = m.addressed_to && m.addressed_to !== 'all' ? m.addressed_to : '';
    var note;
    /* Answered, as the store reads it: an answer settled or being written.
       A cut answer is not one (refused before it was sent, or cut when the
       council ended): the question waits, or was never answered. */
    var answered = to && S.c.messages.some(function (x) { return x.kind === 'direct' && x.addressed_to === m.id && x.state !== 'cut'; });
    var waits = (m.notes || []).filter(function (n) { return n.indexOf('waiting_') === 0; })[0];
    if (to && !answered && ended()) note = W('council.direct_unanswered_ended');
    else if (to && !answered && waits) note = window.tOr('council.direct_waiting.' + waits.slice(8), W('council.direct_waiting.error'));
    else if (to) note = W('council.me_direct_note');
    else {
      var read = S.c.messages.some(function (x) { return x.seat && x.state === 'done' && x.read_up_to >= m.seq; });
      if (read) note = W('council.me_read');
      else if (S.c.council.status === 'paused') note = W('council.me_read_on_continue');
      else {
        var next = writingSeat() || (S.c.waiting || [])[0];
        note = next ? esc(W('council.me_next_reads')).replace('{name}', nm(next)) : esc(W('council.me_next_round'));
        return '<article class="msg msg-me" aria-label="' + esc(W('council.me')) + '"><div class="msg-in"><div class="bubble" data-person-colour="sky" ' + own(m.text) + '>' + esc(m.text) + '</div><p class="msg-meta">' + note + '</p></div>' + tile('me') + '</article>';
      }
    }
    return '<article class="msg msg-me" aria-label="' + esc(W('council.me')) + '"><div class="msg-in"><div class="bubble" data-person-colour="sky" ' + own(m.text) + '>' + esc(m.text) + '</div>' +
      '<p class="msg-meta">' + (to ? esc(W('council.to_seat')).replace('{name}', nm(to)) + ' ' : '') + esc(note) + '</p></div>' + tile('me') + '</article>';
  }
  function roundItems(list) {
    var out = [];
    var quiet = [];
    function flush() {
      if (!quiet.length) return;
      out.push('<p class="quiet">' + tiles(quiet) + ' ' + esc(window.kazmaCount('council.nothing_to_add', quiet.length)) + '</p>');
      quiet = [];
    }
    list.forEach(function (m) {
      if (m.kind === 'short' && m.state === 'done') { quiet.push(m.seat); return; }
      flush();
      out.push(m.kind === 'me' ? meMsg(m) : msg(m));
    });
    flush();
    return out.join('');
  }
  function capOptions(amounts, selected, offerUnlimited) {
    var html = amounts.map(function (v) {
      return '<option value="' + v + '" dir="ltr"' + (selected === v ? ' selected' : '') + '>$' + v + '.00</option>';
    }).join('');
    if (!offerUnlimited || !window.kazmaInstallSettings || !window.kazmaInstallSettings()) return html;
    /* At $20 there is no numeric raise. Never preselect Unlimited. */
    if (!amounts.length) html = '<option value="" disabled' + (!selected ? ' selected' : '') + '>' + esc(W('council.choose')) + '</option>';
    return html + '<option value="unlimited"' + (selected === 'unlimited' ? ' selected' : '') + '>' + esc(W('council.unlimited')) + '</option>';
  }
  function raiseOptions(c) {
    if (c.unlimited) return '';
    var reason = S.c.council.pause_reason;
    var atCap = reason === 'cap' || reason === 'overrun';
    var amounts = [2, 3, 4, 6, 10, 20].filter(function (v) { return v > c.cap && v > c.sum + c.held + c.keepLeft; });
    if ((!atCap || S.raise !== 'unlimited') && amounts.indexOf(S.raise) < 0) S.raise = amounts[0] || 0;
    return capOptions(amounts, S.raise, atCap);
  }
  function capped() {
    var c = costs();
    var council = S.c.council;
    var reason = council.pause_reason;
    var isCap = reason === 'cap' || reason === 'overrun';
    var options = raiseOptions(c);
    /* Calls sent before the pause may still be finishing: never "nothing runs" then. */
    var busy = S.c.messages.some(function (m) { return m.state === 'writing'; });
    /* What is still kept back no longer pays for every final view (a call
       sent twice used part of it): closing with them needs a raise too. */
    var short = c.sum + c.held + c.keepLeft > c.cap + 1e-9;
    var head = reason === 'overrun' ? W('council.overrun.head') : isCap ? W('council.cap.head') : window.tOr('council.pause_head.' + reason, W('council.pause_head.other'));
    var lead = reason === 'overrun' ? esc(W('council.overrun.lead')) : isCap && short ? esc(W('council.cap.lead_short')) : isCap ? esc(W(busy ? 'council.cap.lead_busy' : 'council.cap.lead')).replace('{keep}', usd(c.keepLeft)) : esc(window.tOr('council.pause_lead.' + reason, W('council.pause_lead.other')));
    var unpriced = seats().filter(function (s) { return !s.cost_known; });
    return '<section class="capped" aria-labelledby="cn-cap-h"><h2 id="cn-cap-h">' + esc(head) + '</h2><p>' + lead +
      (isCap && unpriced.length ? ' ' + esc(W('council.cap.unpriced')).replace('{names}', unpriced.map(function (s) { return ltr(s.label); }).join(', ')) : '') + '</p>' +
      '<div class="cap-ways">' +
      (isCap && options.length ? '<div class="cap-way"><h3>' + esc(W('council.cap.raise_h')) + '</h3><p>' + esc(W('council.cap.raise_p')) + '</p><div class="cap-act"><label class="sr-only" for="cn-raise">' + esc(W('council.cap.new_cap')) + '</label><select id="cn-raise" class="form-select" data-on="raise">' +
        options + '</select><button type="button" class="btn btn-primary" data-do="raise"' + (S.busy || !S.raise ? ' disabled' : '') + '>' + esc(W('council.cap.raise_go')) + '</button></div></div>' : '') +
      (!isCap ? '<div class="cap-way"><h3>' + esc(W('council.continue')) + '</h3><p>' + esc(W('council.cap.continue_p')) + '</p><div class="cap-act"><button type="button" class="btn btn-primary" data-do="resume"' + (S.busy ? ' disabled' : '') + '>' + ic('play') + esc(W('council.continue')) + '</button></div></div>' : '') +
      (reason === 'overrun' || (isCap && short) ? '' : '<div class="cap-way"><h3>' + esc(W('council.cap.close_h')) + '</h3><p>' + esc(W('council.cap.close_p')) + '</p><div class="cap-act"><button type="button" class="btn btn-secondary" data-do="close" data-val="1"' + (S.busy ? ' disabled' : '') + '>' + esc(W('council.cap.close_go')) + '</button></div></div>') +
      '<div class="cap-way"><h3>' + esc(W('council.cap.end_h')) + '</h3><p>' + esc(W('council.cap.end_p')) + '</p><div class="cap-act"><button type="button" class="btn btn-outline" data-do="close" data-val="0"' + (S.busy ? ' disabled' : '') + '>' + esc(W('council.cap.end_go')) + '</button></div></div>' +
      '</div></section>';
  }
  function asked() {
    var c = S.c.council;
    return '<section class="asked"><h2 ' + own(c.subject) + '>' + esc(c.subject) + '</h2>' +
      '<p class="hint">' + ic('alert') + '<span>' + esc(W('council.known_only')) + '</span></p>' +
      (c.sealed_view && !ended() ? '<p class="hint sealed-note">' + ic('lock') + '<span>' + esc(W('council.sealed_kept')) + '</span></p>' : '') + '</section>';
  }
  function discussion() {
    var c = S.c.council;
    var byRound = {};
    var closes = [];
    S.c.messages.forEach(function (m) {
      if (m.kind === 'close') { closes.push(m); return; }
      var r = Number(m.round) || 1;
      (byRound[r] = byRound[r] || []).push(m);
    });
    var rounds = Object.keys(byRound).map(Number).sort(function (a, b) { return a - b; });
    var last = rounds.length ? rounds[rounds.length - 1] : 1;
    var html = rounds.map(function (r) {
      var list = byRound[r];
      var key = 'r' + r;
      var foldable = r < last || (r === 1 && band() !== 2 && last > 1);
      var shown = S.fold[key] == null ? !(foldable && (band() !== 2 || r < last - 1)) : S.fold[key];
      if (!foldable) shown = true;
      var said = list.filter(function (m) { return m.seat && m.kind !== 'direct' && m.state === 'done'; }).length;
      var title = roundName(r);
      var extra = r === 1 ? esc(W('council.opening_alone')) : esc(window.kazmaCount('council.n_answers', said));
      if (!foldable) return '<section class="round"><h3 class="round-now">' + esc(title) + ' <span class="muted">' + extra + '</span></h3>' + roundItems(list) + '</section>';
      return '<section class="round"><h3><button type="button" data-do="fold" data-id="' + key + '" aria-expanded="' + shown + '">' + ic('right', 'turn') + esc(title) + '<span class="muted">' + extra + '</span></button></h3>' + (shown ? roundItems(list) : '') + '</section>';
    }).join('');
    if (closes.length) html += '<section class="round"><h3 class="round-now">' + esc(W('council.final_views')) + '</h3>' + closes.map(function (m) { return msg(m, { open: true }); }).join('') + '</section>';
    var waiting = (S.c.waiting || []).filter(function (k) { return k !== writingSeat(); });
    if (c.status === 'running' && waiting.length) html += '<p class="quiet">' + esc(W('council.then')) + ' ' + tiles(waiting) + '</p>';
    return '<div class="talk scroll" id="cn-talk" tabindex="-1">' + (c.status === 'paused' ? capped() : '') + asked() + html + '</div>';
  }

  /* ── The points ────────────────────────────────────────────────── */
  function sides(p) {
    var by = function (s) { return active().filter(function (k) { return stanceOf(p, k) === s; }); };
    return '<span class="sides">' + ['a', 'd', 'u', 'n'].map(function (s) { return [s, by(s)]; }).filter(function (x) { return x[1].length; }).map(function (x) {
      return '<span class="sides-' + x[0] + '">' + (x[0] === 'n' ? '<span class="sides-word">' + esc(stanceWord('n')) + '</span>' : mark(x[0])) + '<span class="sr-only">' + esc(stanceWord(x[0])) + '</span>' + tiles(x[1]) + '</span>';
    }).join('') + '</span>';
  }
  function pointsCol() {
    return '<aside class="pcol scroll" id="cn-pcol" aria-label="' + esc(W('council.tab.points')) + '"><h2>' + esc(W('council.where_they_stand')) + '</h2>' +
      (points().length ? ordered().map(function (p) {
        return '<button type="button" class="pitem" data-do="point" data-id="' + p.number + '"><span class="pitem-top"><bdi class="pno">' + esc(pid(p.number)) + '</bdi>' + statusTag(p) + '</span><span class="pitem-name" ' + own(p.statement) + '>' + esc(p.statement) + '</span>' + sides(p) + '</button>';
      }).join('') : '<p class="muted fine">' + esc(W('council.points_none_yet')) + '</p>') + '</aside>';
  }
  function headline() {
    var total = points().length;
    var agreed = points().filter(function (p) { return statusOf(p) === 'unproven'; }).length;
    var top = ordered()[0];
    var gap = top && splitOf(top) > 0;
    return '<h2 class="headline">' + esc(window.kazmaCount('council.points_head', total, { agreed: num(agreed) })) +
      (gap ? ' <span>' + esc(W('council.most_divided')) + ' <button type="button" class="more" data-do="point" data-id="' + top.number + '" ' + own(top.name) + '>' + esc(top.name) + '</button></span>' : '') + '</h2>' +
      '<p class="hint">' + ic('alert') + '<span>' + esc(W('council.not_proven_note')) + '</span></p>';
  }
  var GROUPS = {
    all: function () { return true; }, split: function (s) { return s === 'dispute' || s === 'standing'; },
    open: function (s) { return s === 'open'; }, unproven: function (s) { return s === 'unproven'; },
  };
  function filters() {
    var band_ = { split: 'dispute', open: 'open', unproven: 'unproven' };
    return '<div class="filters" role="group" aria-label="' + esc(W('council.show')) + '">' + Object.keys(GROUPS).map(function (g) {
      var c = points().filter(function (p) { return GROUPS[g](statusOf(p)); }).length;
      if (!c) return '';
      return '<button type="button" data-do="filter" data-val="' + g + '" aria-pressed="' + (S.filter === g) + '">' + (band_[g] ? '<span class="st st-' + band_[g] + '"><i class="st-band" aria-hidden="true"></i></span>' : '') + esc(W('council.filter.' + g)) + ' <span class="n">' + num(c) + '</span></button>';
    }).join('') + '</div>';
  }
  function plist() {
    var l = ordered().filter(function (p) { return GROUPS[S.filter](statusOf(p)); });
    return l.length ? l : ordered();
  }
  function cell(p, k, i, j) {
    var s = stanceOf(p, k);
    var st = (p.stances || {})[k] || {};
    var b = band();
    var why = st.why || '';
    var words = b === 9 || !why ? '' : '<span class="cell-why" ' + own(why) + '>' + esc(why) + '</span>';
    var label = plain(k) + ', ' + pid(p.number) + ': ' + stanceWord(s) + (why ? '. ' + why : '') + (st.changed ? '. ' + W(st.no_reason ? 'council.changed_no_reason' : 'council.changed') : '');
    var rest = seat(k).status !== 'active' ? 'is-rest' : '';
    return '<td class="' + rest + '"><button type="button" class="cell c-' + s + '" tabindex="' + (i === 0 && j === 0 ? 0 : -1) + '" data-grid="' + i + ',' + j + '" data-do="open" data-id="' + p.number + '" aria-label="' + esc(label) + '" title="' + esc(why) + '"><span class="cell-word">' + (s === 'n' ? '' : mark(s)) + esc(stanceWord(s)) + '</span>' + words +
      (st.changed ? '<i class="cell-moved' + (st.no_reason ? ' bare' : '') + '" aria-hidden="true">' + (st.no_reason ? '!' : ic('go', 'flip')) + '</i>' : '') + '</button></td>';
  }
  function grid() {
    var ks = seats().map(function (s) { return s.letter; });
    var rows = plist();
    var open = rows.find(function (p) { return p.number === S.open; });
    var b = band();
    return '<div class="table-container"><table class="pgrid n' + b + (open ? ' is-short' : '') + '" aria-label="' + esc(W('council.grid_label')) + '"><colgroup><col class="col-p">' + ks.map(function () { return '<col>'; }).join('') + '</colgroup>' +
      '<thead><tr><th scope="col" class="col-p"><span class="legend"><span>' + mark('a') + esc(stanceWord('a')) + '</span><span>' + mark('d') + esc(stanceWord('d')) + '</span><span>' + mark('u') + esc(stanceWord('u')) + '</span><span><i class="cell-moved" aria-hidden="true">' + ic('go', 'flip') + '</i>' + esc(W('council.legend_changed')) + '</span><span><i class="cell-moved bare" aria-hidden="true">!</i>' + esc(W('council.legend_no_reason')) + '</span></span></th>' +
      ks.map(function (k) {
        var s = seat(k);
        var d = doing(k);
        return '<th scope="col" class="' + (s.status !== 'active' ? 'is-rest' : '') + '"><button type="button" class="colhead is-' + d[0] + '" data-do="work" data-k="' + k + '" title="' + esc(W('council.open_work')) + '">' + tile(k) + '<span class="colhead-in">' + nm(k) + '<small>' + (d[0] === 'writing' ? '<i class="pulse" aria-hidden="true"></i>' + esc(d[1]) : d[0] === 'resting' || d[0] === 'out' || d[0] === 'failed' ? esc(d[1]) : money(s)) + '</small></span></button></th>';
      }).join('') + '</tr></thead><tbody>' +
      rows.map(function (p, i) {
        return '<tr class="' + (S.open === p.number ? 'is-open' : '') + '"><th scope="row"><button type="button" class="prow" data-do="open" data-id="' + p.number + '" aria-expanded="' + (S.open === p.number) + '"><span class="prow-top"><bdi class="pno">' + esc(pid(p.number)) + '</bdi><span class="prow-name" ' + own(p.name) + '>' + esc(p.name) + '</span>' + ic('down', 'turnv') + '</span><span class="prow-text" ' + own(p.statement) + '>' + esc(p.statement) + '</span>' + statusTag(p) + '</button></th>' +
          ks.map(function (k, j) { return cell(p, k, i, j); }).join('') + '</tr>';
      }).join('') + '</tbody></table></div>' + (open ? detail(open, true) : '');
  }
  function cards() {
    return '<div class="plist">' + plist().map(function (p) {
      return '<section class="pcard' + (S.open === p.number ? ' is-open' : '') + '"><button type="button" class="prow" data-do="open" data-id="' + p.number + '" aria-expanded="' + (S.open === p.number) + '"><span class="prow-top"><bdi class="pno">' + esc(pid(p.number)) + '</bdi>' + statusTag(p) + ic('down', 'turnv') + '</span><span class="prow-name" ' + own(p.name) + '>' + esc(p.name) + '</span><span class="prow-say" ' + own(p.statement) + '>' + esc(p.statement) + '</span>' + sides(p) + '</button>' + (S.open === p.number ? detail(p) : '') + '</section>';
    }).join('') + '</div>';
  }
  function voice(p, k) {
    var st = (p.stances || {})[k] || {};
    var why = st.why || '';
    return '<button type="button" class="voice" data-do="work" data-k="' + k + '">' + tile(k) + '<span>' + nm(k) +
      (why ? '<span class="voice-why" ' + own(why) + '>' + esc(why) + '</span>' : '') +
      (st.changed ? '<span class="because' + (st.no_reason ? ' warn' : '') + '">' + esc(W(st.no_reason ? 'council.changed_no_reason' : 'council.changed')) + '</span>' : '') + '</span></button>';
  }
  function side(p, s) {
    var ks = active().filter(function (k) { return stanceOf(p, k) === s; });
    return '<section class="side side-' + s + '"><h4>' + mark(s) + esc(W(s === 'a' ? 'council.side_agree' : 'council.side_against')) + '</h4>' +
      (ks.length ? ks.map(function (k) { return voice(p, k); }).join('') : '<p class="muted nobody">' + esc(W(s === 'a' ? 'council.nobody_agrees' : 'council.nobody_against')) + '</p>') + '</section>';
  }
  function detail(p, titled) {
    var un = active().filter(function (k) { var s = stanceOf(p, k); return s === 'u' || s === 'n'; });
    var rest = un.length ? '<section class="unsure"><h4>' + esc(W('council.neither_side')) + '</h4>' + un.map(function (k) {
      return stanceOf(p, k) === 'n' ? '<p class="voice">' + tile(k) + '<span>' + nm(k) + '<span class="voice-why">' + esc(W('council.no_position_yet')) + '</span></span></p>' : voice(p, k);
    }).join('') + '</section>' : '';
    var by = p.reworded_by ? W('council.reworded_by', { seat: p.reworded_by }) : W('council.opened_by', { seat: p.opened_by });
    return '<div class="detail" id="cn-detail-' + p.number + '">' + (titled ? '<header class="detail-h"><div><h3 ' + own(p.statement) + '><bdi class="pno">' + esc(pid(p.number)) + '</bdi> ' + esc(p.statement) + '</h3><p class="muted fine">' + esc(by) + '</p></div><button type="button" class="btn-icon btn-sm" data-do="open" data-id="' + p.number + '" aria-label="' + esc(W('council.close_point')) + '">' + ic('x') + '</button></header>' : '<p class="muted fine">' + esc(by) + '</p>') +
      '<p class="srcline"><span class="warn">' + esc(W('council.no_source')) + '</span></p>' +
      '<div class="room">' + side(p, 'a') + '<i class="room-line" aria-hidden="true"></i>' + side(p, 'd') + '</div>' + rest + '</div>';
  }
  function pointsView() {
    if (!points().length) {
      return '<div class="points scroll" id="cn-points" tabindex="-1"><h2 class="headline">' + esc(W('council.tab.points')) + '</h2><p class="muted">' + esc(W('council.points_none_yet')) + '</p></div>';
    }
    return '<div class="points scroll" id="cn-points" tabindex="-1">' + headline() + filters() + (roomy() ? grid() : cards()) + '</div>';
  }

  /* ── One model's own work ──────────────────────────────────────── */
  function work() {
    var k = S.work;
    var s = seat(k);
    var d = doing(k);
    var mine = S.c.messages.filter(function (m) { return m.seat === k; });
    var changed = points().filter(function (p) { var st = (p.stances || {})[k]; return st && st.changed; });
    var asked = s.model;
    var answeredAs = mine.map(function (m) { return m.model_answered; }).filter(function (x) { return x && x !== asked; });
    var thinkingOn = !!S.c.council.thinking_shown;
    var byRound = {};
    mine.forEach(function (m) { var r = m.kind === 'close' ? 'close' : String(m.round); (byRound[r] = byRound[r] || []).push(m); });
    var sections = Object.keys(byRound).sort(function (a, b) { return a === 'close' ? 1 : b === 'close' ? -1 : Number(a) - Number(b); }).map(function (r) {
      var title = r === 'close' ? W('council.final_view') : roundName(r);
      return '<section class="did"><h3>' + esc(title) + (r === '1' ? '<span class="muted">' + esc(W('council.written_alone')) + '</span>' : '') + '</h3>' + byRound[r].map(function (m) {
        var think = '';
        if (thinkingOn && m.thinking) think = '<details class="thinking"><summary>' + esc(W('council.its_thinking')) + '</summary>' + para(m.thinking, 'body') + '</details>';
        var cost = m.state === 'done' ? msgMoney(m) : '';
        if (m.kind === 'short') return '<p class="muted">' + esc(W('council.had_nothing')) + '</p>';
        if (m.state !== 'done') return msg(m, { open: true });
        return (m.kind === 'direct' ? '<p class="tag">' + esc(W('council.answered_you')) + '</p>' : '') + (m.gist ? para(m.gist, 'gist') : '') + (bodyOf(m) ? para(bodyOf(m), 'body') : '') + posRow(m) + cost + think;
      }).join('') + '</section>';
    }).join('');
    return '<aside class="work" aria-labelledby="cn-work-h">' +
      '<div class="work-top"><button type="button" class="btn btn-ghost btn-sm only-phone" data-do="unwork">' + ic('left', 'flip') + esc(W('council.back')) + '</button>' + (phoneQ.matches ? '' : strip()) +
      '<button type="button" class="btn-icon btn-sm only-wide" data-do="unwork" aria-label="' + esc(W('council.close')) + '">' + ic('x') + '</button></div>' +
      '<div class="work-in scroll" id="cn-work" tabindex="-1">' +
      '<header class="work-head">' + tile(k, 'lg') + '<div><h2 id="cn-work-h" tabindex="-1">' + nm(k) + '</h2><p>' + esc(W('council.from')).replace('{provider}', ltr(s.provider_label || s.provider)) + ' <span class="muted">' +
      (answeredAs.length ? esc(W('council.asked_other')).replace('{asked}', ltr(asked, 'mono')).replace('{answered}', ltr(answeredAs[0], 'mono')) : esc(W('council.asked_same')).replace('{asked}', ltr(asked, 'mono'))) + '</span></p></div>' +
      (ended() || s.status === 'out' ? '' : '<div class="row"><button type="button" class="btn btn-secondary btn-sm" data-do="ask" data-k="' + k + '">' + esc(W('council.ask_directly')) + '</button><button type="button" class="btn btn-ghost btn-sm" data-do="rest" data-k="' + k + '">' + esc(W(s.status === 'resting' ? 'council.bring_back' : 'council.rest_it')) + '</button></div>') + '</header>' +
      '<p class="facts"><span class="is-' + d[0] + '">' + (d[0] === 'writing' ? '<i class="pulse" aria-hidden="true"></i>' : '') + esc(d[1]) + '</span><span>' + (s.cost_known ? (s.estimated ? esc(W('council.up_to')) + ' ' : '') + usd(s.cost_usd) : esc(W('council.no_price_on_record'))) + '</span><span>' + esc(window.kazmaCount('council.n_tokens', s.tokens || 0, { n: num(s.tokens || 0) })) + '</span>' + tally(s) + '</p>' +
      (s.status === 'out' ? '<p class="hint">' + ic('alert') + '<span>' + esc(window.tOr('council.out.' + s.out_reason, W('council.out.other'))) + '</span></p>' : '') +
      (changed.length ? '<section class="changed"><h3>' + esc(W('council.where_changed')) + '</h3><ul class="pos">' + changed.map(function (p) {
        var st = p.stances[k];
        var sk = STANCE_KEY[st.stance] || 'u';
        return '<li>' + pChip(p.number) + ' <span class="pos-name" ' + own(p.name) + '>' + esc(p.name) + '</span><span class="sv sv-' + sk + '">' + mark(sk) + esc(stanceWord(sk)) + '</span>' + (st.no_reason ? '<span class="because warn">' + esc(W('council.changed_no_reason')) + '</span>' : '<span class="because" ' + own(st.why) + '>' + esc(st.why) + '</span>') + '</li>';
      }).join('') + '</ul></section>' : '') +
      (sections || '<p class="muted">' + esc(W('council.not_spoken_yet')) + '</p>') +
      '<p class="muted fine">' + esc(W(thinkingOn ? 'council.thinking_on' : 'council.thinking_off')) + '</p></div></aside>';
  }

  /* ── Costs ─────────────────────────────────────────────────────── */
  function costsView() {
    var c = costs();
    var at = 0;
    var pc = function (v) { return c.cap ? (Math.max(0, v) / c.cap * 100).toFixed(2) + '%' : '0%'; };
    function row(head, v, known, cls, tok, upTo) {
      var track = c.unlimited ? '' : '<td class="track"><span class="fall ' + (known ? cls || '' : 'none-yet') + '" style="margin-inline-start:' + pc(at) + ';width:' + pc(known ? v : 0) + '"></span></td>';
      var r = '<tr><th scope="row">' + head + '</th>' + track + '<td>' + (known ? (upTo ? esc(W('council.up_to')) + ' ' : '') + usd(v) : '<span class="muted">' + esc(W('council.no_price')) + '</span>') + '</td><td class="only-wide">' + (tok != null ? esc(window.kazmaCount('council.n_tokens', tok, { n: num(tok) })) : '') + '</td></tr>';
      at += known ? v : 0;
      return r;
    }
    var unpriced = seats().filter(function (s) { return !s.cost_known; });
    var paused = S.c.council.status === 'paused';
    var options = paused ? raiseOptions(c) : '';
    return '<div class="costs scroll" id="cn-costs" tabindex="-1"><h2 class="headline">' + spentLine() + (c.unlimited ? '' : ' <span>' + esc(W('council.costs_note')) + '</span>') + '</h2>' +
      '<div class="table-container"><table class="fallt"><thead><tr><th scope="col"><span class="sr-only">' + esc(W('council.model')) + '</span></th>' + (c.unlimited ? '' : '<th scope="col">' + esc(W('council.cap_word')) + ' ' + usd(c.cap) + '</th>') + '<th scope="col">' + esc(W('council.cost')) + '</th><th scope="col" class="only-wide">' + esc(W('council.tokens')) + '</th></tr></thead><tbody>' +
      seats().map(function (s) { return row(tile(s.letter) + nm(s.letter), s.cost_usd, s.cost_known, '', s.tokens || 0, s.estimated); }).join('') +
      (c.unlimited || c.ended || !(c.keepLeft > 0) ? '' : row('<span class="keep-sw" aria-hidden="true"></span>' + esc(W('council.kept_back')), c.keepLeft, true, 'keep', null)) +
      '</tbody></table></div>' +
      (unpriced.length || c.least ? '<div class="notice">' + ic('alert') + '<p>' + esc(W(c.unlimited ? 'council.cap.unpriced' : 'council.unpriced_note')).replace('{names}', unpriced.map(function (s) { return ltr(s.label); }).join(', ')).replace('{tokens}', ltr(num(c.tokens), 'num')).replace('{cap}', ltr(num(c.capTokens), 'num')) + '</p></div>' : '') +
      (c.unlimited || c.ended ? '' : '<div class="raise"><span>' + esc(W('council.cap_line')).replace('{cap}', usd(c.cap)) + '</span>' +
        (paused && options.length ? '<label for="cn-capv">' + esc(W('council.cap.new_cap')) + '</label><select id="cn-capv" class="form-select" data-on="raise">' + options + '</select><button type="button" class="btn btn-primary btn-sm" data-do="raise"' + (S.busy || !S.raise ? ' disabled' : '') + '>' + esc(W('council.cap.raise_go')) + '</button>' : '<span class="muted">' + esc(W('council.cap_running')) + '</span>') + '</div>') +
      '</div>';
  }

  /* ── Finished ──────────────────────────────────────────────────── */
  function result() {
    var c = S.c.council;
    var closes = {};
    S.c.messages.forEach(function (m) { if (m.kind === 'close' && m.seat) closes[m.seat] = m; });
    var any = Object.keys(closes).some(function (k) { return closes[k].state === 'done'; });
    var mins = c.ended_at && c.created_at ? Math.max(1, Math.round((c.ended_at - c.created_at) / 60)) : 0;
    var views = seats().map(function (s) {
      var m = closes[s.letter];
      var body = m && m.state === 'done' && m.text ? para(m.text, 'body') : '<p class="muted">' + esc(W(m ? 'council.no_final_view' : 'council.not_asked_final')) + '</p>';
      return '<article class="view">' + tile(s.letter) + '<div><p class="voice-head">' + nm(s.letter) + '</p>' + body + '</div></article>';
    }).join('');
    return '<div class="result scroll" id="cn-result" tabindex="-1"><div class="res-main">' +
      '<section class="res-sum"><h2 ' + own(c.subject) + '>' + esc(c.subject) + '</h2>' +
      (c.status === 'cancelled' ? '<p class="hint">' + ic('stop') + '<span>' + esc(W('council.ended_without')) + '</span></p>' : '') + '</section>' +
      '<section><h2>' + esc(W('council.final_views')) + '</h2><p class="muted">' + esc(W(any ? 'council.own_words' : 'council.no_final_views')) + '</p><div class="views">' + views + '</div></section>' +
      (c.sealed_view ? '<section><h2>' + esc(W('council.sealed_h')) + '</h2><p class="muted">' + esc(W('council.sealed_p')) + '</p><blockquote class="sealed" data-person-colour="sky" ' + own(c.sealed_view) + '>' + esc(c.sealed_view) + '</blockquote></section>' : '') +
      '</div><aside class="res-side"><dl class="facts2"><dt>' + esc(W('council.rounds')) + '</dt><dd>' + num(c.round) + '</dd>' +
      (mins ? '<dt>' + esc(W('council.time')) + '</dt><dd>' + esc(window.kazmaCount('council.n_minutes', mins)) + '</dd>' : '') +
      '<dt>' + esc(W('council.cost')) + '</dt><dd>' + spentLine() + '</dd><dt>' + esc(W('council.models')) + '</dt><dd>' + tiles(seats().map(function (s) { return s.letter; })) + '</dd></dl>' +
      '<p class="muted fine">' + esc(W('council.not_memory')) + '</p></aside></div>';
  }

  /* ── New council ───────────────────────────────────────────────── */
  function optionOf(ref) { return S.list.options.find(function (o) { return o.ref === ref; }); }
  function estUsd(n) {
    var e = S.est && S.est.rounds && S.est.rounds[String(n)];
    return e ? Number(e.usd) || 0 : 0;
  }
  function newView() {
    var f = S.form;
    var L = S.list;
    if (!L.loaded) {
      return '<div class="new scroll" id="cn-new"><p class="notice' + (L.failed ? ' notice-danger' : '') + '" role="status">' + esc(W(L.failed ? 'council.load_failed' : 'council.loading')) + '</p></div>';
    }
    var picks = f.picks;
    var full = picks.length >= 9;
    var groups = {};
    L.options.forEach(function (o) { (groups[o.provider_label] = groups[o.provider_label] || []).push(o); });
    var byProvider = {};
    picks.forEach(function (r) { var o = optionOf(r); if (o) (byProvider[o.provider_label] = byProvider[o.provider_label] || []).push(o.model); });
    var twins = Object.keys(byProvider).filter(function (p) { return byProvider[p].length > 1; });
    var unpriced = picks.map(optionOf).filter(function (o) { return o && !o.price; });
    var least = unpriced.length > 0;
    /* The list every picker reads (models/options.py): the default a
       provider's location does not serve (`served` false) is listed, marked
       as the other pickers mark it, and cannot be chosen: its seat would be
       refused (council/seat.py check_seat). A model whose provider's last
       check failed to chat (`failing`) is marked unavailable, and why, as the
       chat's picker marks it, and cannot be chosen unless it already sits. */
    function option(o) {
      var on = picks.indexOf(o.ref) >= 0;
      var unserved = o.served === false;
      var failing = o.failing ? String(o.failing) : '';
      var off = (full || unserved || failing) && !on;
      var add = S.est && S.est.adds ? S.est.adds[o.ref] : undefined;
      var price = unserved ? '<span class="warn">' + esc(W('common.ui.model_not_served_here')) + '</span>'
        : failing ? '<span class="warn">' + esc(failing === 'down' ? W('common.ui.model_provider_down') : W('common.ui.model_provider_chat_failing')) + '</span>'
        : !o.price ? '<span class="warn">' + esc(W('council.cost_unknown')) + '</span>'
        : (Number(o.price.input) === 0 && Number(o.price.output) === 0) ? esc(W('council.free'))
          : add != null ? '<bdi dir="ltr" class="num">' + (on ? '' : '+') + '$' + Number(add).toFixed(2) + '</bdi>' : '';
      var why = unserved || !!failing || !o.price;
      var letter = on ? LETTERS[picks.indexOf(o.ref)] : '';
      return '<label class="opt' + (on ? ' is-on' : '') + (off ? ' is-off' : '') + (why ? ' has-why' : '') + '"><input type="checkbox" data-on="pick" data-ref="' + esc(o.ref) + '"' + (on ? ' checked' : '') + (off ? ' disabled' : '') + '>' +
        (on ? '<span class="tile" data-seat="' + letter + '" aria-hidden="true">' + letter + '</span>' : '<span class="tile is-empty" aria-hidden="true"></span>') +
        '<span class="opt-n">' + ltr(o.model, 'nm') + '</span><span class="opt-c' + (why ? ' is-why' : '') + '">' + price + '</span></label>';
    }
    var makers = Object.keys(groups).sort().map(function (p) {
      return '<fieldset class="maker-g"><legend>' + ltr(p) + '</legend>' + groups[p].map(option).join('') + '</fieldset>';
    }).join('');
    var e3 = estUsd(3);
    var unlimited = f.cap === 'unlimited';
    var capW = !unlimited && f.cap ? Math.min(100, e3 / f.cap * 100) : 0;
    var keep = S.est && S.est.close_reserve ? Number(S.est.close_reserve.usd) || 0 : 0;
    var canStart = picks.length >= 2 && f.subject.trim() && !f.busy;
    var side = '<aside class="new-side"><h2>' + esc(W('council.this_council')) + '</h2>' +
      '<div class="table10" role="group" aria-label="' + esc(W('council.ten_seats')) + '">' + LETTERS.split('').map(function (x, i) {
        var r = picks[i];
        var o = r ? optionOf(r) : null;
        return r ? '<button type="button" data-do="unpick" data-ref="' + esc(r) + '" title="' + esc(W('council.remove', { name: o ? o.model : r })) + '" aria-label="' + esc(W('council.remove', { name: o ? o.model : r })) + '"><span class="tile" data-seat="' + x + '">' + x + '</span></button>' : '<span class="tile is-empty"></span>';
      }).join('') + tile('me') + '</div>' +
      '<div class="est">' + (picks.length >= 2 ? '<p class="est-big">' + esc(W(least ? 'council.at_least' : 'council.about')) + ' ' + usd(e3) + '</p><p>' + esc(W('council.for_three')) + '</p>' +
        '<dl class="facts2"><dt>' + esc(W('council.six_rounds')) + '</dt><dd>' + usd(estUsd(6)) + '</dd><dt>' + esc(W('council.ten_rounds')) + '</dt><dd>' + usd(estUsd(10)) + '</dd><dt>' + esc(W('council.kept_for_final')) + '</dt><dd>' + usd(keep) + '</dd></dl>' +
        '<p class="muted fine">' + esc(W('council.estimate_only')) + '</p>' : '<p class="muted">' + esc(W('council.choose_two')) + '</p>') +
        (S.estFailed ? '<p class="hint">' + ic('alert') + '<span>' + esc(W('council.estimate_failed')) + '</span></p>' : '') +
        (unpriced.length ? '<p class="hint">' + ic('alert') + '<span>' + esc(W(unlimited ? 'council.cap.unpriced' : 'council.unpriced_pick')).replace('{names}', unpriced.map(function (o) { return ltr(o.model); }).join(', ')) + '</span></p>' : '') +
        (picks.length > 5 ? '<p class="hint">' + ic('alert') + '<span>' + esc(W('council.more_than_five')) + '</span></p>' : '') + '</div>' +
      '<div class="capset"><label for="cn-cap">' + esc(W('council.spend_no_more')) + '</label><select id="cn-cap" class="form-select" data-on="cap">' + capOptions([1, 2, 3, 4, 6, 10, 20], f.cap, true) + '</select>' +
        (unlimited ? '' : '<span class="meter" aria-hidden="true"><i style="width:' + capW.toFixed(1) + '%"></i></span><p class="muted fine">' + esc(W('council.cap_tokens_line')) + '</p>') + '</div>' +
      '<button type="button" class="btn btn-primary btn-lg btn-full" data-do="start"' + (canStart ? '' : ' disabled') + '>' + esc(W('council.start')) + '</button>' +
      (f.error ? '<p class="hint" role="alert">' + ic('alert') + '<span>' + esc(f.error) + '</span></p>' : '') + '</aside>';
    return '<div class="new scroll" id="cn-new" tabindex="-1"><div class="new-main">' +
      '<section><label class="big-label" for="cn-subject">' + esc(W('council.what_discuss')) + '</label>' +
      '<textarea id="cn-subject" class="form-textarea" rows="4" data-on="subject" maxlength="4000" ' + (f.subject ? own(f.subject) : '') + '>' + esc(f.subject) + '</textarea>' +
      '<p class="hint">' + ic('alert') + '<span>' + esc(W('council.known_only')) + '</span></p></section>' +
      '<section><div class="sec-head"><h2 class="big-label">' + esc(W('council.who_sits')) + '</h2>' + (L.suggested.length >= 2 ? '<button type="button" class="btn btn-ghost btn-sm" data-do="suggest">' + esc(W('council.use_suggested')) + '</button>' : '') + '</div>' +
      '<p class="muted">' + esc(W('council.two_to_nine')) + '</p>' +
      (L.unavailable ? '<p class="notice notice-warning">' + esc(W('council.models_unavailable')) + '</p>' : '') +
      (!L.options.length ? '<p class="notice">' + esc(W('council.no_models')) + ' <a class="more" href="/settings">' + esc(W('council.add_key')) + '</a></p>' : '') +
      (twins.length ? '<p class="hint warn-hint">' + ic('alert') + '<span>' + twins.map(function (p) { return esc(W('council.twins')).replace('{models}', byProvider[p].map(function (m) { return ltr(m); }).join(isAr() ? ' و' : ' and ')).replace('{provider}', ltr(p)); }).join(' ') + '</span></p>' : '') +
      (full ? '<p class="hint">' + ic('alert') + '<span>' + esc(W('council.nine_most')) + '</span></p>' : '') +
      '<div class="makers">' + makers + (L.no_key.length ? '<div class="maker-g nokey"><p>' + esc(W('council.no_key_yet')) + ' ' + L.no_key.map(function (x) { return ltr(x); }).join(isAr() ? '، ' : ', ') + '. <a class="more" href="/settings">' + esc(W('council.add_key')) + '</a></p></div>' : '') + '</div></section>' +
      '<section class="opts"><h2 class="big-label">' + esc(W('council.before_start')) + '</h2>' +
      '<div class="opt-row"><label class="toggle"><input type="checkbox" id="cn-seal" data-on="seal"' + (f.seal ? ' checked' : '') + '><span class="toggle-slider"></span></label><div class="grow"><label for="cn-seal"><strong>' + esc(W('council.seal_label')) + '</strong></label><p class="muted">' + esc(W('council.seal_p')) + '</p>' +
      (f.seal ? (f.sealed ? '<p class="sealed-ok" data-person-colour="sky">' + ic('lock') + '<span>' + esc(W('council.sealed_ok')) + '</span><button type="button" class="more" data-do="unseal">' + esc(W('council.open_it')) + '</button></p>'
        : '<label class="sr-only" for="cn-view">' + esc(W('council.seal_label')) + '</label><textarea id="cn-view" class="form-textarea" rows="3" data-on="view" maxlength="4000" ' + (f.view ? own(f.view) : '') + '>' + esc(f.view) + '</textarea><button type="button" class="btn btn-secondary btn-sm" data-do="seal">' + ic('lock') + esc(W('council.seal_it')) + '</button>') : '') + '</div></div>' +
      '<details class="limits"' + (f.limits ? ' open' : '') + '><summary data-do="limits">' + ic('right', 'turn') + '<strong>' + esc(W('council.limits')) + '</strong> <span class="muted">' + esc(W('council.optional')) + '</span></summary><div class="limits-in">' +
      '<label for="cn-rounds">' + esc(W('council.most_rounds')) + '</label><select id="cn-rounds" class="form-select" data-on="rounds">' + [0, 3, 6, 10].map(function (v) { return '<option value="' + v + '"' + (f.rounds === v ? ' selected' : '') + '>' + esc(v ? num(v) : W('council.until_nothing_new')) + '</option>'; }).join('') + '</select>' +
      '<span class="muted fine limits-note">' + esc(W('council.opening_counts')) + '</span></div></details></section></div>' + side + '</div>';
  }

  /* ── Saved ─────────────────────────────────────────────────────── */
  function listView() {
    var L = S.list;
    var head = '<div class="saved-head"><p>' + esc(W('council.intro')) + '</p>' +
      '<label class="find"><span class="sr-only">' + esc(W('council.find')) + '</span>' + ic('search') + '<input id="cn-find" type="search" class="form-input" data-on="find" value="' + esc(S.find) + '" placeholder="' + esc(W('council.find')) + '"></label>' +
      '<button type="button" class="btn btn-primary" data-do="new">' + ic('plus') + esc(W('council.new')) + '</button></div>';
    if (!L.loaded) {
      return '<div class="saved scroll" id="cn-saved">' + head + '<p class="notice' + (L.failed ? ' notice-danger' : '') + '" role="status">' + esc(W(L.failed ? 'council.load_failed' : 'council.loading')) + '</p></div>';
    }
    var q = S.find.trim().toLowerCase();
    var rows = L.councils.filter(function (r) { return !q || String(r.subject || '').toLowerCase().indexOf(q) >= 0; });
    var list = rows.length ? '<ul class="saved-list">' + rows.map(function (r) {
      var letters = (r.seats || []).map(function (s) { return s.letter; });
      var labels = (r.seats || []).map(function (s) { return s.label; }).join(', ');
      var st = r.status === 'paused' ? window.tOr('council.paused.' + r.pause_reason, W('council.paused.other')) : W('council.list_status.' + r.status);
      return '<li data-council="' + esc(r.id) + '"><div class="sv-main"><a class="sv-open" href="#' + esc(r.id) + '"><span ' + own(r.title || r.subject) + '>' + esc(r.title || r.subject) + '</span></a>' +
        '<p class="sv-meta"><span class="sv-st sv-st-' + esc(r.status) + '">' + esc(st) + '</span><span>' + esc(when(r.created_at)) + '</span><span>' + (r.cap_unlimited ? spentLine(r) : esc(W(r.at_least && r.estimated ? 'council.about' : r.at_least ? 'council.at_least' : r.estimated ? 'council.cost_up_to' : 'council.cost')) + ' ' + usd(r.spent_usd)) + '</span></p></div>' +
        '<span class="sv-res">' + (r.points ? '<span>' + esc(W('council.status.unproven')) + ' <b>' + esc(String(r.agreed || 0)) + '</b></span><span>' + esc(W('council.status.dispute')) + ' <b>' + esc(String(r.disputed || 0)) + '</b></span>' : '') + '</span>' +
        '<span class="sv-seats" title="' + esc(labels) + '">' + '<span class="tiles">' + letters.map(function (k) { return '<span class="tile sm" data-seat="' + k + '" aria-hidden="true">' + k + '</span>'; }).join('') + '<span class="sr-only">' + esc(labels) + '</span></span></span>' +
        '<span class="sv-acts"><button type="button" class="btn-icon btn-sm" data-do="delete" data-id="' + esc(r.id) + '" aria-label="' + esc(W('council.delete')) + '" title="' + esc(W('council.delete')) + '">' + ic('trash') + '</button></span></li>';
    }).join('') + '</ul>' : '<div class="none"><p>' + esc(W(q ? 'council.list_no_match' : 'council.list_none')) + '</p></div>';
    return '<div class="saved scroll" id="cn-saved" tabindex="-1">' + head + list + '</div>';
  }

  /* ── The Me box ────────────────────────────────────────────────── */
  function dock() {
    if (S.view === 'new' && phoneQ.matches && S.list.loaded) {
      var picks = S.form.picks;
      var least = picks.some(function (r) { var o = optionOf(r); return o && !o.price; });
      return '<div class="dock start-bar"><p><strong>' + esc(W(least ? 'council.at_least' : 'council.about')) + ' ' + usd(estUsd(3)) + '</strong><span class="muted">' + esc(window.kazmaCount('council.n_models', picks.length)) + '</span></p><button type="button" class="btn btn-primary btn-lg" data-do="start"' + (picks.length >= 2 && S.form.subject.trim() && !S.form.busy ? '' : ' disabled') + '>' + esc(W('council.start')) + '</button></div>';
    }
    if (S.view !== 'council' || !S.c || ended()) return '';
    var to = S.to;
    var act = active();
    if (to !== 'all' && act.indexOf(to) < 0 && !seats().some(function (s) { return s.letter === to && s.status === 'resting'; })) to = S.to = 'all';
    var c = S.c.council;
    var phoneBtn = c.status === 'paused' && (c.pause_reason === 'cap' || c.pause_reason === 'overrun') ? '<button type="button" class="btn btn-primary only-phone" data-do="choose">' + esc(W('council.choose')) + '</button>' : stopBtn('dock');
    return '<form class="dock" data-form="say"><div class="dock-in">' + tile('me') +
      '<label class="sr-only" for="cn-to">' + esc(W('council.to')) + '</label><select id="cn-to" data-on="to" title="' + esc(W('council.who_reads')) + '"><option value="all"' + (to === 'all' ? ' selected' : '') + '>' + esc(W('council.to_all')) + '</option>' +
      seats().filter(function (s) { return s.status !== 'out'; }).map(function (s) { return '<option value="' + s.letter + '"' + (to === s.letter ? ' selected' : '') + '>' + esc(s.letter + ' · ' + s.label) + '</option>'; }).join('') + '</select>' +
      '<label class="sr-only" for="cn-say">' + esc(W('council.your_message')) + '</label><input id="cn-say" type="text" autocomplete="off" maxlength="4000" data-on="draft" dir="' + (S.draft ? dirOf(S.draft) : isAr() ? 'rtl' : 'ltr') + '" value="' + esc(S.draft) + '" placeholder="' + esc(to === 'all' ? W(phoneQ.matches ? 'council.say_short' : 'council.say') : W('council.ask_name', { name: seat(to).label })) + '">' +
      '<button type="submit" class="send" aria-label="' + esc(W('council.send')) + '"' + (S.busy ? ' disabled' : '') + '>' + ic('up') + '</button>' + phoneBtn + '</div>' +
      '<p class="dock-note only-wide">' + esc(W(to === 'all' ? 'council.dock_all' : 'council.dock_one')) + '</p></form>';
  }

  /* ── Painting ──────────────────────────────────────────────────── */
  function mainW() { return root.clientWidth - (S.work && !phoneQ.matches ? 600 : 0); }
  function roomy() { return !phoneQ.matches && mainW() >= ({ 2: 760, 5: 900, 9: 1000 })[band()]; }
  function councilBody() {
    if (!S.cLoaded) {
      return '<div class="saved scroll"><p class="notice' + (S.cFailed ? ' notice-danger' : '') + '" role="status">' + esc(W(S.cFailed ? 'council.open_failed' : 'council.loading')) + '</p>' +
        (S.cFailed ? '<p><button type="button" class="btn btn-secondary" data-do="home">' + esc(W('council.all')) + '</button></p>' : '') + '</div>';
    }
    var phone = phoneQ.matches;
    var t = S.tab;
    if (t === 'result' && !ended()) t = S.tab = 'discussion';
    var beside = !phone && !S.work;
    var w = mainW();
    var view = t === 'points' ? pointsView() : t === 'costs' ? costsView() : t === 'result' ? result()
      : (beside && w >= 720 ? seatsCol() : '') + discussion() + (beside && w >= 1040 && band() !== 9 ? pointsCol() : '');
    var showStrip = phone || (t === 'discussion' && beside && w < 720);
    return bar() + (showStrip ? strip() : '') + '<div class="area area-' + t + (S.work ? ' has-work' : '') + '" role="tabpanel" aria-labelledby="cn-tab-' + t + '">' +
      (phone && S.work ? '<div class="under" inert>' + view + '</div>' : view) + (S.work ? work() : '') + '</div>';
  }
  function body() {
    if (S.view === 'new') return newView();
    if (S.view === 'council') return councilBody();
    return listView();
  }
  function signature(e) {
    return e.id || [e.dataset.do, e.dataset.id, e.dataset.k, e.dataset.to, e.dataset.val, e.dataset.ref].join('|');
  }
  var shape = '';
  function shapeNow() { return [phoneQ.matches, S.c ? roomy() : '', mainW() >= 1040, mainW() >= 720].join(); }
  function paint(focus) {
    var act = document.activeElement;
    var had = act && root.contains(act) ? signature(act) : '';
    var caret = act && root.contains(act) && act.selectionStart != null && act.type !== 'checkbox' ? [act.selectionStart, act.selectionEnd] : null;
    var tops = {};
    root.querySelectorAll('.scroll[id]').forEach(function (e) { tops[e.id] = e.scrollTop; });
    root.dataset.view = S.view;
    root.dataset.seats = S.c ? String(count()) : '';
    root.innerHTML = '<div class="cn-body">' + body() + '</div>' + dock();
    root.querySelectorAll('.scroll[id]').forEach(function (e) { if (tops[e.id] != null) e.scrollTop = tops[e.id]; });
    var back = focus ? root.querySelector(focus) : null;
    if (!back && had) {
      back = Array.prototype.find.call(root.querySelectorAll('button,input,select,textarea,a'), function (e) { return signature(e) === had; });
    }
    if (back) {
      back.focus({ preventScroll: !focus });
      if (caret && back.setSelectionRange) { try { back.setSelectionRange(caret[0], caret[1]); } catch (e) { /* a field without a caret */ } }
    }
    shape = shapeNow();
  }
  /* A live discussion opens where it is being written, not at its top. */
  function atNow() {
    var t = document.getElementById('cn-talk');
    if (t && S.c && live() && !S.work) t.scrollTop = Math.max(0, t.scrollHeight - t.clientHeight);
  }

  /* ── The estimate before starting ──────────────────────────────── */
  var estTimer = 0;
  function estimateSoon() {
    clearTimeout(estTimer);
    estTimer = setTimeout(estimate, 300);
  }
  async function estimate() {
    var body = { seats: S.form.picks, options: S.list.options.map(function (o) { return o.ref; }), subject: S.form.subject };
    try {
      var out = await window.kazmaSave('/api/council/estimate', { method: 'POST', body: body });
      S.est = out;
      S.estFailed = false;
    } catch (err) {
      S.estFailed = true;
    }
    if (S.view === 'new') paint();
  }

  /* ── Where the page is ─────────────────────────────────────────── */
  /* Move inside the page: /council, /council#new, /council#<id>. The URL
     changes through history.pushState, which fires no popstate: the shell's
     navigation answers a popstate (a hash set directly fires one) by loading
     the page again, which flashed "loading" between two copies of this
     script. Back and Forward still work: the shell loads /council again and
     route() reads the hash it lands on. */
  function go(h) {
    /* Only the fragment changes; the rest of the address stays as it is. */
    var next = new URL(location.href);
    next.hash = h;
    if (next.href !== location.href) {
      try { history.pushState(history.state, '', next.href); } catch (e) { location.hash = h; return; }
    }
    route();
  }

  function route() {
    var h = decodeURIComponent(location.hash.slice(1));
    stopListening();
    S.work = null;
    S.open = null;
    S.filter = 'all';
    S.raise = 0;
    if (h === 'new') {
      S.view = 'new';
      S.id = '';
      if (!S.list.loaded) loadList(); else estimateSoon();
    } else if (/^c[0-9a-f]{6,32}$/.test(h)) {
      S.view = 'council';
      if (S.id !== h) { S.c = null; S.cLoaded = false; S.fold = {}; S.full = {}; S.to = 'all'; S.tabChosen = false; }
      S.id = h;
      loadCouncil(h);
    } else {
      S.view = 'list';
      S.id = '';
      S.c = null;
      loadList();
    }
    paint();
  }

  /* ── What each control does ────────────────────────────────────── */
  async function confirmIt(message, label, danger) {
    if (typeof window.kazmaConfirm !== 'function') return false;
    var out = await window.kazmaConfirm({ title: label, message: message, confirmText: label, danger: !!danger });
    return out === true || (out && out.ok === true);
  }
  async function chooseCap(value, select) {
    var raising = select.dataset.on === 'raise';
    var form = S.form;
    var id = S.id;
    if (value === 'unlimited') {
      select.value = raising ? S.raise || '' : form.cap;
      if (!await confirmIt(W('council.unlimited_confirm'), W('council.unlimited_go'), true)) return;
      if (S.id !== id || S.form !== form || !root.isConnected) return;
      if (raising && S.c.council.status !== 'paused') return;
    } else {
      value = Number(value);
    }
    if (raising) S.raise = value;
    else form.cap = value;
    paint('#' + select.id);
  }
  function activeAfterRest(k) {
    return active().filter(function (x) { return x !== k; }).length;
  }
  var DO = {
    home: function () { go(''); },
    new: function () { S.form = freshForm(); S.est = null; if (S.list.limits.cap_usd) S.form.cap = Number(S.list.limits.cap_usd) || 2; go('new'); },
    tab: function (d) { S.tab = d.to; S.tabChosen = true; S.work = null; paint('#cn-tab-' + d.to); atNow(); },
    work: function (d) { S.work = S.work === d.k ? null : d.k; paint(S.work ? '#cn-work-h' : null); var w = document.getElementById('cn-work'); if (w) w.scrollTop = 0; },
    unwork: function () { var k = S.work; S.work = null; paint('[data-do="work"][data-k="' + k + '"]'); },
    me: function () { paint('#cn-say'); },
    choose: function () { S.tab = 'discussion'; S.work = null; paint('#cn-raise'); var t = document.getElementById('cn-talk'); if (t) t.scrollTop = 0; },
    ask: function (d) { S.to = d.k; if (phoneQ.matches) S.work = null; paint('#cn-say'); },
    fold: function (d, b) { S.fold[d.id] = b.getAttribute('aria-expanded') !== 'true'; paint(); },
    full: function (d) { S.full[d.id] = !S.full[d.id]; paint(); },
    point: function (d) { S.open = Number(d.id); S.tab = 'points'; S.tabChosen = true; S.filter = 'all'; if (phoneQ.matches) S.work = null; paint(); showPoint(); },
    open: function (d) { S.open = S.open === Number(d.id) ? null : Number(d.id); paint(); },
    filter: function (d) { S.filter = d.val; paint(); },
    limits: function (d, b, e) { e.preventDefault(); S.form.limits = !S.form.limits; paint('.limits summary'); },
    suggest: function () { S.form.picks = S.list.suggested.slice(0, 9); paint(); estimateSoon(); },
    unpick: function (d) { S.form.picks = S.form.picks.filter(function (r) { return r !== d.ref; }); paint(); estimateSoon(); },
    seal: function () { if (!S.form.view.trim()) { toast(W('council.seal_empty'), 'warning'); return; } S.form.sealed = true; paint(); },
    unseal: function () { S.form.sealed = false; paint('#cn-view'); },
    start: async function () {
      var f = S.form;
      if (f.busy || f.picks.length < 2 || !f.subject.trim()) return;
      f.busy = true;
      f.error = '';
      paint();
      var seatsChosen = f.picks.map(function (r) { var o = optionOf(r); return o ? { provider: o.provider, model: o.model } : null; }).filter(Boolean);
      try {
        var out = await window.kazmaSave('/api/council', {
          method: 'POST',
          body: { subject: f.subject.trim(), seats: seatsChosen, max_rounds: f.rounds, cap_usd: f.cap, cap_tokens: f.cap === 'unlimited' ? undefined : S.list.limits.cap_tokens || 1000000, sealed_view: f.seal && f.view.trim() ? f.view.trim() : '' },
        });
        f.busy = false;
        S.list.loaded = false;
        go(out.id);
      } catch (err) {
        f.busy = false;
        f.error = errText(err);
        paint();
      }
    },
    delete: async function (d) {
      var id = d.id;
      var ok = await confirmIt(W('council.delete_p'), W('council.delete'), true);
      if (!ok) return;
      await act(`/api/council/${encodeURIComponent(id)}`, 'DELETE', undefined, function () {
        toast(W('council.deleted'), 'success');
        if (S.view === 'council') go('');
        else loadList();
      });
    },
    stop: async function () {
      var ok = await confirmIt(W('council.stop_p'), W('council.stop'), true);
      if (!ok) return;
      await act(`/api/council/${encodeURIComponent(S.id)}/stop`, 'POST', {});
    },
    resume: async function () {
      await act(`/api/council/${encodeURIComponent(S.id)}/continue`, 'POST', {}, function () { atNow(); });
    },
    raise: async function () {
      var v = S.raise;
      if (!v) return;
      await act(`/api/council/${encodeURIComponent(S.id)}/continue`, 'POST', { cap_usd: v }, function () {
        toast(v === 'unlimited' ? W('council.unlimited_raised') : W('council.raised', { cap: '$' + v + '.00' }), 'success');
      });
    },
    close: async function (d) {
      var views = d.val === '1';
      if (!views) {
        var ok = await confirmIt(W('council.end_p'), W('council.cap.end_go'), true);
        if (!ok) return;
      }
      await act(`/api/council/${encodeURIComponent(S.id)}/close`, 'POST', { final_views: views });
    },
    rest: async function (d) {
      var k = d.k;
      var resting = seat(k).status === 'resting';
      if (!resting && activeAfterRest(k) < 2) { toast(W('council.need_two'), 'warning'); return; }
      await act(`/api/council/${encodeURIComponent(S.id)}/seats/${k}`, 'PATCH', { resting: !resting }, function () {
        if (S.to === k) S.to = 'all';
        toast(W(resting ? 'council.back_note' : 'council.rest_note', { name: seat(k).label }), 'info');
      });
    },
  };
  var ON = {
    find: function (v) { S.find = v; paint(); },
    subject: function (v, e) { S.form.subject = v; if (v.trim()) e.dir = dirOf(v); },
    view: function (v, e) { S.form.view = v; if (v.trim()) e.dir = dirOf(v); },
    draft: function (v, e) { S.draft = v; e.dir = v ? dirOf(v) : (isAr() ? 'rtl' : 'ltr'); },
    pick: function (v, e) {
      var ref = e.dataset.ref;
      var l = S.form.picks.filter(function (r) { return r !== ref; });
      if (e.checked && l.length < 9) l.push(ref);
      S.form.picks = l;
      paint();
      estimateSoon();
    },
    seal: function (v, e) { S.form.seal = e.checked; S.form.sealed = false; paint(e.checked ? '#cn-view' : null); },
    rounds: function (v) { S.form.rounds = Number(v) || 0; },
    cap: chooseCap,
    raise: chooseCap,
    to: function (v) { S.to = v; paint('#cn-to'); },
  };
  var TYPED = ['find', 'subject', 'view', 'draft'];
  async function say() {
    var text = S.draft.trim();
    if (!text || S.busy) { paint('#cn-say'); return; }
    var to = S.to;
    var out = await act(`/api/council/${encodeURIComponent(S.id)}/say`, 'POST', { text: text, to: to });
    if (out && out.message && out.message.waiting) toast(window.tOr('council.direct_waiting.' + out.message.waiting, W('council.direct_waiting.error')), 'info');
    if (out) {
      S.draft = '';
      S.to = 'all';
      if (phoneQ.matches) S.work = null;
      S.tab = 'discussion';
      paint('#cn-say');
      atNow();
    }
  }
  function showPoint() {
    var el = root.querySelector('.prow[aria-expanded="true"]');
    var box = document.getElementById('cn-points');
    if (roomy()) { if (box) box.scrollTop = 0; return; }
    if (el) el.scrollIntoView({ block: 'start' });
  }

  root.addEventListener('click', function (e) {
    /* A link to one council (#id) stays on this page (go). */
    var a = e.target.closest('a[href^="#"]');
    if (a && root.contains(a) && e.button === 0 && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey) {
      e.preventDefault();
      go(a.getAttribute('href').slice(1));
      return;
    }
    var b = e.target.closest('[data-do]');
    if (b && root.contains(b) && !b.disabled && DO[b.dataset.do]) DO[b.dataset.do](b.dataset, b, e);
  });
  root.addEventListener('input', function (e) {
    var f = e.target.dataset && e.target.dataset.on;
    if (TYPED.indexOf(f) >= 0) {
      ON[f](e.target.value, e.target);
      if (f === 'subject' && S.view === 'new') {
        var start = root.querySelectorAll('[data-do="start"]');
        start.forEach(function (btn) { btn.disabled = !(S.form.picks.length >= 2 && S.form.subject.trim() && !S.form.busy); });
      }
    }
  });
  root.addEventListener('change', function (e) {
    var f = e.target.dataset && e.target.dataset.on;
    if (f && TYPED.indexOf(f) < 0 && ON[f]) ON[f](e.target.value, e.target);
  });
  root.addEventListener('submit', function (e) {
    e.preventDefault();
    if (e.target.dataset.form === 'say') say();
  });
  /* Arrow keys: the areas as tabs, the grid cell by cell, both in reading order. */
  root.addEventListener('keydown', function (e) {
    var t = e.target;
    var way = { ArrowRight: isAr() ? -1 : 1, ArrowLeft: isAr() ? 1 : -1 }[e.key];
    if (t.getAttribute && t.getAttribute('role') === 'tab' && way) {
      var all = Array.prototype.slice.call(t.parentNode.children);
      var n = all[(all.indexOf(t) + way + all.length) % all.length];
      e.preventDefault();
      DO.tab(n.dataset);
      return;
    }
    if (t.dataset && t.dataset.grid) {
      var ij = t.dataset.grid.split(',').map(Number);
      var i = ij[0], j = ij[1];
      if (way) j += way; else if (e.key === 'ArrowDown') i++; else if (e.key === 'ArrowUp') i--; else return;
      var nx = root.querySelector('[data-grid="' + i + ',' + j + '"]');
      if (nx) { e.preventDefault(); t.tabIndex = -1; nx.tabIndex = 0; nx.focus(); }
      return;
    }
    if (e.key === 'Escape' && S.work) DO.unwork();
  });

  /* The window's own listeners: one set, taken off when the page is left. */
  function onHash() { route(); }
  function onResize() { if (shape !== shapeNow()) paint(); }
  if (window.__kazmaCouncilOff) window.__kazmaCouncilOff();
  window.addEventListener('hashchange', onHash);
  window.addEventListener('resize', onResize);
  window.__kazmaCouncilOff = function () {
    window.removeEventListener('hashchange', onHash);
    window.removeEventListener('resize', onResize);
    stopListening();
    clearTimeout(estTimer);
    window.__kazmaCouncilOff = null;
  };
  /* The words (KAZMA_I18N, kazmaT), the reader (kazmaGetJson) and the leave
     hook come from scripts placed after this one: on a first load of the page
     start once the document is read; arriving from the sidebar they are there
     already (live 18 Dec: a direct load drew the raw keys and "load failed"). */
  function start() {
    if (typeof window.kazmaAddLeaveHook === 'function') {
      window.kazmaAddLeaveHook(function () { if (window.__kazmaCouncilOff) window.__kazmaCouncilOff(); });
    }
    route();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start, { once: true });
  else start();
})();
