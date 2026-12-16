/* ═══════════════════════════════════════════════════════
   Kazma Dashboard — Real-time monitoring & metrics
   WebSocket-driven with chart visualizations
   ═══════════════════════════════════════════════════════ */

(function() {
  'use strict';
  var KS = window.KazmaStream;
  var ws = null;
  // This run's pollers and its telemetry stream, ended by teardown().
  var _timers = [];
  var _resourceStream = null;
  // The charts' range. They draw the LLM ledger's per-bucket tokens and
  // cost (/api/dashboard/usage); they used to draw the running totals the
  // open page had sampled, kept only in its memory (2026-10-22).
  var chartRange = 'hour';
  var chartBuckets = [];

  function $(id) { return document.getElementById(id); }

  // ── Initialize ────────────────────────────────────────
  function init() {
    ws = KS.ws('/ws/dashboard', {
      onOpen: function() {
        updateConnectionStatus('connected');
        fetchInitialData();
      },
      onMessage: function(data) {
        if (data.type === 'connected') return;
        if (data.type === 'trace') updateFromTrace(data.data, data.metrics);
        if (data.type === 'metrics') updateMetrics(data);
      },
      onClose: function() { updateConnectionStatus('disconnected'); },
      onStatus: function(status) { updateConnectionStatus(status); }
    });

    // Set up auto-refresh fallback (skipped while the tab is hidden —
    // memory_console.js already gates its polls this way). Kept to be
    // cleared on leaving: soft navigation runs this file again on every
    // visit, and each run's pollers kept fetching from every later page
    // (audit 2026-10-26 AUD-030).
    _timers.push(setInterval(function() {
      if (!document.hidden) {
        fetchStatusFallback();
        fetchAnswerQuality();
      }
    }, 10000));
    // The charts' buckets are minutes to hours wide: once a minute is enough.
    _timers.push(setInterval(function() {
      if (!document.hidden) {
        refreshCharts();
        fetchSpendToday();
        fetchSpendByPerson();
      }
    }, 60000));

    // Time range selector (the banner's segmented control)
    var rangeBtns = document.querySelectorAll('#dash-range [data-range]');
    rangeBtns.forEach(function(btn) {
      btn.addEventListener('click', function() {
        rangeBtns.forEach(function(b) {
          b.classList.remove('active');
          b.setAttribute('aria-pressed', 'false');
        });
        btn.classList.add('active');
        btn.setAttribute('aria-pressed', 'true');
        refreshCharts(btn.dataset.range);
      });
    });

    // The charts are drawn from the theme's tokens: draw them again when
    // the theme or the accent changes (removed by teardown()).
    document.addEventListener('kazma:themechange', redrawCharts);

    // Refresh button
    var refreshBtn = $('dash-refresh');
    if (refreshBtn) refreshBtn.addEventListener('click', fetchInitialData);

    // Render feature cards (static — native skills don't change at runtime)
    initFeatureCards();
  }

  // ── Feature Cards ────────────────────────────────────
  function initFeatureCards() {
    var grid = $('feature-cards-grid');
    if (!grid) return;

    var isAr = (document.documentElement.getAttribute('dir') || '') === 'rtl' ||
               (window.KAZMA_LANG === 'ar');

    var svgIcons = {
      doc: '<svg width="20" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>',
      web: '<svg width="20" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>',
      memory: '<svg width="20" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="4" width="16" height="16" rx="2"/><rect x="9" y="9" width="6" height="6"/><line x1="9" y1="1" x2="9" y2="4"/><line x1="15" y1="1" x2="15" y2="4"/><line x1="9" y1="20" x2="9" y2="23"/><line x1="15" y1="20" x2="15" y2="23"/><line x1="20" y1="9" x2="23" y2="9"/><line x1="20" y1="15" x2="23" y2="15"/><line x1="1" y1="9" x2="4" y2="9"/><line x1="1" y1="15" x2="4" y2="15"/></svg>',
      swarm: '<svg width="20" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2L2 7l10 5 10-5-10-5zM2 17l10 5 10-5M2 12l10 5 10-5"/></svg>',
      hitl: '<svg width="20" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>',
      time: '<svg width="20" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 8 14"/></svg>',
      email: '<svg width="20" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 4h16c1.1 0 2 .9 2 2v12c0 1.1-.9 2-2 2H4c-1.1 0-2-.9-2-2V6c0-1.1.9-2 2-2z"/><polyline points="22,6 12,13 2,6"/></svg>',
      x: '<svg width="20" height="22" viewBox="0 0 24 24" fill="currentColor"><path d="M18.244 2H21.5l-7.5 8.57L22.5 22h-6.59l-5.16-6.74L4.8 22H1.5l8.02-9.16L1.5 2h6.75l4.66 6.18L18.244 2zm-1.16 18.06h1.82L7 3.84H5.05l12.03 16.22z"/></svg>',
      culture: '<svg width="20" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 8l6 6M4 14l6-6 2 2M2 5h12M7 2v3M22 22l-5-10-5 10M14 18h6"/></svg>',
      cua: '<svg width="20" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="3" width="20" height="14" rx="2"/><line x1="8" y1="21" x2="16" y2="21"/><line x1="12" y1="17" x2="12" y2="21"/></svg>',
      voice: '<svg width="20" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 1a3 3 0 00-3 3v8a3 3 0 006 0V4a3 3 0 00-3-3z"/><path d="M19 10v2a7 7 0 01-14 0v-2"/><line x1="12" y1="19" x2="12" y2="23"/><line x1="8" y1="23" x2="16" y2="23"/></svg>',
      ide: '<svg width="20" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="16 18 22 12 16 6"/><polyline points="8 6 2 12 8 18"/></svg>',
      mcp: '<svg width="20" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="2" width="20" height="8" rx="2"/><rect x="2" y="14" width="20" height="8" rx="2"/><line x1="6" y1="6" x2="6.01" y2="6"/><line x1="6" y1="18" x2="6.01" y2="18"/></svg>'
    };

    // Each capability is a category of the shared palette (--cat-1..6), or
    // 0 for the neutral tone; the template's list (DASH_CAPS) is the one
    // shown. They were thirteen fixed hex colours, X's near-white on white.
    var fallback = [
      { id: 'doc', name: 'Document Intelligence', desc: 'Intake, OCR, index, redact, generate PDF/DOCX', cat: 1 },
      { id: 'web', name: 'Web research', desc: 'web_search, read_url, crawl + Firecrawl/Jina', cat: 5 },
      { id: 'memory', name: 'Cognitive memory', desc: 'V2 beliefs, episodes, PPR, sqlite-vec / pgvector', cat: 4 },
      { id: 'swarm', name: 'Swarm engine', desc: 'Autoscaler, breakers, optional Temporal', cat: 2 },
      { id: 'hitl', name: 'HITL + commitment', desc: 'Three gates, semantic confirm, MCP sampling HITL', cat: 3 },
      { id: 'time', name: 'Time travel', desc: 'Snapshot replay and fork', cat: 6 },
      { id: 'email', name: 'Email', desc: 'Gmail / Microsoft OAuth + sandbox', cat: 1 },
      { id: 'x', name: 'X publisher', desc: 'Official X API v2; always-on HITL', cat: 0 },
      { id: 'culture', name: 'Arabic & RTL', desc: 'Khaleeji dialect, RTL UI, Majlis, i18n', cat: 3 },
      { id: 'cua', name: 'Computer use', desc: 'Screenshot→action; Anthropic CUA / Gemini when active', cat: 5 },
      { id: 'voice', name: 'Voice duplex', desc: 'LiveKit AEC + barge-in; graph still owns meaning', cat: 4 },
      { id: 'ide', name: 'IDE + code index', desc: 'CodeMirror, apply-patch, codebase_search', cat: 6 },
      { id: 'mcp', name: 'MCP + skills', desc: 'MCP tools/resources; sampling HITL; agentskills.io', cat: 2 },
    ];
    var features = (window.DASH_CAPS && window.DASH_CAPS.length)
      ? window.DASH_CAPS
      : fallback;

    var dirAttr = isAr ? ' dir="rtl"' : '';

    var html = features.map(function(f) {
      var icon = svgIcons[f.id] || svgIcons.doc;
      var cat = Number(f.cat) || 0;
      var tone = cat >= 1 && cat <= 6 ? 'dash-cat-' + cat : 'tone-neutral';
      return '<div' + dirAttr + ' class="feature-cap-card card-nested dash-cap">' +
        '<span class="icon-tile icon-tile-sm ' + tone + '" aria-hidden="true">' + icon + '</span>' +
        '<div class="dash-cap-name">' + escapeHtml(f.name) + '</div>' +
        '<div class="dash-cap-desc">' + escapeHtml(f.desc) + '</div>' +
        '</div>';
    }).join('');
    grid.innerHTML = html;
  }

  function updateConnectionStatus(status) {
    var el = $('connection-status');
    if (!el) return;
    // A badge in the connection's tone (the banner's live pill).
    var tones = {
      'connected': 'badge-success',
      'disconnected': 'badge-danger',
      'connecting': 'badge-warning',
      'reconnecting': 'badge-warning',
    };
    el.textContent = window.tOr('dashboard.live_' + status, '• ' + status);
    el.className = 'badge ' + (tones[status] || 'badge-neutral');
  }

  // ── Data Fetching ─────────────────────────────────────
  function fetchInitialData() {
    fetchAnswerQuality();
    fetchSpendToday();
    fetchSpendByPerson();
    refreshCharts();
    fetch('/api/dashboard/status')
      .then(function(r) { return r.json(); })
      .then(function(data) {
        updateMetrics(data);
        if (data.traces) updateTraceTable(data.traces);
      })
      .catch(function() {});
  }

  // The reading on screen (its JSON), and the reads that failed since. The
  // block was emptied and rebuilt on every 10 s poll, and emptied to one line
  // on any failed read until the next: on the live install it vanished and
  // came back while Kazma was idle (2026-10-22). Now an unchanged reading is
  // not redrawn, and a failed read keeps the last one on screen -- a second
  // failure in a row says so (tests/js/test_dashboard_quality_block.js).
  var _qualityShown = null;
  var _qualityFailures = 0;

  function fetchAnswerQuality() {
    var status = $('answer-quality-status');
    var counts = $('answer-quality-counts');
    var recent = $('answer-quality-recent');
    if (!status || !counts || !recent) return;
    if (typeof kazmaInstallSettings === 'function' && !kazmaInstallSettings()) return;
    fetch('/api/dashboard/answer-quality')
      .then(function(r) { if (!r.ok) throw new Error('unavailable'); return r.json(); })
      .then(function(data) {
        if (!data || !data.available) throw new Error('unavailable');
        var wasStale = _qualityFailures >= 2;
        _qualityFailures = 0;
        var key = JSON.stringify([data.totals, data.recent]);
        if (key === _qualityShown && !wasStale) return;
        _qualityShown = key;
        renderAnswerQuality(data, status, counts, recent);
      })
      .catch(function() {
        _qualityFailures += 1;
        if (_qualityShown === null) {
          status.textContent = window.tOr('dashboard.quality_unavailable', 'Answer-quality monitoring is unavailable or requires administrator access.');
        } else if (_qualityFailures === 2) {
          status.textContent = status.textContent + ' ' + window.tOr('dashboard.quality_stale', 'Could not refresh; showing the last reading.');
        }
      });
  }

  function renderAnswerQuality(data, status, counts, recent) {
    counts.replaceChildren();
    recent.replaceChildren();
    var totals = data.totals || {};
    status.textContent = window.tOr('dashboard.quality_window', 'Retained graph turns: {count} (30 days, at most 10,000 turns).').replace('{count}', String(totals.turns || 0));
    ['empty_draft', 'empty_answer', 'argument_recheck', 'plan_block', 'paragraph_miss', 'paragraph_repaired', 'turn_failed'].forEach(function(signal) {
      var item = document.createElement('span');
      item.textContent = window.tOr('dashboard.quality_' + signal, signal) + ': ' + String(totals[signal] || 0);
      var attention = totals[signal] && ['empty_answer', 'paragraph_miss', 'turn_failed'].indexOf(signal) >= 0;
      item.className = 'badge ' + (attention ? 'badge-warning' : 'badge-neutral');
      counts.appendChild(item);
    });
    (data.recent || []).forEach(function(row) {
      var item = document.createElement('li');
      var labels = (row.signals || []).map(function(s) { return window.tOr('dashboard.quality_' + s, s); }).join(' · ');
      // AUD-120: the date in the page's language (Latin digits in Arabic),
      // through KazmaFormat -- toLocaleString used the browser's locale.
      var when = window.KazmaFormat ? window.KazmaFormat.dateTime(row.ts) : String(row.ts || '');
      item.appendChild(document.createTextNode(when + ' — ' + labels + ' '));
      var identity = document.createElement('bdi');
      identity.textContent = row.turn_id || '';
      item.appendChild(identity);
      item.appendChild(document.createTextNode(' '));
      if (row.session_id) {
        var link = document.createElement('a');
        link.href = '/chat?s=' + encodeURIComponent(row.session_id);
        link.textContent = window.tOr('dashboard.quality_open', 'Open chat');
        item.appendChild(link);
      } else {
        // Every row says where its chat is: a link, or that it was deleted.
        var gone = document.createElement('span');
        gone.className = 'muted';
        gone.textContent = window.tOr('dashboard.quality_chat_deleted', 'Chat deleted');
        item.appendChild(gone);
      }
      recent.appendChild(item);
    });
  }

  // Today's spend against the daily limit (plan E1). A ledger that is off
  // or unreadable says so: an unknown spend is never shown as $0.
  function fetchSpendToday() {
    var value = $('metric-spend-today');
    var sub = $('metric-spend-limit');
    if (!value || !sub) return;
    if (typeof kazmaInstallSettings === 'function' && !kazmaInstallSettings()) return;
    var get = window.kazmaGetJson ? window.kazmaGetJson('/api/dashboard/spend-today')
      : fetch('/api/dashboard/spend-today').then(function(r) { return r.ok ? r.json() : null; });
    Promise.resolve(get).then(function(data) {
      if (!data) return;  // a failed read keeps the last reading on screen
      if (!data.available) {
        value.textContent = '—';
        sub.textContent = window.tOr('dashboard.spend_today_unmeasured', 'Not measured: the per-call ledger is off or unreadable.');
        return;
      }
      var cost = Number(data.cost) || 0;
      // Calls with no known price are not in the cost (kazma_core.model_prices):
      // the spend is then "at least" the priced share, or unknown.
      var unpriced = Number(data.unpriced) || 0;
      value.textContent = unpriced && !cost ? '—'
        : (unpriced ? '≥ ' : '') + '$' + cost.toFixed(cost < 1 ? 4 : 2);
      var limit = Number(data.limit_usd) || 0;
      if (limit > 0) {
        var share = Math.round(cost / limit * 100);
        sub.textContent = window.tOr('dashboard.spend_today_of_limit', '{share}% of the ${limit} daily limit')
          .replace('{share}', fmtNumber(share)).replace('{limit}', fmtNumber(limit));
        value.style.color = share >= 100 ? 'var(--error)' : (share >= 80 ? 'var(--warning)' : '');
      } else {
        sub.textContent = window.tOr('dashboard.spend_today_no_limit', 'No daily limit set');
        value.style.color = '';
      }
      if (unpriced && window.kazmaCount) {
        sub.textContent += ' · ' + window.kazmaCount('dashboard.spend_unpriced', unpriced);
      }
    }).catch(function() { /* keep the last reading */ });
  }

  // What each person's model calls cost today (Spaces S1-22): the admin's,
  // spend and counts only. Shown once two people have spent, or Spaces is
  // enforced; an install with one account sees the page as before.
  function fetchSpendByPerson() {
    var card = $('spend-people-card');
    var body = $('spend-people-rows');
    if (!card || !body) return;
    if (typeof kazmaInstallSettings === 'function' && !kazmaInstallSettings()) return;
    var get = window.kazmaGetJson ? window.kazmaGetJson('/api/dashboard/spend-by-person')
      : fetch('/api/dashboard/spend-by-person').then(function(r) { return r.ok ? r.json() : null; });
    Promise.resolve(get).then(function(data) {
      if (!data || !data.available) return;  // a failed read keeps the last reading
      var people = (data.people || []).filter(function(p) { return !p.kazma; });
      if (people.length < 2 && !data.enforced) { card.hidden = true; return; }
      body.textContent = '';
      (data.people || []).forEach(function(p) {
        var row = document.createElement('tr');
        var who = document.createElement('td');
        if (p.kazma) {
          who.textContent = window.tOr('dashboard.spend_people_kazma', "Kazma's own work");
        } else if (p.owner) {
          who.textContent = window.tOr('dashboard.spend_people_owner', 'The owner');
        } else {
          var name = document.createElement('bdi');
          name.setAttribute('translate', 'no');
          name.textContent = p.name || '';
          who.appendChild(name);
        }
        var cost = document.createElement('td');
        var dollars = Number(p.cost) || 0;
        var unpriced = Number(p.unpriced) || 0;
        cost.textContent = unpriced && !dollars ? '—' : (unpriced ? '≥ ' : '') + '$' + dollars.toFixed(dollars < 1 ? 4 : 2);
        var calls = document.createElement('td');
        calls.textContent = fmtNumber(Number(p.calls) || 0);
        row.appendChild(who);
        row.appendChild(cost);
        row.appendChild(calls);
        body.appendChild(row);
      });
      card.hidden = false;
    }).catch(function() { /* keep the last reading */ });
  }

  function fetchStatusFallback() {
    if (ws && ws.getState() === WebSocket.OPEN) return; // WebSocket active, skip
    fetch('/api/dashboard/status')
      .then(function(r) { return r.json(); })
      .then(function(data) { updateMetrics(data); })
      .catch(function() {});
  }

  // ── Metrics Rendering ─────────────────────────────────
  /** Parse "$1.23" / "1,234" / 1234 into a finite number (legacy-safe). */
  function parseMetricNumber(value) {
    if (value == null || value === '') return 0;
    if (typeof value === 'number' && isFinite(value)) return value;
    var s = String(value).replace(/[$,\s]/g, '').trim();
    var n = Number(s);
    return isFinite(n) ? n : 0;
  }

  function formatUptime(seconds) {
    var secs = Math.max(0, Math.floor(Number(seconds) || 0));
    if (secs < 60) return secs + 's';
    var mins = Math.floor(secs / 60);
    if (mins < 60) return mins + 'm';
    var hours = Math.floor(mins / 60);
    var remM = mins % 60;
    if (hours < 48) return hours + 'h ' + remM + 'm';
    var days = Math.floor(hours / 24);
    return days + 'd ' + (hours % 24) + 'h';
  }

  // The Total cost card's text: "—" when every call's price is unknown,
  // "≥ $x" when some are (dashboard.py _cost_text is the same rule).
  function costText(cost, unpriced) {
    if (unpriced && !cost) return '—';
    return (unpriced ? '≥ ' : '') + '$' + cost.toFixed(4);
  }

  // The line under Total cost: what is left of the budget, or that it is over
  // or halted; '' with no budget to show (dashboard.py _budget_line is the
  // same rule).
  function budgetLine(budget) {
    if (!budget) return '';
    if (budget.is_halted) {
      return window.kazmaT('dashboard.halted_spent', 'Halted — ${amount} spent, user silence exceeded',
        { amount: budget.current.toFixed(4) });
    }
    if (budget.silence_remaining != null) {
      return window.kazmaT('dashboard.over_budget', 'Over budget — {seconds}s until halt',
        { seconds: budget.silence_remaining.toFixed(0) });
    }
    return window.kazmaT('dashboard.headroom_remaining', '${amount} headroom remaining',
      { amount: budget.headroom.toFixed(4) });
  }

  // The budget of the last full read. A live trace brings metrics alone: the
  // headroom then follows the new cost, against the same budget.
  var _budget = null;
  function readBudget(data, totalCost) {
    if (data.cost) {
      var halt = data.circuit_breaker || {};
      _budget = data.cost.max == null ? null : {
        max: parseMetricNumber(data.cost.max),
        spent: parseMetricNumber(data.cost.current),
        is_halted: !!halt.is_halted,
        silence_remaining: halt.silence_remaining == null ? null : parseMetricNumber(halt.silence_remaining),
      };
    }
    if (!_budget) return null;
    var current = Math.max(totalCost, _budget.spent);
    return {
      current: current,
      headroom: Math.max(0, _budget.max - current),
      is_halted: _budget.is_halted,
      silence_remaining: _budget.silence_remaining,
    };
  }

  function updateMetrics(data) {
    var metrics = data.metrics || data;

    var totalCost = parseMetricNumber(metrics.total_cost);
    var totalTokens = parseMetricNumber(metrics.total_tokens);
    var toolCalls = parseMetricNumber(metrics.total_tool_calls);
    var traces = parseMetricNumber(metrics.total_traces);
    var llmCalls = parseMetricNumber(metrics.total_llm_calls);

    // The larger of the trace store's total and what the budget counted, and
    // the headroom from that same number.
    var budget = readBudget(data, totalCost);
    var displayCost = budget ? budget.current : totalCost;

    setMetric('metric-cost', costText(displayCost, parseMetricNumber(metrics.unpriced_llm_calls)));
    var headEl = $('metric-headroom');
    if (headEl) headEl.textContent = budgetLine(budget);
    setMetric('metric-tokens', KS.formatTokens(totalTokens));
    setMetric('metric-tools', String(Math.round(toolCalls)));
    // Sub-lines under tokens / tools cards — preserve SSR labels when possible
    var llmEl = $('metric-llm-calls');
    if (llmEl) llmEl.textContent = dashCount('llmCalls', Math.round(llmCalls), '{n} LLM calls');
    var tracesEl = $('metric-traces');
    if (tracesEl) tracesEl.textContent = dashCount('traces', Math.round(traces), '{n} traces');

    if (metrics.uptime) {
      setMetric('metric-uptime', metrics.uptime);
    } else if (metrics.uptime_seconds != null) {
      setMetric('metric-uptime', formatUptime(metrics.uptime_seconds));
    }

    // Cost circuit breaker (budget halt) — not swarm worker breakers
    if (data.circuit_breaker) {
      var cb = data.circuit_breaker;
      var breakerEl = $('metric-breaker');
      if (cb.is_halted) {
        if (breakerEl) { breakerEl.textContent = dashT('breakerHalted', 'HALTED'); breakerEl.style.color = 'var(--danger)'; }
        setTileTone('breaker-tile', 'tone-danger');
      } else if (budget && budget.headroom <= 0) {
        if (breakerEl) { breakerEl.textContent = dashT('breakerWarning', 'WARNING'); breakerEl.style.color = 'var(--warning)'; }
        setTileTone('breaker-tile', 'tone-warning');
      } else {
        if (breakerEl) { breakerEl.textContent = dashT('breakerOk', 'OK'); breakerEl.style.color = 'var(--success)'; }
        setTileTone('breaker-tile', 'tone-success');
      }
    }

    // Active model chip (registry SoT)
    if (data.active_model != null || data.active_provider != null) {
      setMetric('metric-active-model', data.active_model || '—');
      var provEl = $('metric-active-provider');
      if (provEl) provEl.textContent = data.active_provider || 'provider';
    }

    var costEl = $('metric-cost');
    if (costEl) {
      if (budget && budget.headroom < 0.01) costEl.style.color = 'var(--danger)';
      else if (budget && budget.headroom < 0.10) costEl.style.color = 'var(--warning)';
      else costEl.style.color = '';  // the tile's own tone
    }

  }

  function updateFromTrace(trace, metrics) {
    if (metrics) updateMetrics({ metrics: metrics });
    if (trace) prependTrace(trace);
  }

  function setMetric(id, value) {
    var el = document.getElementById(id);
    if (el) el.textContent = value;
  }

  // A stat tile's tone (.tone-*), kept in step with the reading it shows.
  function setTileTone(id, tone) {
    var tile = document.getElementById(id);
    if (!tile) return;
    tile.className = String(tile.className || '').replace(/\btone-[a-z]+\b/g, '').trim() + ' ' + tone;
  }

  // ── Trace Table ───────────────────────────────────────
  function updateTraceTable(traces) {
    if (!traces || !traces.length) return;
    var tbody = $('traces-tbody');
    if (!tbody) return;
    tbody.innerHTML = '';
    traces.forEach(function(trace) {
      prependTraceRow(tbody, trace);
    });
  }

  function prependTrace(trace) {
    var tbody = $('traces-tbody');
    if (!tbody) return;
    prependTraceRow(tbody, trace);
    // Trim to 50 rows
    while (tbody.children.length > 50) {
      tbody.removeChild(tbody.lastChild);
    }
  }

  function prependTraceRow(tbody, trace) {
    var tr = document.createElement('tr');
    tr.className = 'trace-row';

    // A status is a status badge, the server's map (dashboard.py
    // _get_trace_data): an error used to be the sky-blue "premium" badge.
    var badgeClass = 'badge-neutral';
    if (trace.status === 'success') badgeClass = 'badge-success';
    else if (trace.status === 'error') badgeClass = 'badge-danger';
    else if (trace.status === 'warning') badgeClass = 'badge-warning';

    tr.innerHTML =
      '<td class="dash-mono dash-muted" style="white-space:nowrap;">' +
        escapeHtml(trace.time || trace.timestamp || '') + '</td>' +
      '<td><span class="badge badge-neutral">' +
        traceWord('dashboard.trace_type_', trace.trace_type) + '</span></td>' +
      '<td translate="no" class="dash-label-cell">' +
        escapeHtml(trace.label || '') + '</td>' +
      '<td><span class="badge ' + badgeClass + '">' +
        traceWord('dashboard.trace_status_', trace.status) + '</span></td>' +
      '<td class="dash-num dash-mono">' +
        escapeHtml(String(trace.duration_ms || '')) + 'ms</td>' +
      '<td class="dash-num dash-mono">' +
        escapeHtml(String(trace.tokens || '0')) + '</td>' +
      '<td class="dash-num dash-mono dash-muted">' +
        escapeHtml(String(trace.cost || '$0.00')) + '</td>';

    tr.style.animation = 'fadeIn 0.3s ease';
    tbody.insertBefore(tr, tbody.firstChild);
  }

  // ── Charts ────────────────────────────────────────────
  function refreshCharts(range) {
    if (range) chartRange = range;
    var asked = chartRange;
    if (typeof kazmaInstallSettings === 'function' && !kazmaInstallSettings()) return;
    fetch('/api/dashboard/usage?range=' + encodeURIComponent(asked))
      .then(function(r) { if (!r.ok) throw new Error('unavailable'); return r.json(); })
      .then(function(data) {
        if (asked !== chartRange) return;  // another range was chosen meanwhile
        if (!data || !data.available) throw new Error('unavailable');
        chartBuckets = Array.isArray(data.buckets) ? data.buckets : [];
        chartUnpriced = Number(data.totals && data.totals.unpriced) || 0;
        redrawCharts();
      })
      .catch(function() { /* keep the bars on screen; the next refresh tries again */ });
  }

  // Calls in the charts' range with no known price (the cost line leaves them out).
  var chartUnpriced = 0;

  function chartSeries(field) {
    return chartBuckets.map(function(b) { return { t: b.start * 1000, v: Number(b[field]) || 0 }; });
  }

  // The charts' colours are the theme's tokens, read at every draw. A
  // canvas cannot resolve var() or color-mix(), so each token is painted on
  // a 1x1 probe and read back as its channels (memory_console.js does the
  // same for the graph). They were fixed blues and greens, with a white
  // grid that vanished on the light theme and an accent they never followed.
  var _probe = null;
  function tokenRgb(name) {
    try {
      var v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
      if (!v) return null;
      if (!_probe) {
        var cv = document.createElement('canvas');
        cv.width = cv.height = 1;
        _probe = cv.getContext('2d', { willReadFrequently: true });
      }
      _probe.clearRect(0, 0, 1, 1);
      _probe.fillStyle = v;
      _probe.fillRect(0, 0, 1, 1);
      var d = _probe.getImageData(0, 0, 1, 1).data;
      return d[3] ? [d[0], d[1], d[2]] : null;
    } catch (e) { return null; }
  }
  function toHex(rgb) {
    return '#' + rgb.map(function(c) { return ('0' + Math.round(c).toString(16)).slice(-2); }).join('');
  }
  // *a* over *b*: share 1 is all *a*, 0 all *b*.
  function mixRgb(a, b, share) {
    return [0, 1, 2].map(function(i) { return a[i] * share + b[i] * (1 - share); });
  }
  function chartColors() {
    var wall = tokenRgb('--surface-card') || tokenRgb('--surface-wall');
    var accent = tokenRgb('--accent');
    var success = tokenRgb('--success');
    var hairline = tokenRgb('--card-hairline');
    var muted = tokenRgb('--text-muted');
    if (!wall || !accent || !success || !hairline || !muted) return null;
    return {
      barTop: toHex(mixRgb(accent, wall, 0.85)),
      barBottom: toHex(mixRgb(accent, wall, 0.18)),
      barCap: toHex(accent),
      grid: toHex(hairline),
      line: toHex(success),
      label: toHex(muted),
    };
  }

  function redrawCharts() {
    drawTokenChart();
    drawCostChart();
  }

  function drawTokenChart() {
    var canvas = $('token-chart');
    if (!canvas) return;
    var ctx = canvas.getContext('2d');
    var data = chartSeries('tokens');

    // Clear and redraw simple bar chart
    var w = canvas.width, h = canvas.height;
    ctx.clearRect(0, 0, w, h);
    if (!data.length) return;
    var colors = chartColors();
    if (!colors) return;

    var max = Math.max.apply(null, data.map(function(d) { return d.v; })) || 1;
    var barW = Math.max(2, (w - 20) / data.length - 2);

    // Grid lines
    ctx.strokeStyle = colors.grid;
    for (var i = 0; i < 4; i++) {
      var y = (h - 20) * (1 - i / 3);
      ctx.beginPath();
      ctx.moveTo(10, y + 5);
      ctx.lineTo(w - 10, y + 5);
      ctx.stroke();
    }

    // Bars
    data.forEach(function(d, i) {
      var barH = ((h - 20) * d.v / max);
      var x = 12 + i * (barW + 2);
      var y = h - 15 - barH;

      var gradient = ctx.createLinearGradient(x, y, x, h - 15);
      gradient.addColorStop(0, colors.barTop);
      gradient.addColorStop(1, colors.barBottom);
      ctx.fillStyle = gradient;
      ctx.fillRect(x, y, barW, barH);

      // Rounded top
      ctx.fillStyle = colors.barCap;
      ctx.fillRect(x, y, barW, 2);
    });

    ctx.fillStyle = colors.label;
    ctx.font = '10px "IBM Plex Sans", sans-serif';
    drawChartLabel(ctx, canvas, window.kazmaCount('dashboard.chart_tokens_max', max,
      { n: KS.formatTokens(max) }), 12);
  }

  // A chart's label, in the page's language, at the page's start corner.
  // The canvas itself runs left to right (kazma.css), so an Arabic label is
  // drawn right to left from the right edge. It was English in every
  // language, drawn from the left (2026-10-02).
  function drawChartLabel(ctx, canvas, text, inset) {
    var rtl = document.documentElement.getAttribute('dir') === 'rtl';
    ctx.direction = rtl ? 'rtl' : 'ltr';
    ctx.textAlign = 'start';
    ctx.fillText(text, rtl ? canvas.width - inset : inset, 12);
  }

  function drawCostChart() {
    var canvas = $('cost-chart');
    if (!canvas) return;
    var ctx = canvas.getContext('2d');
    var data = chartSeries('cost');

    var w = canvas.width, h = canvas.height;
    ctx.clearRect(0, 0, w, h);
    if (!data.length) return;
    var colors = chartColors();
    if (!colors) return;

    var max = Math.max.apply(null, data.map(function(d) { return d.v; })) || 0.0001;
    var stepX = (w - 30) / Math.max(1, data.length - 1);

    // Grid
    ctx.strokeStyle = colors.grid;
    ctx.lineWidth = 1;
    for (var i = 0; i < 4; i++) {
      var y = (h - 20) * (1 - i / 3);
      ctx.beginPath();
      ctx.moveTo(15, y + 5);
      ctx.lineTo(w - 15, y + 5);
      ctx.stroke();
    }

    // Line
    ctx.beginPath();
    ctx.strokeStyle = colors.line;
    ctx.lineWidth = 1.5;
    data.forEach(function(d, i) {
      var x = 18 + i * stepX;
      var y = 5 + (h - 20) * (1 - d.v / max);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();

    // Dots
    data.forEach(function(d, i) {
      var x = 18 + i * stepX;
      var y = 5 + (h - 20) * (1 - d.v / max);
      ctx.fillStyle = colors.line;
      ctx.beginPath();
      ctx.arc(x, y, 2, 0, Math.PI * 2);
      ctx.fill();
    });

    ctx.fillStyle = colors.label;
    ctx.font = '10px "IBM Plex Sans", sans-serif';
    // Calls with no known price are not in the line: the label says how many.
    var costLabel = window.kazmaT('dashboard.chart_cost_max', '{n} max', { n: '$' + max.toFixed(4) });
    if (chartUnpriced && window.kazmaCount) {
      costLabel += ' · ' + window.kazmaCount('dashboard.spend_unpriced', chartUnpriced);
    }
    drawChartLabel(ctx, canvas, costLabel, 18);
  }

  // ── System Resources (via Telemetry SSE) ──────────────
  /*
   * One reading of /api/telemetry/stream, as kazma_core.telemetry's
   * TelemetrySnapshot.to_dict() sends it: cpu (percent), ram_used_gb,
   * ram_total_gb. The page read cpu_percent / memory_mb, which the stream
   * never sent, so CPU and RAM showed "–" from 2026-06-26 to 2026-11-05.
   * A reading without a number, or with an error, leaves them at "–".
   */
  function _formatShare(percent) {
    var f = window.KazmaFormat;
    var share = Math.min(100, Math.max(0, percent)) / 100;
    return f ? f.number(share, { style: 'percent', maximumFractionDigits: 1 }) : percent.toFixed(1) + '%';
  }

  function _formatGb(gb) {
    var f = window.KazmaFormat;
    return f ? f.number(gb, { style: 'unit', unit: 'gigabyte', maximumFractionDigits: 1 }) : gb.toFixed(1) + ' GB';
  }

  function _showResources(data) {
    // A reading the server could not take (no psutil) carries zeros and an
    // error: "0%" would be a reading of an idle machine.
    if (data && data.error) data = null;
    var cpu =data && typeof data.cpu === 'number' ? data.cpu : null;
    var used = data && typeof data.ram_used_gb === 'number' ? data.ram_used_gb : null;
    var total = data && typeof data.ram_total_gb === 'number' ? data.ram_total_gb : null;
    var cpuBar = $('cpu-bar');
    var memBar = $('mem-bar');
    if (cpu === null) {
      setMetric('res-cpu', '–');
      if (cpuBar) cpuBar.style.width = '0%';
    } else {
      setMetric('res-cpu', _formatShare(cpu));
      if (cpuBar) cpuBar.style.width = Math.min(100, Math.max(0, cpu)) + '%';
    }
    if (used === null || !total) {
      setMetric('res-memory', '–');
      if (memBar) memBar.style.width = '0%';
    } else {
      var percent = (used / total) * 100;
      setMetric('res-memory', _formatGb(used) + ' / ' + _formatGb(total) + ' (' + _formatShare(percent) + ')');
      if (memBar) memBar.style.width = Math.min(100, Math.max(0, percent)) + '%';
    }
  }

  function startResourceMonitor() {
    var eventSource = new EventSource('/api/telemetry/stream');
    window.__kazmaEventSources = window.__kazmaEventSources || [];
    window.__kazmaEventSources.push(eventSource);
    // Closed by teardown(), the page's one leave hook (it used to overwrite
    // window.kazmaOnSoftNavLeave, and with it hitl_approval.js's).
    _resourceStream = eventSource;
    eventSource.onmessage = function(event) {
      var data = null;
      try { data = JSON.parse(event.data); } catch (e) { data = null; }
      _showResources(data);
    };
    eventSource.onerror = function() {
      // No reading now: say so, and keep the section. The browser
      // reconnects a dropped stream itself, but a response that is not the
      // stream (a proxy's 502 while Kazma restarts) closes it for good: it
      // used to hide the whole section until a reload.
      _showResources(null);
      if (eventSource.readyState !== 2 || _resourceStream !== eventSource) return;
      _resourceStream = null;
      _timers.push(setTimeout(function () {
        if (_resourceStream === null) startResourceMonitor();
      }, 15000));
    };
  }

  // ── Utils ─────────────────────────────────────────────
  function escapeHtml(str) {
    if (!str) return '';
    var map = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' };
    return String(str).replace(/[&<>"]/g, function(c) { return map[c]; });
  }

  // ── Session Management + Memory board (moved out of inline HTML so
  // soft-nav / re-entry always re-bind. Soft-nav to /dashboard is now a
  // hard reload, but keep this in the bundle for F5 and future soft-nav.)
  var SESSION_PREVIEW = 5;
  var DASH_I18N = window.__DASH_I18N || {};
  function dashT(key, fallback, n) {
    var text = DASH_I18N[key] || fallback;
    return n === undefined ? text : text.replace('{n}', n);
  }
  // A count with its noun, in the page's language: the catalog's plural
  // forms (plural_forms in the template), chosen with t_plural's rule.
  // "{n} sessions" in one form read "1 sessions" and "5 جلسة" (2026-10-02).
  function dashCount(key, n, fallback) {
    var forms = DASH_I18N[key];
    if (forms && typeof forms === 'object' && window.KazmaFormat) return window.KazmaFormat.count(forms, n, fallback);
    return String(fallback).replace('{n}', n);
  }
  // Labels shared with the mobile cards (dash_lists.js loads first).
  var LISTS = window.KazmaDashLists || {};
  function label(key, fallback, vars) {
    if (LISTS.tr) return LISTS.tr(key, fallback, vars);
    var text = fallback;
    for (var k in (vars || {})) text = text.split('{' + k + '}').join(String(vars[k]));
    return text;
  }
  function traceWord(prefix, value) {
    if (LISTS.traceWord) return LISTS.traceWord(prefix, value);
    return '<bdi translate="no">' + escapeHtml(String(value || '')) + '</bdi>';
  }
  function platformLabel(p) {
    return LISTS.platformLabel ? LISTS.platformLabel(p) : String(p || '');
  }
  var FMT = window.KazmaFormat;
  function fmtNumber(n) { return FMT ? FMT.number(n) : String(n); }
  function fmtRelative(v) { return FMT ? FMT.relative(v) : (v || ''); }
  function fmtDateTime(v) { return FMT ? FMT.dateTime(v) : (v || ''); }
  var _sessionsExpanded = false;
  var _sessionsCache = [];

  function initSessionManagement() {
    var loadingEl = $('sessions-loading');
    var emptyEl = $('sessions-empty');
    var tableEl = $('sessions-table');
    var tbody = $('sessions-tbody');
    var cardsEl = $('sessions-cards');
    var clearBtn = $('clear-all-btn');
    var expandWrap = $('sessions-expand-wrap');
    var expandBtn = $('sessions-expand-btn');
    var summaryEl = $('sessions-summary');
    if (!loadingEl && !tableEl) return; // not on dashboard page

    function renderSessionRows() {
      if (!tbody) return;
      tbody.innerHTML = '';
      if (cardsEl) cardsEl.innerHTML = '';
      var list = _sessionsCache || [];
      var showAll = _sessionsExpanded || list.length <= SESSION_PREVIEW;
      var visible = showAll ? list : list.slice(0, SESSION_PREVIEW);
      var lists = window.KazmaDashLists;
      visible.forEach(function(s) {
        var tr = document.createElement('tr');
        function makeTd(inner, style) {
          var td = document.createElement('td');
          td.style.cssText = style;
          td.textContent = inner;
          return td;
        }
        // The chat: its title (the user's own words, not translated) linking
        // to it, the thread id under it. A thread no chat owns says so.
        var chatTd = document.createElement('td');
        chatTd.style.cssText = 'max-width:320px;';
        var titleEl = document.createElement(s.session_id ? 'a' : 'span');
        // chat.js opens a chat by ?s= (audit 2026-10-26 AUD-031: ?session= opened the last chat).
        if (s.session_id) titleEl.href = '/chat?s=' + encodeURIComponent(s.session_id);
        titleEl.textContent = s.title || label('dashboard.no_chat', 'No chat');
        if (s.title) titleEl.setAttribute('translate', 'no');
        titleEl.style.cssText = 'display:block;font-weight:500;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;' +
          (s.title ? '' : 'color:var(--text-muted);font-style:italic;');
        chatTd.appendChild(titleEl);
        var tidEl = document.createElement('code');
        tidEl.textContent = s.thread_id || '';
        tidEl.title = s.thread_id || '';
        tidEl.setAttribute('translate', 'no');
        tidEl.style.cssText = 'display:block;font-size:0.7rem;color:var(--text-muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;';
        chatTd.appendChild(tidEl);
        tr.appendChild(chatTd);
        var platTd = document.createElement('td');
        var badge = document.createElement('span');
        badge.className = 'badge badge-neutral';
        badge.textContent = platformLabel(s.platform);
        platTd.appendChild(badge);
        if (s.archived) {
          var arch = document.createElement('span');
          arch.className = 'badge badge-neutral';
          arch.style.cssText = 'margin-inline-start:4px;';
          arch.textContent = label('dashboard.chat_archived', 'Archived');
          platTd.appendChild(arch);
        }
        tr.appendChild(platTd);
        var numStyle = 'text-align:end;font-family:var(--font-mono);font-size:13px;';
        tr.appendChild(makeTd(s.message_count == null ? '—' : fmtNumber(s.message_count), numStyle));
        tr.appendChild(makeTd(fmtNumber(s.steps || 0), numStyle));
        var whenTd = makeTd(fmtRelative(s.last_activity) || '—', 'font-size:13px;color:var(--text-muted);');
        whenTd.title = fmtDateTime(s.last_activity);
        tr.appendChild(whenTd);
        var delTd = document.createElement('td');
        delTd.style.cssText = 'text-align:center;';
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'btn btn-sm btn-danger';
        btn.textContent = label('dashboard.delete', 'Delete');
        btn.onclick = function() { window._deleteSession && window._deleteSession(s.thread_id); };
        delTd.appendChild(btn);
        tr.appendChild(delTd);
        tbody.appendChild(tr);
        if (cardsEl && lists && lists.buildSessionCard) {
          cardsEl.insertAdjacentHTML('beforeend', lists.buildSessionCard(s));
        }
      });
      if (cardsEl) {
        cardsEl.querySelectorAll('.dash-session-delete').forEach(function(delBtn) {
          delBtn.addEventListener('click', function() {
            window._deleteSession && window._deleteSession(delBtn.getAttribute('data-thread-id'));
          });
        });
      }
      if (expandWrap) {
        if (list.length > SESSION_PREVIEW) {
          expandWrap.style.display = 'block';
          if (expandBtn) {
            var hidden = list.length - SESSION_PREVIEW;
            expandBtn.textContent = _sessionsExpanded
              ? dashT('showLess', 'Show less')
              : dashCount('moreSessions', hidden, 'Show {n} more sessions');
          }
        } else {
          expandWrap.style.display = 'none';
        }
      }
      if (summaryEl) {
        summaryEl.textContent = list.length
          ? (dashCount('sessions', list.length, '{n} sessions')
            + (list.length > SESSION_PREVIEW && !_sessionsExpanded
              ? ' · ' + dashT('showingFirst', 'showing first {n}', SESSION_PREVIEW)
              : ''))
          : dashT('noSessions', 'No sessions');
      }
    }

    async function loadSessions() {
      try {
        if (typeof kazmaInstallSettings === 'function' && !kazmaInstallSettings()) return;
        var resp = await fetch('/api/sessions', { credentials: 'same-origin' });
        var data = {};
        try { data = await resp.json(); } catch (e) { data = {}; }
        if (loadingEl) loadingEl.style.display = 'none';
        // A refused read is not "no sessions": say it failed, and leave the
        // empty state to an answer (tests/test_empty_states_after_load.py).
        if (!resp.ok || data.error || !Array.isArray(data.sessions)) {
          showSessionsFailed();
          return;
        }
        if (data.sessions.length === 0) {
          _sessionsCache = [];
          if (emptyEl) emptyEl.style.display = 'block';
          if (tableEl) tableEl.style.display = 'none';
          if (cardsEl) cardsEl.innerHTML = '';
          if (expandWrap) expandWrap.style.display = 'none';
          if (summaryEl) summaryEl.textContent = dashT('noSessions', 'No sessions');
          return;
        }
        if (emptyEl) emptyEl.style.display = 'none';
        if (tableEl) tableEl.style.display = 'table';
        _sessionsCache = data.sessions.slice();
        renderSessionRows();
      } catch (e) {
        showSessionsFailed();
      }
    }

    function showSessionsFailed() {
      if (loadingEl) loadingEl.style.display = 'none';
      if (emptyEl) emptyEl.style.display = 'none';
      if (tableEl) tableEl.style.display = 'none';
      if (cardsEl) cardsEl.innerHTML = '';
      if (expandWrap) expandWrap.style.display = 'none';
      if (summaryEl) summaryEl.textContent = label('common.request_failed', 'Request failed');
    }

    if (expandBtn && !expandBtn._bound) {
      expandBtn._bound = true;
      expandBtn.addEventListener('click', function() {
        _sessionsExpanded = !_sessionsExpanded;
        renderSessionRows();
      });
    }

    // Delete removes the chat the thread belongs to (and its saved steps);
    // Clear removes every chat's saved steps and leaves the chats. Each
    // dialog says which (they both used to say "session").
    window._deleteSession = async function(threadId) {
      var row = (_sessionsCache || []).filter(function(s) { return s.thread_id === threadId; })[0] || {};
      var message = row.session_id
        ? label('dashboard.confirm_delete_session', 'Delete the chat “{title}”? Its messages and saved steps are deleted. What Kazma remembered from it stays in memory.', { title: row.title || threadId })
        : label('dashboard.confirm_delete_thread', 'Delete the saved steps of thread {thread_id}? No chat belongs to it.', { thread_id: threadId });
      if (!(await window.kazmaConfirm({
        title: label('dashboard.delete_chat_title', 'Delete chat'),
        message: message,
        confirmText: label('dashboard.delete', 'Delete'),
        danger: true,
      }))) return;
      try {
        if (typeof kazmaInstallSettings === 'function' && !kazmaInstallSettings()) return;
        await window.kazmaSave('/api/sessions/' + encodeURIComponent(threadId), { method: 'DELETE', credentials: 'same-origin' });
        loadSessions();
      } catch (e) {
        // The server's own words when it refused (another member's chat).
        var why = (e && e.body && e.body.message) || label('dashboard.error_deleting', 'Error deleting session');
        window.kazmaAlert && window.kazmaAlert({ title: label('common.error', 'Error'), message: why, variant: 'btn-danger' });
      }
    };

    window._clearAllSessions = async function() {
      if (!(await window.kazmaConfirm({
        title: label('dashboard.clear_all_title', 'Clear saved steps'),
        message: label('dashboard.confirm_clear_all', 'Clear the saved steps of every chat? The chats and their messages stay, and each continues from its messages. Approvals waiting in any chat are cancelled. This cannot be undone.'),
        confirmText: label('dashboard.clear_all', 'Clear saved steps'),
        danger: true,
      }))) return;
      try {
        if (typeof kazmaInstallSettings === 'function' && !kazmaInstallSettings()) return;
        await window.kazmaSave('/api/sessions/clear-all', { method: 'POST', credentials: 'same-origin' });
        loadSessions();
      } catch (e) {
        window.kazmaAlert && window.kazmaAlert({ title: label('common.error', 'Error'), message: label('dashboard.error_clearing', 'Error clearing sessions'), variant: 'btn-danger' });
      }
    };

    if (clearBtn) {
      // Avoid double-binding on re-init
      clearBtn.onclick = function() { window._clearAllSessions(); };
    }
    loadSessions();
  }

  // ── Boot ──────────────────────────────────────────────
  /**
   * Leaving the page ends what this run started: the /ws/dashboard socket
   * (each earlier run's socket prepended every trace row once more), the
   * pollers and the telemetry stream (audit 2026-10-26 AUD-030).
   */
  function teardown() {
    document.removeEventListener('kazma:themechange', redrawCharts);
    _timers.forEach(function (id) { clearInterval(id); });
    _timers = [];
    try { if (ws && ws.close) ws.close(); } catch (e) {}
    ws = null;
    try { if (_resourceStream) _resourceStream.close(); } catch (e) {}
    _resourceStream = null;
  }

  function boot() {
    window.kazmaAddLeaveHook(teardown);
    // icons.js fills [data-icon] once, at the first page load: a Dashboard
    // opened from the sidebar showed its stat tiles' and empty states' icon
    // wells empty. Filled nodes are skipped (data-ki-done).
    if (window.KazmaIcons && typeof window.KazmaIcons.hydrate === 'function') {
      try { window.KazmaIcons.hydrate(document.querySelector('.dashboard-container') || document); } catch (e) { /* icons are decoration */ }
    }
    init();
    startResourceMonitor();
    // The session list ends its own skeleton: with the rows, with "no
    // sessions" when the server said so, or with a failure. A timer here
    // used to declare it empty after 2.5 s whatever the server was still
    // doing (tests/test_empty_states_after_load.py).
    initSessionManagement();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
  // window.KazmaDashboard (refresh, getWS, loadSessions) had no reader
  // anywhere and kept this run's socket reachable after leaving; removed
  // (audit 2026-10-26 AUD-081).
})();
