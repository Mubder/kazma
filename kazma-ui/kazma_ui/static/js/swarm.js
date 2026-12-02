/* ═══════════════════════════════════════════════════════
   Kazma Swarm — Full Orchestration UI
   Task Builder, Active Tasks (SSE), Results Dashboard,
   Worker Registry, Task History
   ═══════════════════════════════════════════════════════ */

(function() {
  'use strict';
  var KS = window.KazmaStream || {};
  var pollInterval = null;
  // This file runs again on every visit (modules/nav.js), in a new closure:
  // its document listeners are bound to this controller and removed on
  // leaving. Bound bare, they stacked, and a Retry after one round trip
  // through another page dispatched two tasks (audit 2026-10-26 AUD-012).
  var _docListeners = null;
  var workers = [];
  var activeTasks = {};        // task_id -> {sse, events, data}
  var currentPlaygroundTaskId = null;
  var playgroundSSE = null;
  var playgroundTimer = null;
  var playgroundTotalTokens = 0;
  var completedResults = [];   // array of task result objects
  var historyPage = 1;
  var historyPageSize = 20;
  var historyTotal = 0;
  var historyData = [];
  var modelOptions = {
    models: [],
    providers: [],
    providerEntries: [],
    profiles: [],
    defaults: {}
  };

  function $(id) { return document.getElementById(id); }
  function esc(str) {
    if (!str) return '';
    return String(str).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function escapeMermaidLabel(str) {
    if (!str) return '';
    return String(str).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;').replace(/\]/g, '&#93;').replace(/\|/g, '&#124;');
  }
  function parseSseData(e) {
    try { return JSON.parse(e.data); } catch(err) { console.error('SSE parse failed', err); return null; }
  }
  function setText(id, text) { var el = $(id); if (el) el.textContent = text; }
  function showToast(msg, ok) { if (KS && KS.toast) KS.toast(msg, ok ? 'success' : 'error', 4000); }
  function showError(msg) { if (KS && KS.toast) KS.toast(msg, 'error', 5000); }
  function icon(name) { return window.KazmaIcons ? KazmaIcons.span(name) : ''; }

  // A task's or a worker's state in the reader's language; one the catalog
  // does not know is shown as it is. The history table, the results board
  // and the live event lines all read raw "completed" / "success" until
  // 2026-09-28.
  var _STATES = { pending: 1, running: 1, paused: 1, completed: 1, failed: 1, timeout: 1,
    cancelled: 1, success: 1, error: 1, partial: 1, skipped: 1 };
  function stateLabel(s) {
    var v = String(s == null ? '' : s);
    if (!v) return '?';
    var k = v.toLowerCase();
    if (!_STATES[k] || typeof window.tOr !== 'function') return v;
    return window.tOr('swarm.st_' + k, v);
  }
  var _PATTERN_SHORT = { dispatch: 'swarm.pattern.dispatch_short', broadcast: 'swarm.pattern.broadcast_short',
    pipeline: 'swarm.pattern.pipeline_short', fan_out: 'swarm.pattern.fan_out_short',
    consult: 'swarm.pattern.consult_short', conditional: 'swarm.pattern.conditional_short' };
  function patternLabel(p) {
    var v = String(p == null ? '' : p);
    var key = _PATTERN_SHORT[v.toLowerCase()];
    return key ? t(key) : (v || '?');
  }
  // "auto" is the on-demand worker (swarm.auto_worker); a named worker is a name.
  function workerLabel(name) {
    var v = String(name == null ? '' : name);
    return v.toLowerCase() === 'auto' ? t('swarm.auto_worker') : v;
  }
  function workerLabels(names) {
    return (names || []).map(workerLabel).join(', ');
  }

  // i18n helper: looks up window.t (injected by base.html) with safe fallback.
  function t(key, vars) {
    if (typeof window.t === 'function') return window.t(key, vars || {});
    // Fallback: return the key if the global translator is unavailable.
    if (vars) {
      var out = key;
      Object.keys(vars).forEach(function(k) {
        out = out.split('{' + k + '}').join(String(vars[k]));
      });
      return out;
    }
    return key;
  }

  // ── Pattern hints for worker selection ─────────────────
  var patternHints = {
    dispatch: t('swarm.hint_dispatch'),
    broadcast: t('swarm.hint_broadcast'),
    pipeline: t('swarm.hint_pipeline'),
    fan_out: t('swarm.hint_fan_out'),
    consult: t('swarm.hint_consult'),
    conditional: t('swarm.hint_conditional')
  };

  // ══════════════════════════════════════════════════════
  // INITIALIZATION
  // ══════════════════════════════════════════════════════

  function init() {
    if (_docListeners) { try { _docListeners.abort(); } catch (e) {} }
    _docListeners = new AbortController();
    var once = { signal: _docListeners.signal };
    // icons.js fills [data-icon] once, at the first page load: a Swarm page
    // opened from the sidebar showed its stat tiles' icon wells empty.
    // Filled nodes are skipped (data-ki-done).
    if (window.KazmaIcons && typeof window.KazmaIcons.hydrate === 'function') {
      try { window.KazmaIcons.hydrate(document.querySelector('.page-body') || document); } catch (e) { /* icons are decoration */ }
    }
    fetchModels();
    refreshStatus();
    pollInterval = setInterval(refreshStatus, 5000);
    loadOutputTarget();
    loadActiveTasks();
    loadApproval();
    loadRecentResults();

    bindAutoExclusive('worker-checkboxes', 'selected_workers');
    bindAutoExclusive('play-worker-checkboxes', 'play_selected_workers');

    // Form submissions
    var dispatchForm = $('dispatch-form');
    if (dispatchForm) dispatchForm.addEventListener('submit', function(e) { e.preventDefault(); dispatchTask(); });
    var addForm = $('add-worker-form');
    if (addForm) addForm.addEventListener('submit', function(e) { e.preventDefault(); addWorker(); });
    var addProfile = $('add-profile');
    if (addProfile) {
      addProfile.addEventListener('change', function(e) { applySavedProfile('add', e.target.value); });
    }

    // Start/Stop All are wired in the template (onclick="KazmaSwarm.start()");
    // a second listener here sent every click twice (2026-09-28).

    document.addEventListener('kazma:themechange', onThemeChange, once);

    // Event delegation for worker actions (cards and tables)
    document.addEventListener('click', function(e) {
      var btn = e.target.closest('button[data-action]');
      if (!btn) return;
      var workerName = btn.dataset.worker;
      if (btn.dataset.action === 'remove') removeWorker(workerName);
      else if (btn.dataset.action === 'edit') editWorker(workerName);
      else if (btn.dataset.action === 'logs') viewLogs(workerName);
      else if (btn.dataset.action === 'start') startWorker(workerName);
      else if (btn.dataset.action === 'stop') stopWorker(workerName);
      else if (btn.dataset.action === 'reset-breaker') resetBreaker(workerName);
      else if (btn.dataset.action === 'approve') approveCheckpoint(btn.dataset.taskId);
      else if (btn.dataset.action === 'reject') rejectCheckpoint(btn.dataset.taskId);
      else if (btn.dataset.action === 'cancel') cancelTask(btn.dataset.taskId);
      else if (btn.dataset.action === 'retry') retryTask(btn.dataset.taskId);
      else if (btn.dataset.action === 'view-task') viewTaskDetail(btn.dataset.taskId);
      else if (btn.dataset.action === 'approval-approve') decideApproval('approve');
      else if (btn.dataset.action === 'approval-deny') decideApproval('deny');
    }, once);

    // Event delegation for clickable task cards and rows with data-task-id
    document.addEventListener('click', function(e) {
      var el = e.target.closest('[data-task-id]:not(button):not([data-action])');
      if (!el) return;
      var tid = el.dataset.taskId;
      if (tid) viewTaskDetail(tid);
    }, once);

    document.addEventListener('keydown', function(e) {
      if (e.key === 'Escape') {
        var modal = $('task-detail-modal');
        if (modal && modal.style.display !== 'none') {
          closeTaskDetail();
        }
        // The logs and edit-worker dialogs close on Escape too.
        var logs = $('logs-modal');
        if (logs && logs.style.display !== 'none') closeLogs();
        var edit = $('edit-worker-modal');
        if (edit && edit.style.display !== 'none') closeEditWorker();
      }
    }, once);
  }

  // ══════════════════════════════════════════════════════
  // APPROVAL REQUEST (a chat card's link, Swarm audit SW-S03)
  // ══════════════════════════════════════════════════════

  var approvalPoll = null;
  var _APPROVAL_STATES = { pending: 1, approved: 1, denied: 1, timeout: 1, cancelled: 1, ended: 1 };

  function approvalStateLabel(s) {
    var k = String(s || '');
    return _APPROVAL_STATES[k] ? t('swarm.approval.st_' + k) : k;
  }

  // The call as the gate record keeps it, laid out to read; text that is not
  // JSON is shown as it is.
  function approvalCall(raw) {
    try { return JSON.stringify(JSON.parse(raw), null, 2); } catch (e) { return String(raw); }
  }

  function renderApproval(view) {
    var body = $('swarm-approval-body');
    var actions = $('swarm-approval-actions');
    if (!body) return;
    if (!view) {
      // Not on record: it will not appear later, so it is not asked again.
      body.textContent = t('swarm.approval.not_found');
      if (actions) actions.style.display = 'none';
      if (approvalPoll) { clearInterval(approvalPoll); approvalPoll = null; }
      return;
    }
    var html = '<div><strong>' + esc(t('swarm.approval.tool')) + ':</strong> <bdi translate="no" dir="ltr">'
      + esc(view.tool) + '</bdi></div>'
      + '<div data-approval-state="' + esc(view.status) + '"><strong>' + esc(t('swarm.approval.state'))
      + ':</strong> ' + esc(approvalStateLabel(view.status)) + '</div>';
    if (view.decided_by) {
      html += '<div><strong>' + esc(t('swarm.approval.decided')) + '</strong> <bdi translate="no">'
        + esc(view.decided_by + (view.decided_on ? ' (' + view.decided_on + ')' : '')) + '</bdi></div>';
    }
    if (view.status === 'pending' && view.deadline_at && window.KazmaFormat) {
      html += '<div>' + esc(t('swarm.approval.deadline', { time: window.KazmaFormat.time(view.deadline_at) })) + '</div>';
    }
    if (view.arguments === null || view.arguments === undefined) {
      html += '<p>' + esc(t('swarm.approval.no_arguments')) + '</p>';
    } else {
      html += '<div style="margin-top:10px;"><strong>' + esc(t('swarm.approval.arguments')) + '</strong></div>'
        + '<pre class="swarm-approval-call" translate="no" dir="ltr" style="white-space:pre-wrap;word-break:break-word;max-height:420px;overflow:auto;">'
        + esc(approvalCall(view.arguments)) + '</pre>'
        + '<div>' + esc(t('swarm.approval.digest')) + ' <code translate="no" dir="ltr">'
        + esc(view.arguments_digest) + '</code></div>';
    }
    body.innerHTML = html;
    var pending = view.status === 'pending';
    if (actions) actions.style.display = pending ? 'flex' : 'none';
    if (!pending && approvalPoll) { clearInterval(approvalPoll); approvalPoll = null; }
  }

  function loadApproval() {
    var panel = $('swarm-approval');
    if (!panel) return;
    var url = '/api/swarm/approvals/' + encodeURIComponent(panel.dataset.approvalId || '');
    fetch(url, { credentials: 'same-origin' })
      .then(function (r) {
        return r.json().catch(function () { return null; })
          .then(function (data) { return { status: r.status, data: data }; });
      })
      .then(function (res) {
        if (res.status === 404) { renderApproval(null); return; }
        if (res.data && res.data.ok) renderApproval(res.data.approval);
      })
      .catch(function () { /* a restart: the next poll reads it again */ });
    // While it waits, another platform may answer it: show that here too.
    if (!approvalPoll) approvalPoll = setInterval(loadApproval, 5000);
  }

  function decideApproval(decision) {
    var panel = $('swarm-approval');
    if (!panel) return;
    var buttons = Array.prototype.slice.call(document.querySelectorAll('#swarm-approval-actions button'));
    buttons.forEach(function (b) { b.disabled = true; });
    var url = '/api/swarm/approvals/' + encodeURIComponent(panel.dataset.approvalId || '') + '/decide';
    window.kazmaSave(url, { method: 'POST', body: { decision: decision } })
      .then(function (data) {
        showToast(t(decision === 'approve' ? 'swarm.approval.done_approved' : 'swarm.approval.done_denied'), true);
        renderApproval(data && data.approval);
      })
      .catch(function (err) {
        if (err && err.status === 409) {
          showError(t('swarm.approval.not_pending'));
          if (err.body && err.body.approval) renderApproval(err.body.approval);
        } else if (err && err.status === 403 && err.body && err.body.error === 'not_yours') {
          showError(t('swarm.approval.not_yours'));
        } else if (err && err.status === 403) {
          showError(t('swarm.approval.forbidden'));
        } else {
          showError(t('swarm.approval.failed'));
        }
      })
      .then(function () { buttons.forEach(function (b) { b.disabled = false; }); });
  }

  // ══════════════════════════════════════════════════════
  // TAB NAVIGATION
  // ══════════════════════════════════════════════════════

  function switchTab(tabId) {
    // Update tab buttons
    var tabs = document.querySelectorAll('#swarm-tabs .tab');
    tabs.forEach(function(tab) { tab.classList.toggle('active', tab.dataset.tab === tabId); });
    // Update panels
    var panels = document.querySelectorAll('.tab-panel');
    panels.forEach(function(p) { p.style.display = 'none'; });
    var panel = $('panel-' + tabId);
    if (panel) panel.style.display = 'block';
    // Load data when switching to certain tabs
    if (tabId === 'task-history') loadTaskHistory();
    if (tabId === 'results-dashboard') loadResultsDashboard();
    if (tabId === 'worker-registry') loadWorkerMetrics();
    if (tabId === 'templates') loadTemplates();
    if (tabId === 'workflow-editor') {
      initMermaid();
      initVisualPipeline();
    }
    if (tabId === 'active-tasks') {
      loadActiveTasks();
      // Poll for updates while the tab is visible
      if (window._activeTasksPoll) clearInterval(window._activeTasksPoll);
      window._activeTasksPoll = setInterval(loadActiveTasks, 2000);
    } else {
      if (window._activeTasksPoll) { clearInterval(window._activeTasksPoll); window._activeTasksPoll = null; }
    }
  }

  // ══════════════════════════════════════════════════════
  // DATA FETCHING
  // ══════════════════════════════════════════════════════

  function fetchModels() {
    fetch('/api/swarm/models')
      .then(function(r) { return r.json(); })
      .then(function(data) {
        if (!data || typeof data !== 'object') data = {};
        modelOptions.providers = Array.isArray(data.providers) ? data.providers : [];
        modelOptions.providerEntries = Array.isArray(data.provider_entries) ? data.provider_entries : [];
        modelOptions.profiles = Array.isArray(data.profiles) ? data.profiles : [];
        modelOptions.defaults = data.defaults && typeof data.defaults === 'object' ? data.defaults : {};
        populateSwarmModelSelects();
      })
      .catch(function() {
        populateSwarmModelSelects();
      });
  }

  // Provider -> models map, from /api/models/options: the one list every
  // picker reads (kazma_core.models.options), each model marked when its
  // provider's location does not serve it (`served` false). It was built
  // from /api/providers' discovered and listed models, which nothing asks
  // the location about: a worker made with such a model got 404s (review of
  // 2ebde9601, tests/test_unserved_model_marks.py). Each option's value is
  // its provider:model reference, and the worker's provider is read from it:
  // a bare name went to the first provider listing it, so a model picked
  // under a provider that serves it could be booked on one that does not
  // (review of 3b2daaed2).
  var providerModelMap = []; // [{ name, label, models: [], refs: [], unserved: [] }] (unserved: refs)
  // True while the last read failed: the picker then says so, never "no
  // models available" (tests/js/test_swarm_model_picker.js).
  var providerModelsFailed = false;
  // The install's default, as the list names it (`default`: provider:model).
  var installModelRef = '';

  function populateSwarmModelSelects() {
    fetch('/api/models/options')
      .then(function(r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      })
      .then(function(data) {
        var options = data && Array.isArray(data.options) ? data.options : null;
        if (!options) throw new Error('model options unavailable');
        providerModelsFailed = false;
        installModelRef = String(data.default || '');
        var byName = {};
        providerModelMap = [];
        options.forEach(function(o) {
          if (!o || !o.provider || !o.model) return;
          var ref = o.ref || (o.provider + ':' + o.model);
          var g = byName[o.provider];
          if (!g) {
            g = byName[o.provider] = { name: o.provider, label: o.provider_label || o.provider, models: [], refs: [], unserved: [] };
            providerModelMap.push(g);
          }
          if (g.refs.indexOf(ref) !== -1) return;
          g.models.push(o.model);
          g.refs.push(ref);
          if (o.served === false) g.unserved.push(ref);
        });
        renderSwarmModelSelect('add-model-select', defaultModelRef());
        renderSwarmModelSelect('edit-worker-model', '');
      })
      .catch(function() {
        // The models an earlier read gave are still real; with none, the
        // picker says the read failed.
        providerModelsFailed = true;
        renderSwarmModelSelect('add-model-select', defaultModelRef());
        renderSwarmModelSelect('edit-worker-model', '');
      });
  }

  // A picked reference as { provider, model }: the provider is the group the
  // reference was listed under, never looked up by the model's name.
  function splitModelRef(ref) {
    var value = String(ref || '');
    for (var i = 0; i < providerModelMap.length; i++) {
      var at = providerModelMap[i].refs.indexOf(value);
      if (at !== -1) return { provider: providerModelMap[i].name, model: providerModelMap[i].models[at] };
    }
    return { provider: '', model: value };
  }

  // The reference of *provider*'s *model* when listed (a worker's own pair),
  // else of the first listing that serves *model*, else ''.
  function refFor(provider, model) {
    if (!model) return '';
    var served = '';
    for (var i = 0; i < providerModelMap.length; i++) {
      var g = providerModelMap[i];
      var at = g.models.indexOf(model);
      if (at === -1) continue;
      if (provider && g.name === provider) return g.refs[at];
      if (!served && g.unserved.indexOf(g.refs[at]) === -1) served = g.refs[at];
    }
    return served;
  }

  function renderSwarmModelSelect(selectId, currentValue) {
    var sel = $(selectId);
    if (!sel) return;
    if (providerModelMap.length === 0) {
      sel.innerHTML = '<option value="">' + esc(t(providerModelsFailed ? 'swarm.models_load_failed' : 'swarm.no_models')) + '</option>';
      return;
    }
    var html = '';
    providerModelMap.forEach(function(g) {
      html += '<optgroup label="' + esc(g.label) + '">';
      g.refs.forEach(function(ref, i) {
        var m = g.models[i];
        var selAttr = (ref === currentValue) ? ' selected' : '';
        var label = g.unserved.indexOf(ref) !== -1 ? m + ' · ' + t('common.ui.model_not_served_here') : m;
        html += '<option value="' + esc(ref) + '"' + selAttr + '>' + esc(label) + '</option>';
      });
      html += '</optgroup>';
    });
    sel.innerHTML = html;
    if (currentValue) sel.value = currentValue;
  }

  // The reference a new worker starts on: the install's model where a
  // provider serves it, else the first served one ('' with nothing served,
  // or before the list is read: the person picks).
  function defaultModelRef() {
    for (var k = 0; k < providerModelMap.length; k++) {
      var listed = providerModelMap[k];
      if (listed.refs.indexOf(installModelRef) !== -1 && listed.unserved.indexOf(installModelRef) === -1) {
        return installModelRef;
      }
    }
    for (var i = 0; i < providerModelMap.length; i++) {
      var group = providerModelMap[i];
      for (var j = 0; j < group.refs.length; j++) {
        if (group.unserved.indexOf(group.refs[j]) === -1) return group.refs[j];
      }
    }
    return '';
  }

  // The model and the provider of that one reference: a default model was
  // paired with providers[0], another provider's, and fell back to the
  // unfiltered first model.
  function defaultModelOption() {
    return splitModelRef(defaultModelRef()).model;
  }

  function defaultProviderOption() {
    return splitModelRef(defaultModelRef()).provider;
  }

  function profileOptionLabel(profile) {
    if (!profile || typeof profile !== 'object') return '';
    var name = String(profile.name || '').trim();
    var provider = String(profile.provider || '').trim();
    var model = String(profile.model || '').trim();
    if (!name) return '';
    if (provider && model) return name + ' (' + provider + ' / ' + model + ')';
    if (model) return name + ' (' + model + ')';
    if (provider) return name + ' (' + provider + ')';
    return name;
  }

  function findProfileByName(profileName) {
    var target = String(profileName || '').trim();
    if (!target) return null;
    for (var i = 0; i < modelOptions.profiles.length; i++) {
      var profile = modelOptions.profiles[i] || {};
      if (String(profile.name || '').trim() === target) return profile;
    }
    return null;
  }

  function providerDisplayName(providerName) {
    var name = providerName || '';
    for (var i = 0; i < modelOptions.providerEntries.length; i++) {
      var entry = modelOptions.providerEntries[i] || {};
      if (entry.name === name && entry.display_name) {
        return String(entry.display_name);
      }
    }
    return name;
  }

  function ensureProviderOption(select, providerName) {
    if (!select) return;
    var cleanName = String(providerName || '').trim();
    if (!cleanName) return;
    for (var i = 0; i < select.options.length; i++) {
      if (select.options[i].value === cleanName) return;
    }
    var option = document.createElement('option');
    option.value = cleanName;
    option.textContent = providerDisplayName(cleanName) || cleanName;
    select.appendChild(option);
  }

  function populateProviderSelect(selectId) {
    var select = $(selectId);
    if (!select) return;

    var providers = modelOptions.providers || [];
    if (!providers.length) {
      select.innerHTML = '<option value="">' + esc(defaultProviderOption()) + '</option>';
      return;
    }

    select.innerHTML = providers.map(function(providerName) {
      var label = providerDisplayName(providerName);
      return '<option value="' + esc(providerName) + '">' + esc(label) + '</option>';
    }).join('');
  }

  function refreshStatus() {
    // null while the server restarts (a proxy's HTML error page): keep what
    // is shown and let the next tick try again.
    window.kazmaGetJson('/api/swarm/status')
      .then(function(data) {
        if (!data) return;
        workers = data.workers || [];
        updateSwarmControls(data.started, data.count, data.templates);
        updateMetrics(data);
        updateBreakerBadges(workers);
        var banner = $('setup-banner');
        if (banner && data.setup_instructions) {
          banner.style.display = 'block';
          banner.querySelector('.setup-text').textContent = data.setup_instructions;
        } else if (banner) {
          banner.style.display = 'none';
        }
      })
      .catch(function(err) {
        console.error('Swarm status fetch failed:', err);
      });
  }

  // Nothing running is not "stopped" while templates can spawn a worker for
  // the next task: the page said "Stopped" over a swarm that answered in
  // 3 s (2026-09-28).
  function onDemand(started, count, templates) {
    return !started && !count && templates > 0;
  }

  function updateSwarmControls(started, count, templates) {
    var statusEl = $('swarm-status-text');
    var startBtn = $('swarm-start');
    var stopBtn = $('swarm-stop');
    if (statusEl) {
      statusEl.innerHTML = started
        ? '<span style="color:var(--success);">' + esc(window.kazmaCount('swarm.status_running', count || 0)) + '</span>'
        : onDemand(started, count, templates)
          ? '<span style="color:var(--text-secondary);">' + esc(t('swarm.status_on_demand')) + '</span>'
          : '<span style="color:var(--text-muted);">' + esc(window.kazmaCount('swarm.status_stopped', count || 0)) + '</span>';
    }
    if (startBtn) startBtn.disabled = started;
    if (stopBtn) stopBtn.disabled = !started;
  }

  function updateMetrics(data) {
    var ready = onDemand(data.started, data.count, data.templates);
    setText('metric-worker-count', String(data.count || 0));
    setText('metric-swarm-status', data.started ? t('swarm.running') : (ready ? t('swarm.on_demand') : t('swarm.stopped')));
    setText('metric-swarm-status-sub', data.started ? t('swarm.swarm_active') : (ready ? t('swarm.on_demand_sub') : t('swarm.swarm_idle')));
    // The status tile's tone follows the swarm: running, on demand, stopped.
    var tile = $('swarm-status-tile');
    if (tile) {
      var tone = data.started ? 'tone-success' : (ready ? 'tone-accent' : 'tone-neutral');
      tile.className = String(tile.className || '').replace(/\btone-[a-z]+\b/g, '').trim() + ' ' + tone;
    }
    var busy = workers.filter(function(w) { return w.status === 'busy'; }).length;
    setText('metric-busy', String(busy));
    // Fetch aggregated metrics for tasks-today and total-cost
    fetch('/api/swarm/workers/metrics/all')
      .then(function(r) { return r.ok ? r.json() : {}; })
      .then(function(metricsData) {
        var metrics = metricsData.metrics || [];
        var tasksToday = 0;
        var totalCost = 0;
        metrics.forEach(function(m) {
          tasksToday += (m.tasks_completed || 0) + (m.tasks_failed || 0);
          totalCost += parseFloat(m.total_cost || 0);
        });
        setText('metric-tasks-today', String(tasksToday));
        setText('metric-total-cost', '$' + totalCost.toFixed(2));
      })
      .catch(function() {});
  }

  function updateBreakerBadge(worker) {
    var cb = worker.circuit_breaker;
    // Class-driven single badge per worker (data-cb-worker). The old
    // duplicate-id + style.display scheme could never show the green
    // "closed" state (audit P1-4).
    var badge = document.querySelector('[data-cb-worker="' + (worker.name || '') + '"]');
    if (!badge) return;
    var closed = !cb || cb.state === 'closed';
    var state = closed ? 'closed' : String(cb.state || '');
    badge.className = 'badge cb-badge ' + (closed
      ? 'badge-success cb-badge-closed'
      : (cb.state === 'open' ? 'badge-danger' : 'badge-warning'));
    // The label only: writing the badge's text dropped its icon and put the
    // raw English state ("closed") on an Arabic page at the first refresh.
    var label = badge.querySelector('.cb-label');
    if (label) label.textContent = typeof window.tOr === 'function'
      ? window.tOr('swarm.cb_' + state.replace('-', '_'), state) : state;
    badge.title = t('swarm.circuit_failures', {n: ((cb && cb.consecutive_failures) || 0), threshold: ((cb && cb.failure_threshold) || 5)});
    var reset = document.querySelector('[data-cb-reset="' + (worker.name || '') + '"]');
    if (reset) reset.hidden = closed;
  }

  /* Close a worker's circuit breaker by hand, so it takes tasks again
     without waiting out the cool-down. */
  function resetBreaker(name) {
    if (!name) return;
    fetch('/api/swarm/workers/' + encodeURIComponent(name) + '/circuit-breaker/reset', { method: 'POST' })
      .then(function(r) { return r.json().then(function(d) { return { ok: r.ok, d: d }; }); })
      .then(function(res) {
        if (res.ok && res.d.status === 'ok') {
          showToast(t('swarm.toast_breaker_reset', {name: name}), true);
          updateBreakerBadge({ name: name, circuit_breaker: res.d.circuit_breaker });
        } else showError(res.d.message || t('swarm.breaker_reset_failed'));
      })
      .catch(function() { showError(t('swarm.breaker_reset_failed')); });
  }

  function updateBreakerBadges(workerList) {
    (workerList || []).forEach(updateBreakerBadge);
  }

  // ══════════════════════════════════════════════════════
  // ORCHESTRATION PATTERN CHANGE (VAL-UI-001, VAL-ORCH-042)
  // ══════════════════════════════════════════════════════

  function onPatternChange(pattern) {
    // Update hint text
    var hint = $('pattern-hint');
    if (hint) hint.textContent = patternHints[pattern] || '';

    // Show/hide conditional routes
    var condGroup = $('conditional-routes-group');
    if (condGroup) condGroup.style.display = pattern === 'conditional' ? 'block' : 'none';

    // Update aggregation default for consult/fan_out
    var aggSelect = $('adv-aggregation');
    if (aggSelect) {
      if (pattern === 'consult') aggSelect.value = 'synthesize';
      else if (pattern === 'fan_out') aggSelect.value = 'collect';
      else aggSelect.value = 'collect';
    }
  }

  // ══════════════════════════════════════════════════════
  // TASK DISPATCH (VAL-UI-003, VAL-UI-004, VAL-UI-005, VAL-ORCH-044)
  // ══════════════════════════════════════════════════════

  // "auto" is the engine's own route (dispatch_inner): the capability router
  // picks the best registered worker, or the autoscaler spawns one from a
  // template. It stands alone -- the server honours it only when no named
  // worker is chosen -- so the pickers keep it exclusive, and a list that
  // holds it is sent as ["auto"].
  function selectedWorkers(inputName) {
    var list = [];
    document.querySelectorAll('input[name="' + inputName + '"]:checked').forEach(function(cb) {
      list.push(cb.value);
    });
    return list.indexOf('auto') >= 0 ? ['auto'] : list;
  }

  // Bound on the picker itself, which leaves with the page on a soft
  // navigation (a document listener would pile up on every visit).
  function bindAutoExclusive(containerId, inputName) {
    var box = $(containerId);
    if (!box || box._autoExclusiveBound) return;
    box._autoExclusiveBound = true;
    box.addEventListener('change', function(e) {
      var picked = e.target;
      if (!picked || picked.name !== inputName || !picked.checked) return;
      box.querySelectorAll('input[name="' + inputName + '"]').forEach(function(other) {
        if (other === picked) return;
        if (picked.value === 'auto' || other.value === 'auto') other.checked = false;
      });
    });
  }

  function dispatchTask() {
    var workerList = selectedWorkers('selected_workers');

    var pattern = ($('pattern-select') || {}).value || 'dispatch';
    var task = ($('dispatch-task') || {}).value || '';
    var context = ($('dispatch-context') || {}).value || '';

    // Client-side validation: empty prompt blocked (VAL-ORCH-044)
    if (!task.trim()) {
      showError(t('swarm.err_prompt_required'));
      return;
    }
    if (!workerList.length && pattern !== 'broadcast') {
      showError(t('swarm.err_select_worker'));
      return;
    }

    // Build payload
    var payload = {
      workers: workerList,
      task: task,
      context: context,
      pattern: pattern,
      background: true,  // answered at once; progress and result on the stream (SW-S08)
      timeout: parseFloat(($('adv-timeout') || {}).value) || 300,
      aggregation: ($('adv-aggregation') || {}).value || 'collect',
      max_retries: parseInt(($('adv-retries') || {}).value, 10) || 0,
    };

    // Add validation schema if provided
    var validationStr = ($('adv-validation') || {}).value || '';
    if (validationStr.trim()) {
      try {
        payload.validation_schema = JSON.parse(validationStr);
      } catch (e) { /* ignore parse errors, server will handle */ }
    }

    // Add conditional routes if applicable
    if (pattern === 'conditional') {
      var routesStr = ($('conditional-routes') || {}).value || '';
      if (routesStr.trim()) {
        try {
          payload.metadata = { routes: JSON.parse(routesStr) };
        } catch (e) {
          showError(t('swarm.err_invalid_routes'));
          return;
        }
      }
    }

    // Disable dispatch button to prevent double-submit
    var dispatchBtn = $('btn-dispatch');
    if (dispatchBtn) { dispatchBtn.disabled = true; dispatchBtn.textContent = t('swarm.dispatching'); }

    // Show a pending card immediately (without SSE) so the user sees activity.
    var pendingTaskId = 'pending-' + Date.now();
    var pendingData = {
      task: task,
      pattern: pattern,
      workers: workerList,
      background: true,
    };
    // Create the card without connecting SSE yet — we'll connect after
    // the POST returns the real task_id.
    appendPendingResult(workerList, task, pattern);
    var pendingCard = createActiveTaskCard(pendingTaskId, pendingData);
    switchTab('active-tasks');

    fetch('/api/swarm/dispatch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
      .then(function(r) { return r.json(); })
      .then(function(data) {
        if (data.status === 'ok' || data.status === 'warning') {
          var dispatchedCount = (data.dispatched || []).length;
          showToast(window.kazmaCount('swarm.task_dispatched_to', dispatchedCount), true);

          // Connect SSE for live updates using the real task id; a
          // background dispatch's results arrive on it (SW-S08).
          if (data.task_id) {
            data.task = data.task || task;
            data.pattern = data.pattern || pattern;
            data.renderOnComplete = !(data.results && data.results.length);
            upgradePendingTaskCard(pendingTaskId, data.task_id, data);
            connectSSE(data.task_id, data);
          }

          // Render results
          if (data.results && data.results.length) {
            renderTaskResults(data, task, pattern);
          }

          // Clear prompt
          var taskEl = $('dispatch-task'); if (taskEl) taskEl.value = '';
          var ctxEl = $('dispatch-context'); if (ctxEl) ctxEl.value = '';
        } else {
          // Dispatch failed: remove the optimistic card and notify the user.
          removeActiveTaskCard(pendingTaskId);
          showError(dispatchRefusalText(data, t('swarm.dispatch_failed')));
        }
        refreshStatus();
      })
      .catch(function(err) {
        removeActiveTaskCard(pendingTaskId);
        showError(err.message);
      })
      .finally(function() {
        var btn = $('btn-dispatch');
        if (btn) { btn.disabled = false; btn.innerHTML = icon('zap') + ' ' + esc(t('swarm.dispatch_btn')); }
      });
  }

  // ══════════════════════════════════════════════════════
  // ACTIVE TASK CARD HELPERS
  // ══════════════════════════════════════════════════════

  function removeActiveTaskCard(taskId) {
    var card = $('active-task-' + taskId);
    if (card) card.remove();
    var state = activeTasks[taskId];
    if (state && state.timer) clearInterval(state.timer);
    if (state && state.sse) {
      try { state.sse.close(); } catch (e) {}
    }
    delete activeTasks[taskId];
    var listEl = $('active-tasks-list');
    var emptyEl = $('active-tasks-empty');
    if (listEl && emptyEl && !listEl.children.length) emptyEl.style.display = 'block';
  }

  function upgradePendingTaskCard(pendingTaskId, realTaskId, data) {
    if (pendingTaskId === realTaskId) return;
    var oldCard = $('active-task-' + pendingTaskId);
    if (!oldCard) return;
    oldCard.id = 'active-task-' + realTaskId;
    var statusEl = $('status-' + pendingTaskId);
    var timerEl = $('timer-' + pendingTaskId);
    var eventsEl = $('events-' + pendingTaskId);
    var checkpointEl = $('checkpoint-' + pendingTaskId);
    var handoffEl = $('handoff-' + pendingTaskId);
    if (statusEl) statusEl.id = 'status-' + realTaskId;
    if (timerEl) timerEl.id = 'timer-' + realTaskId;
    if (eventsEl) eventsEl.id = 'events-' + realTaskId;
    if (checkpointEl) checkpointEl.id = 'checkpoint-' + realTaskId;
    if (handoffEl) handoffEl.id = 'handoff-' + realTaskId;
    var oldState = activeTasks[pendingTaskId];
    if (oldState) {
      oldState.sse.close();
      clearInterval(oldState.timer);
      delete activeTasks[pendingTaskId];
    }
  }

  // ══════════════════════════════════════════════════════
  // SSE STREAMING (Active Tasks)
  // ══════════════════════════════════════════════════════

  function createActiveTaskCard(taskId, initialData) {
    var emptyEl = $('active-tasks-empty');
    if (emptyEl) emptyEl.style.display = 'none';
    var listEl = $('active-tasks-list');
    if (!listEl) return null;

    var cardId = 'active-task-' + taskId;
    // Don't create duplicate cards
    if ($(cardId)) return $(cardId);

    var card = document.createElement('div');
    card.className = 'card';
    card.id = cardId;
    card.style.marginBottom = '12px';
    card.innerHTML =
      '<div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px;">' +
        '<div style="display:flex;align-items:center;gap:8px;">' +
          '<span translate="no" style="font-weight:600;font-size:0.9rem;">' + esc(taskId.slice(0, 16)) + '…</span>' +
          '<span class="badge badge-warning" id="status-' + taskId + '">' + esc(t('swarm.running_lower')) + '</span>' +
        '</div>' +
        '<span style="font-size:0.75rem;color:var(--text-muted);" id="timer-' + taskId + '">0s</span>' +
      '</div>' +
      '<div style="font-size:0.8rem;color:var(--text-muted);margin-bottom:8px;">' + esc((initialData.task || '').slice(0, 100)) + '</div>' +
      '<div id="events-' + taskId + '" style="display:flex;flex-direction:column;gap:4px;"></div>' +
      '<!-- HITL Checkpoint area -->' +
      '<div id="checkpoint-' + taskId + '" style="display:none;margin-top:12px;padding:12px;border:1px solid var(--warning);border-radius:var(--radius);background:var(--warning-subtle);"></div>' +
      '<!-- Handoff chain area -->' +
      '<div id="handoff-' + taskId + '" style="display:none;margin-top:8px;font-size:0.8rem;"></div>';

    listEl.insertBefore(card, listEl.firstChild);
    return card;
  }

  function ResilientEventSource(url, options) {
    options = options || {};
    var self = this;
    this.url = url;
    this.listeners = {};
    this.maxRetries = options.maxRetries || 10;
    this.baseDelay = options.baseDelay || 1000;
    this.maxDelay = options.maxDelay || 30000;
    this.retryCount = 0;
    this.source = null;
    this.isClosedManually = false;
    this.onerror = null;
    this.onopen = null;
    // The last event id seen: a reconnect asks only for what came after it,
    // and an event at or below it is a repeat (Swarm audit SW-S09).
    this.lastEventId = null;

    function fresh(e) {
      var id = e && e.lastEventId ? Number(e.lastEventId) : NaN;
      if (isNaN(id)) return true;
      if (self.lastEventId !== null && id <= self.lastEventId) return false;
      self.lastEventId = id;
      return true;
    }

    this.addEventListener = function(event, callback) {
      if (!self.listeners[event]) self.listeners[event] = [];
      self.listeners[event].push(callback);
      if (self.source) {
        self.source.addEventListener(event, function(e) { if (fresh(e)) callback(e); });
      }
    };

    this.close = function() {
      self.isClosedManually = true;
      if (self.source) {
        try { self.source.close(); } catch(e) {}
      }
    };

    function connect() {
      if (self.isClosedManually) return;
      var url = self.url;
      if (self.lastEventId !== null) {
        url += (url.indexOf('?') === -1 ? '?' : '&') + 'last_event_id=' + encodeURIComponent(self.lastEventId);
      }
      self.source = new EventSource(url);

      // Re-bind all registered event listeners
      Object.keys(self.listeners).forEach(function(event) {
        self.listeners[event].forEach(function(callback) {
          self.source.addEventListener(event, function(e) {
            self.retryCount = 0; // reset on message/event
            if (fresh(e)) callback(e);
          });
        });
      });

      self.source.onopen = function() {
        self.retryCount = 0;
        if (self.onopen) self.onopen();
      };

      self.source.onerror = function(err) {
        if (self.isClosedManually) return;
        try { self.source.close(); } catch(e) {}

        self.retryCount++;
        if (self.retryCount > self.maxRetries) {
          console.warn("SSE connection to " + self.url + " failed repeatedly after " + self.maxRetries + " retries.");
          if (self.onerror) self.onerror(err);
          return;
        }

        var delay = Math.min(self.maxDelay, self.baseDelay * Math.pow(2, self.retryCount - 1)) + Math.random() * 1000;
        console.debug("SSE disconnected from " + self.url + ". Reconnecting in " + Math.round(delay) + "ms (attempt " + self.retryCount + ")...");
        
        setTimeout(connect, delay);
      };
    }

    connect();
  }

  function connectSSE(taskId, initialData) {
    // Create or reuse active task card
    var card = createActiveTaskCard(taskId, initialData);
    if (!card) return;

    // Start timer
    var startTime = Date.now();
    var timerInterval = setInterval(function() {
      var elapsed = Math.round((Date.now() - startTime) / 1000);
      setText('timer-' + taskId, elapsed + 's');
    }, 1000);

    // SSE connection
    var evtSource = new ResilientEventSource('/api/swarm/tasks/' + encodeURIComponent(taskId) + '/stream');
    activeTasks[taskId] = { sse: evtSource, events: [], timer: timerInterval };

    evtSource.addEventListener('task_started', function(e) {
      addEventLine(taskId, '', t('swarm.task_started'));
    });

    evtSource.addEventListener('worker_started', function(e) {
      var data = parseSseData(e); if (!data) return;
      addEventLine(taskId, '', t('swarm.worker_started', {worker: data.worker, step: (Number(data.step) || 0)}));
    });

    evtSource.addEventListener('worker_progress', function(e) {
      var data = parseSseData(e); if (!data) return;
      addEventLine(taskId, '', data.worker + ': ' + window.kazmaCount('swarm.tokens_inline', Number(data.tokens) || 0));
    });

    evtSource.addEventListener('worker_completed', function(e) {
      var data = parseSseData(e); if (!data) return;
      var icon = data.status === 'success' ? '' : '';
      addEventLine(taskId, icon, ': ' + stateLabel(data.status), workerLabel(data.worker));
    });

    evtSource.addEventListener('checkpoint', function(e) {
      var data = parseSseData(e); if (!data) return;
      // HITL checkpoint (VAL-HITL-002)
      var cpEl = $('checkpoint-' + taskId);
      if (cpEl) {
        cpEl.style.display = 'block';
        cpEl.innerHTML =
          '<div style="font-weight:600;margin-bottom:8px;color:var(--warning);">' + esc(t('swarm.checkpoint_step', {step: (Number(data.step) || 0)})) + '</div>' +
          '<div translate="no" style="font-size:0.8rem;color:var(--text-secondary);margin-bottom:8px;max-height:100px;overflow-y:auto;">' + esc(data.output_preview || t('swarm.no_preview')) + '</div>' +
          '<div style="display:flex;gap:8px;">' +
            '<button class="btn btn-primary btn-sm" data-action="approve" data-task-id="' + esc(taskId) + '">' + esc(t('swarm.approve')) + '</button>' +
            '<button class="btn btn-danger btn-sm" data-action="reject" data-task-id="' + esc(taskId) + '">' + esc(t('swarm.reject')) + '</button>' +
          '</div>';
      }
    });

    evtSource.addEventListener('handoff', function(e) {
      var data = parseSseData(e); if (!data) return;
      // Handoff chain visualization (VAL-HAND-007)
      var hfEl = $('handoff-' + taskId);
      if (hfEl) {
        hfEl.style.display = 'block';
        // Cap the chain at 8 badges — innerHTML += used to grow unboundedly
        // within a card's lifetime.
        while (hfEl.children.length >= 8) hfEl.removeChild(hfEl.firstChild);
        hfEl.innerHTML += '<span class="badge badge-info" translate="no" style="margin-inline-end:4px;">' + esc(data.from) + ' -> ' + esc(data.to) + '</span>';
      }
    });

    evtSource.addEventListener('task_completed', function(e) {
      var data = parseSseData(e); if (!data) return;
      clearInterval(timerInterval);
      var statusEl = $('status-' + taskId);
      if (statusEl) {
        statusEl.textContent = data.result ? stateLabel(data.result.status) : t('swarm.completed');
        statusEl.className = 'badge badge-' + ((data.result && data.result.status === 'success') ? 'success' : 'danger');
      }
      addEventLine(taskId, '', t('swarm.task_completed'));
      // A background dispatch the task store could not record: nothing ran.
      if (data.result && data.result.metadata && (data.result.metadata.code === 'task_store_unavailable' || data.result.metadata.code === 'space_refused')) {
        showError(dispatchRefusalText(data.result.metadata, t('swarm.dispatch_failed')));
      }
      evtSource.close();
      // Keep the completed card visible for a few seconds so the user can see
      // it finished, then refresh the dashboard. The activeTasks entry is
      // removed without deleting the DOM card immediately.
      if (activeTasks[taskId]) {
        clearInterval(activeTasks[taskId].timer);
        delete activeTasks[taskId];
      }

      // A background dispatch's results are rendered when it ends.
      if (data.result && initialData && initialData.renderOnComplete) {
        renderTaskResults({
          results: data.result.worker_results || [],
          synthesized_output: data.result.synthesized_output,
          aggregated_output: data.result.aggregated_output,
        }, initialData.task || '', initialData.pattern || 'dispatch');
      }
      // Store result for dashboard
      if (data.result) {
        data.result._prompt = initialData.task || '';
        data.result._pattern = initialData.pattern || ($('pattern-select') || {}).value || 'dispatch';
        completedResults.unshift(data.result);
      }
      // Refresh the dashboard so the completed task appears immediately.
      if ($('panel-results-dashboard') && $('panel-results-dashboard').style.display === 'block') {
        loadResultsDashboard();
      }
      // Optionally prune the active card after a short delay so completed work
      // does not pile up indefinitely in the active panel.
      setTimeout(function() {
        var card = $('active-task-' + taskId);
        if (card) card.remove();
        var listEl = $('active-tasks-list');
        var emptyEl = $('active-tasks-empty');
        if (listEl && emptyEl && !listEl.children.length) emptyEl.style.display = 'block';
      }, 5000);
    });

    evtSource.onerror = function() {
      console.warn('SSE connection failed repeatedly, closing.');
      evtSource.close();
      clearInterval(timerInterval);
      delete activeTasks[taskId];
      var statusEl = $('status-' + taskId);
      if (statusEl) statusEl.textContent = t('common.error');
    };
  }

  function addEventLine(taskId, icon, text, worker) {
    var eventsEl = $('events-' + taskId);
    if (!eventsEl) return;
    var line = document.createElement('div');
    line.style.cssText = 'font-size:0.8rem;color:var(--text-secondary);display:flex;align-items:center;gap:6px;';
    var iconEl = document.createElement('span');
    iconEl.textContent = icon;
    var textEl = document.createElement('span');
    if (worker !== undefined) {
      var workerEl = document.createElement('span');
      workerEl.setAttribute('translate', 'no');
      workerEl.textContent = worker;
      textEl.appendChild(workerEl);
    }
    textEl.appendChild(document.createTextNode(text));
    line.appendChild(iconEl);
    line.appendChild(textEl);
    eventsEl.appendChild(line);
    eventsEl.scrollTop = eventsEl.scrollHeight;
  }

  // ══════════════════════════════════════════════════════
  // HITL CHECKPOINT (VAL-HITL-002)
  // ══════════════════════════════════════════════════════

  // An approve/reject answer (Swarm audit SW-S08): ok only when the server
  // says so -- the page used to report any answer, a 403 included, as done.
  function readDecision(r) {
    return r.json().catch(function() { return {}; }).then(function(data) {
      data = data || {};
      data._ok = r.ok && data.status === 'ok';
      return data;
    });
  }

  function decisionErrorText(data) {
    if (data.code === 'swarm_at_capacity') return t('swarm.at_capacity', {n: data.max_concurrent_tasks});
    if (data.code === 'not_pending') return t('swarm.checkpoint_not_pending');
    if (data.code === 'approval_refused') return t('swarm.approval_refused');
    if (data.code === 'approval_not_recorded') return t('swarm.approval_not_recorded');
    if (data.code === 'temporal_unavailable') return t('swarm.temporal_unavailable');
    if (data.code === 'not_yours') return t('swarm.not_yours');
    return data.message || t('common.error');
  }

  function approveCheckpoint(taskId) {
    fetch('/api/swarm/tasks/' + encodeURIComponent(taskId) + '/approve', { method: 'POST' })
      .then(readDecision)
      .then(function(data) {
        if (!data._ok) { showError(t('swarm.approve_failed', {msg: decisionErrorText(data)})); return; }
        showToast(t('swarm.checkpoint_approved'), true);
        var cpEl = $('checkpoint-' + taskId);
        if (cpEl) cpEl.style.display = 'none';
      })
      .catch(function(err) { showError(t('swarm.network_error_approving', {msg: err.message})); });
  }

  function rejectCheckpoint(taskId) {
    fetch('/api/swarm/tasks/' + encodeURIComponent(taskId) + '/reject', { method: 'POST' })
      .then(readDecision)
      .then(function(data) {
        if (!data._ok) { showError(t('swarm.reject_failed', {msg: decisionErrorText(data)})); return; }
        showToast(t('swarm.checkpoint_rejected'), false);
        var cpEl = $('checkpoint-' + taskId);
        if (cpEl) cpEl.style.display = 'none';
      })
      .catch(function(err) { showError(t('swarm.network_error_rejecting', {msg: err.message})); });
  }

  function cancelTask(taskId) {
    fetch('/api/swarm/tasks/' + encodeURIComponent(taskId) + '/cancel', { method: 'POST' })
      .then(function(r) { return r.json(); })
      .then(function(data) {
        if (data.status === 'ok') {
          showToast(t('swarm.task_cancelled'), true);
          closeTaskDetail();
          loadActiveTasks();
        } else {
          showError(dispatchRefusalText(data, t('swarm.cancel_failed')));
        }
      })
      .catch(function(err) { showError(t('swarm.cancel_failed', {msg: err.message})); });
  }

  // A refusal the server names by code is worded here, in the page's
  // language; any other answer shows the server's message.
  function dispatchRefusalText(data, fallback) {
    if (data && data.code === 'swarm_at_capacity') {
      return t('swarm.at_capacity', {n: data.max_concurrent_tasks});
    }
    if (data && data.code === 'space_refused') {
      return t('swarm.space_refused');
    }
    if (data && data.code === 'task_store_unavailable') {
      return t('swarm.task_store_unavailable');
    }
    // AUD-070: the engine did not load; the task was not recorded or run.
    if (data && data.code === 'swarm_engine_unavailable') {
      return t('swarm.engine_unavailable');
    }
    if (data && data.code === 'workers_not_registered') {
      return t('swarm.workers_not_registered', {names: (data.missing || []).join(', ')});
    }
    // Spaces S1-15 review: whose task it is and where its result goes are
    // Kazma's to record, and only the person who asked answers a task.
    if (data && data.code === 'metadata_set_by_kazma') {
      return t('swarm.metadata_set_by_kazma', {keys: (data.keys || []).join(', ')});
    }
    if (data && data.code === 'not_yours') return t('swarm.not_yours');
    return (data && data.message) || fallback;
  }

  function retryTask(taskId, acknowledged) {
    var url = '/api/swarm/tasks/' + encodeURIComponent(taskId) + '/retry' +
      (acknowledged ? '?acknowledge_unknown=1' : '');
    fetch(url, { method: 'POST' })
      .then(function(r) { return r.json(); })
      .then(function(data) {
        if (data.status === 'ok') {
          showToast(t('swarm.task_retried', {id: data.new_task_id}), true);
          closeTaskDetail();
          loadActiveTasks();
        } else if (data.code === 'retry_outcome_unknown' && !acknowledged) {
          // The original may already have changed things: ask before a retry
          // that could do it again (Swarm audit SW-E08).
          window.kazmaConfirm({
            title: t('swarm.retry_unknown_title'),
            message: t('swarm.retry_unknown_body', {tools: (data.tools || []).join(', ')}),
            confirmText: t('swarm.retry_task'),
            danger: true,
          }).then(function(ok) { if (ok) retryTask(taskId, true); });
        } else {
          showError(dispatchRefusalText(data, t('swarm.retry_failed')));
        }
      })
      .catch(function(err) { showError(t('swarm.retry_failed_msg', {msg: err.message})); });
  }

  // ══════════════════════════════════════════════════════
  // TASK RESULTS RENDERING
  // ══════════════════════════════════════════════════════

  // The newest tasks the task store holds, whoever dispatched them: a chat's
  // dispatch_swarm, the API, another tab. Only dispatches made from this
  // page filled the card, so on 2026-11-05 it said "No tasks dispatched yet"
  // over five finished tasks. A stored task's card opens its details.
  var RECENT_RESULTS = 5;

  function hideResultsNotes() {
    var emptyEl = $('task-results-empty');
    if (emptyEl) emptyEl.style.display = 'none';
    var statusEl = $('task-results-status');
    if (statusEl) statusEl.style.display = 'none';
  }

  function recentResultOutput(task) {
    var out = task.synthesized_output || task.aggregated_output || '';
    if (!out) {
      var withOutput = (task.worker_results || []).filter(function(r) { return r && r.output; });
      if (withOutput.length) out = withOutput[0].output;
    }
    return String(out || '');
  }

  function recentResultCard(task) {
    var status = String(task.status || '').toLowerCase();
    var good = status === 'completed' || status === 'success';
    var bad = status === 'failed' || status === 'error' || status === 'cancelled' || status === 'timeout';
    var statusColor = good ? 'var(--success)' : bad ? 'var(--danger)' : 'var(--warning)';
    var statusBg = good ? 'var(--success-subtle)' : bad ? 'var(--danger-subtle)' : 'var(--warning-subtle)';
    var output = recentResultOutput(task);
    var card = document.createElement('div');
    card.className = 'task-result-card card-nested';
    card.setAttribute('data-task-id', String(task.id || task.task_id || ''));
    card.style.cssText = 'padding:12px;margin-bottom:8px;cursor:pointer;';
    card.innerHTML =
      '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:4px;">' +
        '<span translate="no" style="font-weight:600;font-size:0.85rem;color:var(--accent);">' + esc(workerLabels(task.workers) || '?') + '</span>' +
        '<span class="badge" style="background:' + statusBg + ';color:' + statusColor + ';">• ' + esc(stateLabel(task.status)) + '</span>' +
      '</div>' +
      '<div translate="no" style="font-size:0.8rem;color:var(--text-muted);">' + esc(String(task.prompt || '').slice(0, 120)) + '</div>' +
      (output ? '<div translate="no" style="margin-top:6px;padding:8px;background:var(--surface-sunken);border-radius:var(--tile-radius);font-family:var(--font-mono);font-size:0.75rem;color:var(--text-secondary);white-space:pre-wrap;max-height:150px;overflow-y:auto;">' + esc(output.slice(0, 500)) + '</div>' : '') +
      (!output && task.error ? '<div translate="no" style="margin-top:4px;padding:8px;background:var(--danger-subtle);border-radius:4px;font-size:0.75rem;color:var(--danger);">[!]  ' + esc(String(task.error).slice(0, 500)) + '</div>' : '');
    return card;
  }

  // An active task's status as a shared badge, in its state's tone.
  function activeStatusClass(status) {
    var s = String(status || 'running').toLowerCase();
    var tone = s === 'paused' ? 'badge-info'
      : (s === 'completed' || s === 'success') ? 'badge-success'
      : (s === 'failed' || s === 'error' || s === 'cancelled' || s === 'timeout') ? 'badge-danger'
      : 'badge-warning';
    return ['active-task-status', 'status-' + s, 'badge', tone].join(' ');
  }

  function hasResultCard(listEl, taskId) {
    var cards = listEl.children || [];
    for (var i = 0; i < cards.length; i++) {
      if (cards[i].getAttribute && cards[i].getAttribute('data-task-id') === taskId) return true;
    }
    return false;
  }

  function loadRecentResults() {
    return fetch('/api/swarm/tasks?pageSize=' + RECENT_RESULTS)
      .then(function(r) {
        // A refused read is a failure, never "no tasks dispatched".
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      })
      .then(function(data) {
        var listEl = $('task-results-list');
        if (!listEl) return;
        var statusEl = $('task-results-status');
        if (statusEl) statusEl.style.display = 'none';
        (data.tasks || []).forEach(function(task) {
          var id = String(task.id || task.task_id || '');
          if (!id || hasResultCard(listEl, id)) return;
          // After the cards this page added: they are newer.
          listEl.appendChild(recentResultCard(task));
        });
        var emptyEl = $('task-results-empty');
        if (emptyEl) emptyEl.style.display = (listEl.children || []).length ? 'none' : 'block';
      })
      .catch(function() {
        var listEl = $('task-results-list');
        var statusEl = $('task-results-status');
        if (!statusEl) return;
        if (listEl && (listEl.children || []).length) { statusEl.style.display = 'none'; return; }
        statusEl.textContent = t('common.request_failed');
        statusEl.style.display = 'block';
      });
  }

  function appendPendingResult(workerNames, task, pattern) {
    hideResultsNotes();
    var listEl = $('task-results-list');
    if (!listEl) return;
    var card = document.createElement('div');
    card.className = 'task-result-card card-nested';
    card.setAttribute('data-pending', '1');
    card.style.cssText = 'padding:12px;margin-bottom:8px;';
    card.innerHTML =
      '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px;">' +
        '<span translate="no" style="font-weight:600;font-size:0.85rem;color:var(--accent);">' + esc(workerLabels(workerNames)) + '</span>' +
        '<span class="badge badge-warning">• ' + esc(t('swarm.pending')) + '</span>' +
      '</div>' +
      '<div translate="no" style="font-size:0.8rem;color:var(--text-muted);">' + esc(task.slice(0, 120)) + '</div>' +
      '<div class="task-result-output" style="font-size:0.75rem;color:var(--text-tertiary);margin-top:4px;">' + esc(t('swarm.waiting')) + '</div>';
    listEl.insertBefore(card, listEl.firstChild);
  }

  function renderTaskResults(data, task, pattern) {
    hideResultsNotes();
    var listEl = $('task-results-list');
    if (!listEl) return;
    // Remove pending card
    var pendingCard = listEl.querySelector('.task-result-card[data-pending]');
    if (pendingCard) pendingCard.remove();

    var results = data.results || [];
    results.forEach(function(r) {
      var statusColor = r.status === 'success' ? 'var(--success)' : r.status === 'error' ? 'var(--danger)' : 'var(--warning)';
      var statusBg = r.status === 'success' ? 'var(--success-subtle)' : r.status === 'error' ? 'var(--danger-subtle)' : 'var(--warning-subtle)';
      var card = document.createElement('div');
      card.className = 'task-result-card card-nested';
      card.style.cssText = 'padding:12px;margin-bottom:8px;';
      card.innerHTML =
        '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">' +
          '<span translate="no" style="font-weight:600;font-size:0.85rem;color:var(--accent);">' + esc(workerLabel(r.worker || '?')) + '</span>' +
          '<span class="badge" style="background:' + statusBg + ';color:' + statusColor + ';">• ' + esc(stateLabel(r.status)) + '</span>' +
        '</div>' +
        (r.output ? '<div translate="no" style="padding:8px;background:var(--surface-sunken);border-radius:var(--tile-radius);font-family:var(--font-mono);font-size:0.75rem;color:var(--text-secondary);white-space:pre-wrap;max-height:150px;overflow-y:auto;">' + esc(r.output.slice(0, 500)) + '</div>' : '') +
        (r.error ? '<div translate="no" style="padding:8px;background:var(--danger-subtle);border-radius:4px;font-size:0.75rem;color:var(--danger);margin-top:4px;">[!]  ' + esc(r.error) + '</div>' : '');
      listEl.insertBefore(card, listEl.firstChild);
    });

    // Show synthesized output for consult
    if (data.synthesized_output) {
      var synthCard = document.createElement('div');
      synthCard.className = 'task-result-card';
      synthCard.style.cssText = 'padding:12px;margin-bottom:8px;border:1px solid var(--accent-subtle);border-radius:6px;background:var(--accent-subtle);';
      synthCard.innerHTML =
        '<div style="font-weight:600;font-size:0.85rem;color:var(--accent-light);margin-bottom:6px;">' + icon('brain') + ' ' + esc(t('swarm.synthesized_answer')) + '</div>' +
        '<div translate="no" style="font-size:0.8rem;color:var(--text-secondary);white-space:pre-wrap;">' + esc(data.synthesized_output) + '</div>';
      listEl.insertBefore(synthCard, listEl.firstChild);
    }
  }

  // ══════════════════════════════════════════════════════
  // RESULTS DASHBOARD (Pattern-specific views)
  // ══════════════════════════════════════════════════════

  function loadResultsDashboard() {
    // Load recent completed tasks from API
    fetch('/api/swarm/tasks?pageSize=20')
      .then(function(r) {
        // A refused read is a failure, never "no completed tasks".
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      })
      .then(function(data) {
        var tasks = data.tasks || [];
        // Merge with in-memory results
        var allResults = completedResults.slice();
        tasks.forEach(function(task) {
          if (!allResults.find(function(r) { return r.task_id === task.id; })) {
            allResults.push(task);
          }
        });
        renderResultsDashboard(allResults, 'all');
      })
      .catch(function() {
        // What this page saw finish is still true; "none" would not be.
        if (completedResults.length) {
          renderResultsDashboard(completedResults, 'all');
        } else {
          var emptyEl = $('results-dashboard-empty');
          if (emptyEl) emptyEl.style.display = 'none';
          var container = $('results-dashboard-list');
          if (container) container.innerHTML = '<div style="text-align:center;padding:24px;color:var(--text-muted);">' + esc(t('common.request_failed')) + '</div>';
        }
      });
  }

  function filterResults(type) {
    // Update sub-tab buttons
    document.querySelectorAll('[data-result-tab]').forEach(function(btn) {
      btn.classList.toggle('active', btn.dataset.resultTab === type);
    });
    loadResultsDashboard();
    // Filter will be applied in renderResultsDashboard after loading
    setTimeout(function() {
      var cards = document.querySelectorAll('#results-dashboard-list .result-card');
      cards.forEach(function(c) {
        if (type === 'all') { c.style.display = ''; return; }
        c.style.display = (c.dataset.pattern === type) ? '' : 'none';
      });
    }, 100);
  }

  function renderResultsDashboard(results, filterType) {
    var container = $('results-dashboard-list');
    var emptyEl = $('results-dashboard-empty');
    if (!container) return;

    if (!results.length) {
      if (emptyEl) emptyEl.style.display = 'block';
      container.innerHTML = '';
      return;
    }
    if (emptyEl) emptyEl.style.display = 'none';

    container.innerHTML = results.map(function(r) {
      var pattern = r.type || r._pattern || 'dispatch';
      var status = r.status || 'unknown';
      var statusBadge = status === 'success' ? 'badge-success' : status === 'failed' ? 'badge-danger' : 'badge-warning';
      var patternLabel = {dispatch:t('swarm.pattern.dispatch_short'),broadcast:t('swarm.pattern.broadcast_short'),pipeline:t('swarm.pattern.pipeline_short'),fan_out:t('swarm.pattern.fan_out_short'),consult:t('swarm.pattern.consult_short'),conditional:t('swarm.pattern.conditional_short')}[pattern] || pattern;

      var html = '<div class="card result-card" data-pattern="' + esc(pattern) + '" data-task-id="' + esc(r.task_id || r.id) + '" style="margin-bottom:12px;cursor:pointer;">';
      html += '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">';
      html += '<div style="display:flex;align-items:center;gap:8px;">';
      html += '<span style="font-weight:600;font-size:0.85rem;">' + esc(patternLabel) + '</span>';
      html += '<span class="badge ' + statusBadge + '">' + esc(stateLabel(status)) + '</span>';
      html += '</div>';
      html += '<span style="font-size:0.75rem;color:var(--text-muted);">' + (r.duration_seconds ? r.duration_seconds.toFixed(1) + 's' : '') + '</span>';
      html += '</div>';

      // Pattern-specific rendering
      if (pattern === 'pipeline' && r.worker_results && r.worker_results.length) {
        // VAL-ORCH-002: Pipeline step view
        html += '<div style="display:flex;gap:4px;align-items:center;margin-bottom:8px;flex-wrap:wrap;">';
        r.worker_results.forEach(function(wr, idx) {
          var stepColor = wr.status === 'success' ? 'var(--success)' : 'var(--danger)';
          html += '<span style="padding:4px 8px;border-radius:var(--radius-xs);background:var(--tint-strong);font-size:0.75rem;">';
          html += '<span translate="no" style="color:' + stepColor + ';">' + esc(workerLabel(wr.worker)) + '</span>';
          html += '</span>';
          if (idx < r.worker_results.length - 1) html += '<span style="color:var(--text-muted);">-></span>';
        });
        html += '</div>';
      } else if (pattern === 'fan_out' && r.worker_results && r.worker_results.length) {
        // VAL-ORCH-021: Fan-out per-worker cards
        html += '<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:6px;margin-bottom:8px;">';
        r.worker_results.forEach(function(wr) {
          var wColor = wr.status === 'success' ? 'var(--success)' : 'var(--danger)';
          html += '<div style="padding:6px 8px;border-radius:var(--radius-xs);border:1px solid var(--card-hairline);font-size:0.75rem;">';
          html += '<span style="color:' + wColor + ';">•</span> <span translate="no">' + esc(workerLabel(wr.worker)) + '</span>';
          html += '</div>';
        });
        html += '</div>';
      } else if (pattern === 'consult') {
        // VAL-ORCH-024, VAL-ORCH-025: Consult comparison view
        var opinions = r.individual_opinions || r.worker_results || [];
        if (opinions.length) {
          html += '<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:6px;margin-bottom:8px;">';
          opinions.forEach(function(op) {
            html += '<div style="padding:6px 8px;border-radius:var(--radius-xs);border:1px solid var(--card-hairline);font-size:0.75rem;max-height:60px;overflow:hidden;">';
            html += '<div translate="no" style="font-weight:500;color:var(--accent);margin-bottom:2px;">' + esc(workerLabel(op.worker)) + '</div>';
            html += '<div translate="no" style="color:var(--text-tertiary);">' + esc((op.output || '').slice(0, 80)) + '</div>';
            html += '</div>';
          });
          html += '</div>';
        }
        if (r.synthesized_output) {
          html += '<div translate="no" style="padding:6px 8px;background:var(--accent-subtle);border-radius:var(--radius-xs);font-size:0.75rem;color:var(--accent-light);">';
          html += ' ' + esc(r.synthesized_output.slice(0, 120));
          html += '</div>';
        }
      } else if (pattern === 'conditional' && r.metadata && r.metadata.route_taken) {
        // VAL-ORCH-034: Conditional routing decision
        html += '<div style="font-size:0.8rem;color:var(--info);margin-bottom:4px;">' + esc(t('swarm.routed_to')) + '<strong translate="no">' + esc(workerLabel(r.metadata.route_taken)) + '</strong></div>';
      }

      // Aggregated output
      if (r.aggregated_output && pattern !== 'consult') {
        html += '<div translate="no" style="font-size:0.75rem;color:var(--text-tertiary);margin-top:4px;max-height:40px;overflow:hidden;">' + esc(r.aggregated_output.slice(0, 150)) + '</div>';
      }

      html += '</div>';
      return html;
    }).join('');
  }

  // ══════════════════════════════════════════════════════
  // WORKER REGISTRY (VAL-UI-006, VAL-UI-007, VAL-UI-008, VAL-UI-009)
  // ══════════════════════════════════════════════════════

  function addWorker() {
    var name = ($('add-name') || {}).value || '';
    var modelSel = $('add-model-select');
    var model = modelSel ? modelSel.value : '';
    var type = 'in-process';
    var role = ($('add-role') || {}).value || '';
    var specialty = ($('add-specialty') || {}).value || '';
    var expertiseStr = ($('add-expertise') || {}).value || '';
    var toolsStr = ($('add-tools') || {}).value || '';
    var systemPrompt = ($('add-system-prompt') || {}).value || '';

    if (!name.trim()) { showError(t('swarm.err_worker_name_required')); return; }
    if (!model) { showError(t('swarm.err_select_model')); return; }

    var picked = splitModelRef(model);
    var expertise = expertiseStr.split(',').map(function(s) { return s.trim(); }).filter(Boolean);
    var tools = toolsStr.split(',').map(function(s) { return s.trim(); }).filter(Boolean);

    var payload = {
      name: name.trim(),
      model: picked.model,
      provider: picked.provider,
      type: type,
      role: role,
      system_prompt: systemPrompt,
      capabilities: {
        role: role,
        expertise: expertise,
        tools: tools,
        model_specialty: specialty,
      },
    };

    fetch('/api/swarm/workers', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
      .then(function(r) {
        if (!r.ok) return r.json().then(function(d) { throw new Error(d.message || t('common.error')); });
        return r.json();
      })
      .then(function() {
        showToast(t('swarm.toast_worker_added', {name: name}), true);
        // Clear form fields
        ['add-name', 'add-expertise', 'add-tools', 'add-system-prompt'].forEach(function(id) {
          var el = $(id); if (el) el.value = '';
        });
        var roleEl = $('add-role'); if (roleEl) roleEl.value = '';
        var specEl = $('add-specialty'); if (specEl) specEl.value = '';
        // Refresh worker list without page reload
        refreshStatus();
      })
      .catch(function(err) { showError(err.message); });
  }

  async function removeWorker(name) {
    if (!(await window.kazmaConfirm({
      title: t('swarm.ui.remove_worker_title'),
      message: t('swarm.remove_worker_confirm', {name: name}),
      confirmText: t('swarm.ui.remove'),
      danger: true,
    }))) return;
    fetch('/api/swarm/workers/' + encodeURIComponent(name), { method: 'DELETE' })
      .then(function(r) {
        if (!r.ok) return r.json().then(function(d) { throw new Error(d.message || t('common.error')); });
        return r.json();
      })
      .then(function() {
        showToast(t('swarm.toast_worker_removed', {name: name}), true);
        var card = $('worker-card-' + name);
        if (card) card.remove();
        refreshStatus();
      })
      .catch(function(err) { showError(err.message); });
  }

  function startWorker(name) {
    fetch('/api/swarm/workers/' + encodeURIComponent(name) + '/start', { method: 'POST' })
      .then(function(r) { return r.json(); })
      .then(function(d) {
        if (d.status === 'ok') { showToast(t('swarm.toast_worker_started', {name: name}), true); refreshStatus(); }
        else showError(d.message || t('swarm.start_worker_failed'));
      })
      .catch(function() { showError(t('swarm.start_worker_failed')); });
  }

  function stopWorker(name) {
    fetch('/api/swarm/workers/' + encodeURIComponent(name) + '/stop', { method: 'POST' })
      .then(function(r) { return r.json(); })
      .then(function(d) {
        if (d.status === 'ok') { showToast(t('swarm.toast_worker_stopped', {name: name}), true); refreshStatus(); }
        else showError(d.message || t('swarm.stop_worker_failed'));
      })
      .catch(function() { showError(t('swarm.stop_worker_failed')); });
  }

  function editWorker(name) {
    // Find the worker card to read current values
    var card = $('worker-card-' + name);
    if (!card) return;
    // Extract current model and role from the card's data attributes / text
    var modelEl = card.querySelector('[data-model]');
    var roleBadge = card.querySelector('.badge.badge-accent');
    var currentModel = modelEl ? modelEl.getAttribute('data-model') : '';
    var currentProvider = modelEl ? (modelEl.getAttribute('data-provider') || '') : '';
    var currentRole = roleBadge ? roleBadge.textContent.trim() : '';

    // Populate the edit modal
    var nameInput = $('edit-worker-name');
    if (nameInput) nameInput.value = name;
    var roleSelect = $('edit-worker-role');
    if (roleSelect) roleSelect.value = currentRole;
    // Render the model dropdown with the current model pre-selected
    renderSwarmModelSelect('edit-worker-model', refFor(currentProvider, currentModel));

    // Show the modal
    var modal = $('edit-worker-modal');
    if (modal) modal.style.display = 'flex';
  }

  function closeEditWorker() {
    var modal = $('edit-worker-modal');
    if (modal) modal.style.display = 'none';
  }

  function saveEditWorker() {
    var name = ($('edit-worker-name') || {}).value || '';
    var role = ($('edit-worker-role') || {}).value || '';
    var modelSel = $('edit-worker-model');
    var model = modelSel ? modelSel.value : '';
    if (!name) { showError(t('swarm.err_worker_name_missing')); return; }
    if (!model) { showError(t('swarm.err_select_model')); return; }
    var picked = splitModelRef(model);

    var payload = { model: picked.model, provider: picked.provider };
    if (role) payload.role = role;

    fetch('/api/swarm/workers/' + encodeURIComponent(name), {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
      .then(function(r) {
        if (!r.ok) return r.json().then(function(d) { throw new Error(d.message || t('common.error')); });
        return r.json();
      })
      .then(function() {
        showToast(t('swarm.toast_worker_updated', {name: name}), true);
        closeEditWorker();
        refreshStatus();
      })
      .catch(function(err) { showError(err.message); });
  }

  function loadWorkerMetrics() {
    // VAL-UI-010: Per-worker metrics
    fetch('/api/swarm/workers/metrics/all')
      .then(function(r) { return r.json(); })
      .then(function(data) {
        var metrics = data.metrics || [];
        metrics.forEach(function(m) {
          var successEl = $('metric-success-' + m.worker);
          var latencyEl = $('metric-latency-' + m.worker);
          var costEl = $('metric-cost-' + m.worker);
          if (successEl) {
            var total = (m.tasks_completed || 0) + (m.tasks_failed || 0);
            var rate = total > 0 ? Math.round((m.tasks_completed / total) * 100) : 0;
            successEl.textContent = rate + '%';
          }
          if (latencyEl) latencyEl.textContent = m.avg_latency ? m.avg_latency.toFixed(1) + 's' : '—';
          if (costEl) costEl.textContent = m.total_cost ? '$' + m.total_cost.toFixed(4) : '—';
        });
      })
      .catch(function() {});
  }

  function applyRole(role) {
    // Every role starts on the one served default, its model and provider
    // read from the same reference.
    var start = splitModelRef(defaultModelRef());
    var presets = {
      orchestrator: start, observer: start, backend: start,
      frontend: start, researcher: start, reviewer: start,
    };
    var p = presets[role];
    if (!p) return;
    var m = $('add-model'); if (m) m.value = p.model;
    var pr = $('add-provider'); if (pr) pr.value = p.provider;
    var profile = $('add-profile'); if (profile) profile.value = '';
  }

  // ══════════════════════════════════════════════════════
  // TASK HISTORY (VAL-ORCH-053)
  // ══════════════════════════════════════════════════════

  function loadTaskHistory() {
    var typeFilter = ($('history-filter-type') || {}).value || '';
    var statusFilter = ($('history-filter-status') || {}).value || '';
    var searchQuery = ($('history-search') || {}).value || '';

    var url = '/api/swarm/tasks?page=' + historyPage + '&pageSize=' + historyPageSize;
    if (typeFilter) url += '&type=' + encodeURIComponent(typeFilter);
    if (statusFilter) url += '&status=' + encodeURIComponent(statusFilter);
    if (searchQuery) url += '&q=' + encodeURIComponent(searchQuery);

    fetch(url)
      .then(function(r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      })
      .then(function(data) {
        historyData = data.tasks || [];
        historyTotal = data.total || historyData.length;
        renderHistoryTable(historyData);
        updateHistoryPagination();
      })
      .catch(function() {
        // A failed read is not "No tasks found" (tests/test_empty_states_after_load.py).
        var tbody = $('history-table-body');
        if (tbody) tbody.innerHTML = '<tr><td colspan="7" style="padding:40px;text-align:center;color:var(--text-muted);">' + esc(t('common.request_failed')) + '</td></tr>';
      });
  }

  function filterHistory() {
    historyPage = 1;
    loadTaskHistory();
  }

  // The history as a CSV file, with the filters the page shows.
  function exportHistory() {
    var typeFilter = ($('history-filter-type') || {}).value || '';
    var statusFilter = ($('history-filter-status') || {}).value || '';
    var searchQuery = ($('history-search') || {}).value || '';
    var url = '/api/swarm/tasks/export?format=csv';
    if (typeFilter) url += '&type=' + encodeURIComponent(typeFilter);
    if (statusFilter) url += '&status=' + encodeURIComponent(statusFilter);
    if (searchQuery) url += '&q=' + encodeURIComponent(searchQuery);
    window.location.href = url;
  }

  function historyPrev() {
    if (historyPage > 1) { historyPage--; loadTaskHistory(); }
  }

  function historyNext() {
    var maxPage = Math.ceil(historyTotal / historyPageSize) || 1;
    if (historyPage < maxPage) { historyPage++; loadTaskHistory(); }
  }

  function updateHistoryPagination() {
    var maxPage = Math.ceil(historyTotal / historyPageSize) || 1;
    setText('history-count', window.kazmaCount('swarm.tasks_count_inline', historyTotal));
    setText('history-page-info', t('swarm.page_x_of_y', {x: historyPage, y: maxPage}));
    var prevBtn = $('history-prev'); if (prevBtn) prevBtn.disabled = historyPage <= 1;
    var nextBtn = $('history-next'); if (nextBtn) nextBtn.disabled = historyPage >= maxPage;
  }

  function renderHistoryTable(tasks) {
    var tbody = $('history-table-body');
    if (!tbody) return;
    if (!tasks.length) {
      tbody.innerHTML = '<tr><td colspan="7" style="padding:40px;text-align:center;color:var(--text-muted);">' + esc(t('swarm.no_tasks_found')) + '</td></tr>';
      return;
    }

    var patternIcons = {dispatch:'',broadcast:'',pipeline:'',fan_out:'',consult:'',conditional:''};
    tbody.innerHTML = tasks.map(function(task) {
      var icon = patternIcons[task.type] || '';
      var statusBadge = task.status === 'completed' ? 'badge-success' : (task.status === 'failed' || task.status === 'cancelled') ? 'badge-danger' : 'badge-warning';
      var prompt = (task.prompt || '').slice(0, 80);
      var workers = workerLabels(task.workers);
      var dur = task.duration_seconds ? task.duration_seconds.toFixed(1) + 's' : '—';
      var cost = task.total_cost ? '$' + task.total_cost.toFixed(4) : '—';

      return '<tr data-task-id="' + esc(task.id) + '" style="cursor:pointer;">' +
        '<td style="font-family:var(--font-mono);font-size:13px;color:var(--text-tertiary);">' + esc((task.id || '').slice(0, 16)) + '</td>' +
        '<td>' + icon + ' ' + esc(patternLabel(task.type)) + '</td>' +
        '<td translate="no" style="max-width:300px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + esc(prompt) + '</td>' +
        '<td translate="no" style="font-size:13px;">' + esc(workers) + '</td>' +
        '<td><span class="badge ' + statusBadge + '">' + esc(stateLabel(task.status)) + '</span></td>' +
        '<td style="text-align:end;font-family:var(--font-mono);font-size:13px;">' + dur + '</td>' +
        '<td style="text-align:end;font-family:var(--font-mono);font-size:13px;">' + cost + '</td>' +
      '</tr>';
    }).join('');
  }

  // ══════════════════════════════════════════════════════
  // TASK DETAIL VIEW
  // ══════════════════════════════════════════════════════

  var _taskDetailPrevActive = null;

  function viewTaskDetail(taskId) {
    var modal = $('task-detail-modal');
    var titleEl = $('task-detail-title');
    var bodyEl = $('task-detail-body');
    if (!modal || !bodyEl) return;

    _taskDetailPrevActive = document.activeElement;
    if (typeof document !== 'undefined' && document.documentElement) {
      document.documentElement.dataset.overlayOpen = '1';
    }

    if (titleEl) titleEl.textContent = t('swarm.task_title_prefix') + taskId.slice(0, 20) + '…';
    bodyEl.innerHTML = '<div style="text-align:center;padding:24px;color:var(--text-muted);">' + esc(t('common.loading')) + '</div>';
    modal.style.display = 'flex';

    var closeBtn = modal.querySelector('.modal-close');
    if (closeBtn) closeBtn.focus();

    fetch('/api/swarm/tasks/' + encodeURIComponent(taskId))
      .then(function(r) { return r.json(); })
      .then(function(data) {
        var task = data.task;
        if (!task) { bodyEl.innerHTML = '<div style="padding:24px;color:var(--text-muted);">' + esc(t('swarm.task_not_found')) + '</div>'; return; }
        bodyEl.innerHTML = renderTaskDetailHTML(task);
      })
      .catch(function(err) {
        bodyEl.innerHTML = '<div style="padding:24px;color:var(--danger);">' + esc(t('swarm.error_loading_task') + err.message) + '</div>';
      });
  }

  function closeTaskDetail(event) {
    if (event && event.target !== event.currentTarget) return;
    var modal = $('task-detail-modal');
    if (modal) modal.style.display = 'none';
    if (typeof document !== 'undefined' && document.documentElement) {
      delete document.documentElement.dataset.overlayOpen;
    }
    if (_taskDetailPrevActive && typeof _taskDetailPrevActive.focus === 'function') {
      try { _taskDetailPrevActive.focus(); } catch (e) {}
      _taskDetailPrevActive = null;
    }
  }

  function renderTaskDetailHTML(task) {
    var html = '';
    // Header info
    html += '<div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-bottom:16px;">';
    html += '<div><strong>' + esc(t('swarm.detail_type')) + '</strong> ' + esc(patternLabel(task.type)) + '</div>';
    html += '<div><strong>' + esc(t('swarm.detail_status')) + '</strong> <span class="badge">' + esc(stateLabel(task.status)) + '</span></div>';
    html += '<div><strong>' + esc(t('swarm.detail_workers')) + '</strong> <span translate="no">' + esc(workerLabels(task.workers)) + '</span></div>';
    html += '<div><strong>' + esc(t('swarm.detail_duration')) + '</strong> ' + (task.duration_seconds ? task.duration_seconds.toFixed(2) + 's' : '—') + '</div>';
    html += '<div style="grid-column:1/-1;"><strong>' + esc(t('swarm.detail_prompt')) + '</strong> <span translate="no">' + esc(task.prompt) + '</span></div>';
    if (task.context) html += '<div style="grid-column:1/-1;"><strong>' + esc(t('swarm.detail_context')) + '</strong> <span translate="no">' + esc(task.context) + '</span></div>';
    html += '</div>';

    // Unified Routing Diagnostics UI
    var diagnostics = task.metadata && task.metadata.routing_diagnostics;
    if (diagnostics) {
      html += '<h4 style="margin-top:16px;margin-bottom:8px;display:flex;align-items:center;gap:6px;">' + esc(t('swarm.routing_diagnostics')) + '</h4>';
      html += '<div style="border:1px solid var(--card-hairline);border-radius:var(--tile-radius);padding:12px;margin-bottom:16px;">';

      html += '<div style="display:flex;gap:8px;margin-bottom:12px;flex-wrap:wrap;">';
      var strategy = diagnostics.strategy_used || 'keyword';
      var stratBadge = strategy === 'semantic' ? 'badge-accent' : 'badge-warning';
      html += '<span class="badge ' + stratBadge + '" style="text-transform:capitalize;">' + esc(t('swarm.strategy')) + esc(strategy) + '</span>';

      if (diagnostics.dialect_detected) {
        var dialectName = diagnostics.dialect_detected === 'msa' ? t('swarm.dialect_msa') : t('swarm.dialect_khaleeji');
        var dialectConf = diagnostics.dialect_confidence ? (diagnostics.dialect_confidence * 100).toFixed(0) + '%' : '100%';
        html += '<span class="badge badge-success">' + esc(t('swarm.arabic_dialect')) + esc(dialectName) + ' (' + dialectConf + ')</span>';
      }
      html += '</div>';

      html += '<div style="overflow-x:auto;">';
      html += '<table style="width:100%;border-collapse:collapse;font-size:0.8rem;text-align:start;">';
      html += '<thead>';
      html += '<tr style="border-bottom:2px solid var(--border);">';
      html += '<th style="padding:6px 8px;color:var(--text-secondary);font-weight:600;">' + esc(t('swarm.diag_worker')) + '</th>';
      html += '<th style="padding:6px 8px;color:var(--text-secondary);font-weight:600;">' + esc(t('swarm.diag_routed')) + '</th>';
      if (strategy === 'semantic') {
        html += '<th style="padding:6px 8px;color:var(--text-secondary);font-weight:600;">' + esc(t('swarm.diag_similarity')) + '</th>';
      } else {
        html += '<th style="padding:6px 8px;color:var(--text-secondary);font-weight:600;">' + esc(t('swarm.diag_overlap')) + '</th>';
      }
      html += '<th style="padding:6px 8px;color:var(--text-secondary);font-weight:600;">' + esc(t('swarm.diag_boost')) + '</th>';
      html += '<th style="padding:6px 8px;color:var(--text-secondary);font-weight:600;">' + esc(t('swarm.diag_score')) + '</th>';
      html += '</tr>';
      html += '</thead>';
      html += '<tbody>';
      
      var scores = diagnostics.scores || {};
      var sortedWorkers = Object.keys(scores).sort(function(a, b) {
        return (scores[b].final_score || 0) - (scores[a].final_score || 0);
      });
      var routedWorkers = task.metadata.routed_workers || [];

      sortedWorkers.forEach(function(wName) {
        var scoreInfo = scores[wName] || {};
        var isRouted = routedWorkers.indexOf(wName) !== -1;
        var rowBg = isRouted ? 'var(--accent-subtle)' : 'transparent';
        html += '<tr style="border-bottom:1px solid var(--border-subtle);background:' + rowBg + ';">';
        html += '<td translate="no" style="padding:8px;font-weight:500;">' + esc(wName) + '</td>';
        
        if (isRouted) {
          html += '<td style="padding:8px;"><span class="badge badge-accent" style="font-weight:600;font-size:0.7rem;padding:2px 6px;">' + esc(t('swarm.diag_yes')) + '</span></td>';
        } else {
          html += '<td style="padding:8px;color:var(--text-muted);font-size:0.75rem;">—</td>';
        }

        if (strategy === 'semantic') {
          var semSim = scoreInfo.semantic_similarity || 0.0;
          var semSimPct = Math.min(100, Math.max(0, (semSim * 100))).toFixed(0) + '%';
          html += '<td style="padding:8px;vertical-align:middle;">';
          html += '<div style="display:flex;align-items:center;gap:8px;">';
          html += '<div style="flex:1;background:var(--border);height:6px;border-radius:3px;overflow:hidden;min-width:60px;">';
          html += '<div style="background:var(--accent);width:' + semSimPct + ';height:100%;"></div>';
          html += '</div>';
          html += '<span style="font-family:var(--font-mono);font-size:0.75rem;">' + semSim.toFixed(3) + '</span>';
          html += '</div>';
          html += '</td>';
        } else {
          var kwOverlap = scoreInfo.keyword_overlap || 0;
          html += '<td style="padding:8px;"><span class="badge badge-secondary" style="font-family:var(--font-mono);font-size:0.75rem;padding:2px 6px;">' + kwOverlap + ' ' + esc(t('swarm.tokens_word')) + '</span></td>';
        }

        var dBoost = scoreInfo.dialect_boost || 0;
        if (dBoost > 0) {
          html += '<td style="padding:8px;"><span class="badge badge-success" style="font-size:0.7rem;font-weight:600;padding:2px 6px;">' + esc(t('swarm.boost_label', {boost: dBoost})) + '</span></td>';
        } else {
          html += '<td style="padding:8px;color:var(--text-muted);font-size:0.75rem;">0</td>';
        }

        var fScore = typeof scoreInfo.final_score === 'number' ? scoreInfo.final_score.toFixed(1) : (scoreInfo.final_score || '0');
        html += '<td style="padding:8px;font-family:var(--font-mono);font-weight:600;">' + esc(fScore) + '</td>';
        html += '</tr>';
      });

      html += '</tbody>';
      html += '</table>';
      html += '</div>';
      html += '</div>';
    }

    // Worker Results
    var results = task.worker_results || [];
    if (results.length) {
      html += '<h4 style="margin-bottom:8px;">' + esc(t('swarm.worker_results')) + '</h4>';
      html += '<div style="display:flex;flex-direction:column;gap:8px;margin-bottom:16px;">';
      results.forEach(function(wr, idx) {
        var statusColor = wr.status === 'success' ? 'var(--success)' : 'var(--danger)';
        html += '<div style="padding:10px;border:1px solid var(--border-subtle);border-radius:var(--radius);">';
        html += '<div style="display:flex;justify-content:space-between;margin-bottom:4px;">';
        html += '<span style="font-weight:500;">' + esc(t('swarm.step_n', {n: (idx + 1)})) + ': <span translate="no">' + esc(workerLabel(wr.worker)) + '</span></span>';
        html += '<span style="color:' + statusColor + ';">• ' + esc(stateLabel(wr.status)) + '</span>';
        html += '</div>';
        if (wr.output) html += '<div translate="no" style="font-family:var(--font-mono);font-size:0.75rem;color:var(--text-secondary);white-space:pre-wrap;max-height:200px;overflow-y:auto;background:var(--surface-sunken);padding:8px;border-radius:var(--tile-radius);">' + esc(wr.output) + '</div>';
        if (wr.error) html += '<div translate="no" style="color:var(--danger);font-size:0.8rem;margin-top:4px;">[!]  ' + esc(wr.error) + '</div>';
        // Handoffs
        if (wr.handoffs && wr.handoffs.length) {
          html += '<div style="margin-top:6px;font-size:0.8rem;color:var(--info);">' + esc(t('swarm.handoff')) + wr.handoffs.map(function(h) { return esc(h.from_worker) + ' -> ' + esc(h.to_worker); }).join(', ') + '</div>';
        }
        html += '</div>';
      });
      html += '</div>';
    }

    // Consult opinions (VAL-ORCH-024, VAL-ORCH-025)
    var opinions = task.individual_opinions || [];
    if (opinions.length) {
      html += '<h4 style="margin-bottom:8px;">' + esc(t('swarm.individual_opinions')) + '</h4>';
      html += '<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:8px;margin-bottom:16px;">';
      opinions.forEach(function(op) {
        html += '<div style="padding:10px;border:1px solid var(--border-subtle);border-radius:var(--radius);">';
        html += '<div translate="no" style="font-weight:500;color:var(--accent);margin-bottom:4px;">' + esc(workerLabel(op.worker)) + '</div>';
        html += '<div translate="no" style="font-size:0.8rem;color:var(--text-secondary);white-space:pre-wrap;max-height:200px;overflow-y:auto;">' + esc(op.output || '') + '</div>';
        html += '</div>';
      });
      html += '</div>';
    }

    // Synthesized output
    if (task.synthesized_output) {
      html += '<h4 style="margin-bottom:8px;">' + icon('brain') + ' ' + esc(t('swarm.synthesized_answer')) + '</h4>';
      html += '<div translate="no" style="padding:12px;background:var(--accent-subtle);border:1px solid var(--accent-subtle);border-radius:var(--radius);color:var(--accent-light);white-space:pre-wrap;">' + esc(task.synthesized_output) + '</div>';
    }

    // Aggregated output
    if (task.aggregated_output && !task.synthesized_output) {
      html += '<h4 style="margin-bottom:8px;">' + icon('bar-chart') + ' ' + esc(t('swarm.aggregated_output')) + '</h4>';
      html += '<div translate="no" style="padding:12px;border:1px solid var(--card-hairline);border-radius:var(--tile-radius);white-space:pre-wrap;">' + esc(task.aggregated_output) + '</div>';
    }

    // Metadata
    if (task.metadata && Object.keys(task.metadata).length) {
      html += '<h4 style="margin-top:16px;margin-bottom:8px;">' + icon('clipboard') + ' ' + esc(t('swarm.metadata')) + '</h4>';
      html += '<pre translate="no" style="font-family:var(--font-mono);font-size:0.75rem;padding:8px;background:var(--surface-sunken);border-radius:var(--tile-radius);overflow-x:auto;">' + esc(JSON.stringify(task.metadata, null, 2)) + '</pre>';
    }

    // Action buttons (cancel for running, retry for failed/timeout/cancelled)
    html += '<div style="display:flex;gap:8px;margin-top:16px;padding-top:16px;border-top:1px solid var(--border-subtle);">';
    if (task.status === 'running' || task.status === 'pending' || task.status === 'paused') {
      html += '<button class="btn btn-danger" data-action="cancel" data-task-id="' + esc(task.id || task.task_id || '') + '" onclick="event.stopPropagation()">' + icon('ban') + ' ' + esc(t('swarm.cancel_task')) + '</button>';
    }
    if (task.status === 'failed' || task.status === 'timeout' || task.status === 'cancelled' || task.status === 'error') {
      html += '<button class="btn btn-primary" data-action="retry" data-task-id="' + esc(task.id || task.task_id || '') + '" onclick="event.stopPropagation()">' + icon('refresh') + ' ' + esc(t('swarm.retry_task')) + '</button>';
    }
    html += '</div>';

    return html;
  }

  // ══════════════════════════════════════════════════════
  // LOGS VIEWER
  // ══════════════════════════════════════════════════════

  function viewLogs(workerName) {
    var modal = $('logs-modal');
    var titleEl = $('logs-worker-name');
    var contentEl = $('logs-content');
    if (!modal) return;
    if (titleEl) titleEl.textContent = t('swarm.logs_title', {name: workerName});
    if (contentEl) contentEl.innerHTML = '<div style="text-align:center;padding:20px;color:var(--text-muted);">' + esc(t('swarm.loading_logs')) + '</div>';
    modal.style.display = 'flex';

    fetch('/api/swarm/workers/' + encodeURIComponent(workerName) + '/logs')
      .then(function(r) {
        // A refused read is a failure, never "No logs yet".
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      })
      .then(function(data) {
        if (!contentEl) return;
        var lines = data.logs || [];
        contentEl.innerHTML = lines.length
          ? lines.map(function(l) { return '<div translate="no" style="font-family:var(--font-mono);font-size:0.75rem;padding:2px 0;border-bottom:1px solid var(--border-subtle);">' + esc(String(l)) + '</div>'; }).join('')
          : '<div style="text-align:center;padding:40px;color:var(--text-muted);">' + esc(t('swarm.no_logs_yet')) + '</div>';
      })
      .catch(function() {
        if (contentEl) contentEl.innerHTML = '<div style="text-align:center;padding:40px;color:var(--text-muted);">' + esc(t('swarm.failed_to_load_logs')) + '</div>';
      });
  }

  function closeLogs(event) {
    if (event && event.target !== event.currentTarget) return;
    var modal = $('logs-modal');
    if (modal) modal.style.display = 'none';
  }

  // ══════════════════════════════════════════════════════
  // LIFECYCLE
  // ══════════════════════════════════════════════════════

  function swarmAction(action) {
    fetch('/api/swarm/' + action, { method: 'POST' })
      .then(function(r) { return r.json(); })
      .then(function(data) {
        showToast(data.message || t('swarm.done'), data.status === 'ok' || data.status === 'warning');
        refreshStatus();
      })
      .catch(function(err) { showError(err.message); });
  }

  function applySavedProfile(target, profileName) {
    var scope = profileName === undefined ? 'add' : String(target || '').trim();
    var selectedName = profileName === undefined ? target : profileName;
    if (scope !== 'add' && scope !== 'spawn') scope = 'add';

    var modelInput = $(scope + '-model');
    var providerSelect = $(scope + '-provider');
    if (!modelInput || !providerSelect) return;

    var cleanName = String(selectedName || '').trim();
    if (!cleanName) {
      var fallback = splitModelRef(defaultModelRef());
      var fallbackModel = fallback.model;
      var fallbackProvider = fallback.provider;
      modelInput.value = fallbackModel;
      ensureProviderOption(providerSelect, fallbackProvider);
      providerSelect.value = fallbackProvider;
      return;
    }

    var profile = findProfileByName(cleanName);
    if (!profile) return;

    var profileModel = String(profile.model || '').trim();
    var profileProvider = String(profile.provider || '').trim();
    if (profileModel) modelInput.value = profileModel;
    if (profileProvider) {
      ensureProviderOption(providerSelect, profileProvider);
      providerSelect.value = profileProvider;
    }
  }

  // ══════════════════════════════════════════════════════
  // ACTIVE TASKS (live in-flight task tracking)
  // ══════════════════════════════════════════════════════

  function loadActiveTasks() {
    fetch('/api/swarm/tasks/active')
      .then(function(r) { return r.ok ? r.json() : null; })
      .then(function(data) {
        if (!data) return;
        var container = $('active-tasks-list');
        var emptyEl = $('active-tasks-empty');
        if (!container) return;
        var tasks = data.tasks || [];
        if (emptyEl) emptyEl.style.display = tasks.length ? 'none' : 'block';
        // Remove cards for tasks no longer active
        var activeIds = tasks.map(function(task) { return task.id; });
        container.querySelectorAll('[id^="active-task-"]').forEach(function(el) {
          var tid = el.id.replace('active-task-', '');
          if (activeIds.indexOf(tid) === -1) {
            // Guard: Do not prune if it is an optimistic pending card or currently SSE-streaming
            if (tid.indexOf('pending-') === 0 || activeTasks[tid]) {
              return;
            }
            el.remove();
          }
        });
        // Add/update cards for active tasks
        tasks.forEach(function(task) {
          var cardId = 'active-task-' + task.id;
          var existing = $(cardId);
          if (existing) {
            // Update status text
            var statusEl = existing.querySelector('.active-task-status');
            if (statusEl) {
              statusEl.textContent = task.status ? stateLabel(task.status) : t('swarm.running_lower');
              statusEl.className = activeStatusClass(task.status);
            }
          } else {
            var card = document.createElement('div');
            card.className = 'card';
            card.id = cardId;
            card.style.cssText = 'margin-bottom:12px;padding:16px;';
            var workers = (task.workers || []).join(', ') || t('swarm.all_workers');
            card.innerHTML =
              '<div style="display:flex;justify-content:space-between;align-items:center;">' +
                '<div>' +
                  '<strong>' + esc((task.prompt || task.id).substring(0, 60)) + '</strong>' +
                  '<div style="font-size:0.8rem;color:var(--text-muted);margin-top:4px;">' +
                    esc(t('swarm.workers_label_inline')) + esc(workers) + esc(t('swarm.type_inline')) + esc(patternLabel(task.type || 'dispatch')) +
                  '</div>' +
                '</div>' +
                '<span class="' + esc(activeStatusClass(task.status)) + '">' +
                  esc(task.status ? stateLabel(task.status) : t('swarm.running_lower')) +
                '</span>' +
              '</div>';
            container.appendChild(card);
          }
          // Rehydrate SSE stream for tasks discovered after page refresh.
          // If this task has no active SSE connection, attach one so the
          // user sees live events (worker_progress, tool calls, etc.).
          if (!activeTasks[task.id]) {
            connectSSE(task.id, {
              task: task.prompt || '',
              workers: task.workers || [],
              pattern: task.type || 'dispatch',
              status: task.status || 'running'
            });
          }
        });
      })
      .catch(function() { /* tab may not be visible */ });
  }

  // ══════════════════════════════════════════════════════
  // OUTPUT ROUTING (Phase 5)
  // ══════════════════════════════════════════════════════

  function loadOutputTarget() {
    fetch('/api/swarm/output-target')
      .then(function(r) { return r.ok ? r.json() : null; })
      .then(function(data) {
        if (!data || !data.output_target) return;
        var target = data.output_target;
        var cb = $('output-routing-enabled');
        var id = $('output-routing-chat-id');
        var st = $('output-routing-status');
        if (cb) cb.checked = !!target.enabled;
        if (id) id.value = target.chat_id != null ? String(target.chat_id) : '';
        var bt = $('output-routing-bot-token');
        if (bt) bt.value = target.bot_token || '';
        if (st) {
          if (target.chat_id != null && target.enabled) {
            var mode = target.bot_token ? window.t('swarm.routing_swarm_bot') : window.t('swarm.routing_gateway');
            st.textContent = window.t('swarm.routing_active', {id: target.chat_id, mode: mode});
            st.style.color = 'var(--success)';
          } else if (target.chat_id != null) {
            st.textContent = window.t('swarm.routing_disabled');
            st.style.color = 'var(--text-muted)';
          } else {
            st.textContent = '';
          }
        }
      })
      .catch(function() { /* card may not be present */ });
  }

  function saveOutputTarget() {
    var cb = $('output-routing-enabled');
    var id = $('output-routing-chat-id');
    var bt = $('output-routing-bot-token');
    var st = $('output-routing-status');
    var enabled = cb ? cb.checked : false;
    var chatId = id ? id.value.trim() : '';
    var botToken = bt ? bt.value.trim() : '';
    if (enabled && !chatId) {
      showError(t('swarm.err_chat_id'));
      return;
    }
    var payload;
    if (!chatId) {
      payload = { clear: true };
    } else {
      // Send chat_id as a string to avoid Number precision loss on large
      // Telegram supergroup IDs (>2^53). The server parses it via int().
      payload = { platform: 'telegram', chat_id: chatId, enabled: enabled };
      if (botToken) payload.bot_token = botToken;
    }
    fetch('/api/swarm/output-target', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
      .then(function(r) { return r.json(); })
      .then(function(data) {
        if (data.status === 'ok') {
          showToast(t('swarm.routing_saved'), true);
          loadOutputTarget();
        } else {
          showError(data.message || t('swarm.routing_save_failed'));
        }
      })
      .catch(function() { showError(t('swarm.network_saving_routing')); });
  }

  function clearOutputTarget() {
    var cb = $('output-routing-enabled');
    var id = $('output-routing-chat-id');
    var bt = $('output-routing-bot-token');
    var st = $('output-routing-status');
    fetch('/api/swarm/output-target', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ clear: true }),
    })
      .then(function(r) { return r.json(); })
      .then(function() {
        if (cb) cb.checked = false;
        if (id) id.value = '';
        if (bt) bt.value = '';
        if (st) st.textContent = '';
        showToast(t('swarm.routing_cleared'), true);
      })
      .catch(function() { showError(t('swarm.network_clearing_routing')); });
  }

  // ══════════════════════════════════════════════════════
  // OPTION A: VISUAL PIPELINE EDITOR BEHAVIORS
  // ══════════════════════════════════════════════════════

  var pipelineStages = [];
  var pipelineSSE = null;
  var pipelineInterval = null;
  var pipelineTimerSec = 0;
  var pipelineActiveTaskId = null;
  var dragSourceIndex = null;

  function initVisualPipeline() {
    if (pipelineStages.length === 0) {
      loadPipelineExample();
    } else {
      renderPipelineStages();
      updatePipelineDiagram();
    }
  }

  function loadPipelineExample() {
    function useFallback() {
      pipelineStages = [
        { id: 1, worker: "ResearchWorker", hitl: false, timeout: 300 },
        { id: 2, worker: "ReviewWorker", hitl: true, timeout: 300 },
        { id: 3, worker: "SynthesizeWorker", hitl: false, timeout: 300 }
      ];
      
      if (window.KAZMA_WORKERS && window.KAZMA_WORKERS.length) {
        var availableNames = window.KAZMA_WORKERS.map(function(w) { return w.name; });
        pipelineStages.forEach(function(stage, idx) {
          if (availableNames.indexOf(stage.worker) === -1) {
            stage.worker = availableNames[idx % availableNames.length];
          }
        });
      }
      renderPipelineStages();
      updatePipelineDiagram();
    }

    var promptEl = $('pipeline-prompt');
    if (promptEl) {
      promptEl.value = window.t ? window.t('swarm.example_prompt') : "Compile and analyze market reports, review for policy guidelines, and draft executive summary.";
    }

    fetch('/api/pipelines/scaffold')
      .then(function(res) {
        if (!res.ok) throw new Error('Status ' + res.status);
        return res.json();
      })
      .then(function(data) {
        if (data && data.nodes && data.nodes.length) {
          pipelineStages = data.nodes.map(function(node, idx) {
            return {
              id: node.id || (idx + 1),
              worker: node.worker_name || "auto",
              hitl: idx === 1,
              timeout: 300
            };
          });
          if (window.KAZMA_WORKERS && window.KAZMA_WORKERS.length) {
            var availableNames = window.KAZMA_WORKERS.map(function(w) { return w.name; });
            pipelineStages.forEach(function(stage, idx) {
              if (stage.worker !== "auto" && availableNames.indexOf(stage.worker) === -1) {
                stage.worker = availableNames[idx % availableNames.length];
              }
            });
          }
          renderPipelineStages();
          updatePipelineDiagram();
        } else {
          useFallback();
        }
      })
      .catch(function(err) {
        console.warn("Failed to load pipeline scaffold, using static fallback:", err);
        useFallback();
      });
  }

  function validateCurrentPipeline() {
    var panel = $('pipeline-validation-status');
    if (!panel) return;

    if (pipelineStages.length === 0) {
      panel.style.display = 'none';
      panel.innerHTML = '';
      return;
    }

    var nodes = pipelineStages.map(function(stage, index) {
      return {
        id: "Step" + (index + 1),
        worker_name: stage.worker || "auto",
        task_description: "Step " + (index + 1) + " of pipeline sequence.",
        dependencies: index > 0 ? ["Step" + index] : []
      };
    });

    fetch('/api/pipelines/validate', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json'
      },
      body: JSON.stringify({ nodes: nodes })
    })
    .then(function(res) {
      return res.json().then(function(data) {
        return { ok: res.ok, data: data };
      });
    })
    .then(function(result) {
      var valid = result.ok && result.data && result.data.valid;
      var errors = (result.data && result.data.errors) || [];
      panel.style.display = 'block';
      panel.innerHTML = 
        '<div style="padding: 10px 14px; border-radius: var(--radius); border: 1px solid ' + (valid ? 'var(--success)' : 'var(--danger)') + '; background: ' + (valid ? 'var(--success-subtle)' : 'var(--danger-subtle)') + '; box-shadow: 0 0 12px ' + (valid ? 'var(--success-subtle)' : 'var(--danger-subtle)') + '; transition: all 0.3s ease;">' +
          '<div style="display: flex; align-items: center; gap: 8px; font-weight: 600; font-size: 0.8rem; color: ' + (valid ? 'var(--success)' : 'var(--danger)') + ';">' +
            '<span>' + icon(valid ? 'check-circle' : 'x') + ' ' + esc(valid ? t('swarm.pipeline_verified') : t('swarm.validation_issues')) + '</span>' +
          '</div>' +
          (errors.length > 0 ? 
            '<ul style="margin: 6px 0 0 0; padding-inline-start: 18px; font-size: 0.75rem; color: var(--text-secondary); line-height: 1.4;">' +
              errors.map(function(err) { return '<li translate="no">' + esc(err) + '</li>'; }).join('') +
            '</ul>' : 
            '<div style="margin-top: 4px; font-size: 0.75rem; color: var(--text-secondary);">' + esc(t('swarm.verified_desc')) + '</div>'
          ) +
        '</div>';
    })
    .catch(function(err) {
      console.warn("Validation request failed:", err);
      panel.style.display = 'block';
      panel.innerHTML = 
        '<div style="padding: 10px 14px; border-radius: var(--radius); border: 1px solid var(--danger); background: var(--danger-subtle);">' +
          '<div style="font-weight: 600; font-size: 0.8rem; color: var(--danger);">' + icon('alert') + ' ' + esc(t('swarm.validation_api_error')) + '</div>' +
          '<div translate="no" style="margin-top: 4px; font-size: 0.75rem; color: var(--text-secondary);">' + esc(err.message || err) + '</div>' +
        '</div>';
    });
  }

  function renderPipelineStages() {
    var container = $('pipeline-steps-container');
    if (!container) return;
    container.innerHTML = '';
    
    if (pipelineStages.length === 0) {
      container.innerHTML = '<div style="text-align:center;padding:24px;color:var(--text-muted);font-size:0.8rem;">' + esc(t('swarm.no_steps_added')) + '</div>';
      return;
    }
    
    pipelineStages.forEach(function(stage, index) {
      var card = document.createElement('div');
      card.className = 'pipeline-stage-card';
      card.setAttribute('draggable', 'true');
      card.dataset.index = index;
      
      card.style.cssText = 'display:flex;align-items:center;gap:10px;padding:8px 12px;background:var(--surface-card);border:1px solid var(--card-hairline);border-radius:var(--tile-radius);margin-bottom:8px;cursor:grab;transition:all 0.2s ease;position:relative;user-select:none;';
      
      card.onmouseenter = function() { 
        card.style.background = 'var(--tint-strong)'; 
        card.style.borderColor = 'var(--accent)'; 
      };
      card.onmouseleave = function() { 
        card.style.background = 'var(--surface-card)'; 
        card.style.borderColor = 'var(--card-hairline)'; 
      };
      
      card.addEventListener('dragstart', handleDragStart);
      card.addEventListener('dragover', handleDragOver);
      card.addEventListener('dragenter', handleDragEnter);
      card.addEventListener('dragleave', handleDragLeave);
      card.addEventListener('drop', handleDrop);
      card.addEventListener('dragend', handleDragEnd);

      var dragHandle = document.createElement('div');
      dragHandle.innerHTML = '';
      dragHandle.style.cssText = 'color:var(--text-muted);cursor:grab;font-size:0.9rem;padding-inline-end:4px;';
      card.appendChild(dragHandle);

      var stepBadge = document.createElement('span');
      stepBadge.textContent = t('swarm.step_n', {n: (index + 1)});
      stepBadge.className = 'badge badge-secondary';
      stepBadge.style.cssText = 'font-size:0.7rem;font-weight:600;min-width:45px;text-align:center;';
      card.appendChild(stepBadge);

      var workerSelect = document.createElement('select');
      workerSelect.className = 'form-select';
      workerSelect.style.cssText = 'flex:1;height:32px;font-size:13px;padding:2px 6px;min-width:110px;';
      
      if (window.KAZMA_WORKERS && window.KAZMA_WORKERS.length) {
        window.KAZMA_WORKERS.forEach(function(w) {
          var opt = document.createElement('option');
          opt.value = w.name;
          opt.textContent = workerLabel(w.name);
          if (w.name === stage.worker) opt.selected = true;
          workerSelect.appendChild(opt);
        });
      } else {
        var opt = document.createElement('option');
        opt.value = stage.worker;
        opt.textContent = workerLabel(stage.worker);
        opt.selected = true;
        workerSelect.appendChild(opt);
      }
      
      workerSelect.onchange = function() {
        stage.worker = workerSelect.value;
        updatePipelineDiagram();
      };
      card.appendChild(workerSelect);

      var hitlLabel = document.createElement('label');
      hitlLabel.style.cssText = 'display:flex;align-items:center;gap:4px;font-size:0.75rem;color:var(--text-secondary);cursor:pointer;margin-bottom:0;';
      
      var hitlCheck = document.createElement('input');
      hitlCheck.type = 'checkbox';
      hitlCheck.checked = stage.hitl;
      hitlCheck.style.cssText = 'accent-color:var(--accent);';
      hitlCheck.onchange = function() {
        stage.hitl = hitlCheck.checked;
        updatePipelineDiagram();
      };
      hitlLabel.appendChild(hitlCheck);
      hitlLabel.appendChild(document.createTextNode(' HITL'));
      card.appendChild(hitlLabel);

      var timeoutInput = document.createElement('input');
      timeoutInput.type = 'number';
      timeoutInput.placeholder = t('swarm.timeout_placeholder');
      timeoutInput.value = stage.timeout || 300;
      timeoutInput.className = 'form-input';
      timeoutInput.style.cssText = 'width:64px;height:32px;font-size:13px;padding:2px 6px;text-align:center;';
      timeoutInput.onchange = function() {
        stage.timeout = parseInt(timeoutInput.value, 10) || 300;
      };
      card.appendChild(timeoutInput);

      var reorderGroup = document.createElement('div');
      reorderGroup.style.cssText = 'display:flex;gap:2px;';

      var btnUp = document.createElement('button');
      btnUp.className = 'btn btn-xs btn-secondary';
      btnUp.innerHTML = icon('chevron-up');
      btnUp.disabled = (index === 0);
      btnUp.onclick = function(e) {
        e.stopPropagation();
        movePipelineStage(index, index - 1);
      };
      reorderGroup.appendChild(btnUp);

      var btnDown = document.createElement('button');
      btnDown.className = 'btn btn-xs btn-secondary';
      btnDown.innerHTML = icon('chevron-down');
      btnDown.disabled = (index === pipelineStages.length - 1);
      btnDown.onclick = function(e) {
        e.stopPropagation();
        movePipelineStage(index, index + 1);
      };
      reorderGroup.appendChild(btnDown);
      card.appendChild(reorderGroup);

      var btnDelete = document.createElement('button');
      btnDelete.className = 'btn btn-xs btn-danger';
      btnDelete.innerHTML = icon('x');
      btnDelete.setAttribute('aria-label', t('common.remove'));
      btnDelete.title = t('common.remove');
      btnDelete.onclick = function(e) {
        e.stopPropagation();
        removePipelineStage(index);
      };
      card.appendChild(btnDelete);

      container.appendChild(card);
    });
    validateCurrentPipeline();
  }

  function handleDragStart(e) {
    dragSourceIndex = parseInt(this.dataset.index, 10);
    this.style.opacity = '0.4';
    e.dataTransfer.effectAllowed = 'move';
    e.dataTransfer.setData('text/plain', dragSourceIndex);
  }

  function handleDragOver(e) {
    if (e.preventDefault) {
      e.preventDefault();
    }
    e.dataTransfer.dropEffect = 'move';
    return false;
  }

  function handleDragEnter(e) {
    this.style.border = '1px dashed var(--accent)';
    this.style.background = 'var(--accent-subtle)';
  }

  function handleDragLeave(e) {
    this.style.border = '1px solid var(--card-hairline)';
    this.style.background = 'var(--surface-card)';
  }

  function handleDrop(e) {
    if (e.stopPropagation) {
      e.stopPropagation();
    }
    var targetIndex = parseInt(this.dataset.index, 10);
    var sourceIndex = parseInt(e.dataTransfer.getData('text/plain'), 10);
    
    if (sourceIndex !== targetIndex) {
      movePipelineStage(sourceIndex, targetIndex);
    }
    return false;
  }

  function handleDragEnd(e) {
    this.style.opacity = '1';
    var cols = document.querySelectorAll('.pipeline-stage-card');
    cols.forEach(function (col) {
      col.style.border = '1px solid var(--card-hairline)';
      col.style.background = 'var(--surface-card)';
    });
  }

  function movePipelineStage(fromIndex, toIndex) {
    if (toIndex < 0 || toIndex >= pipelineStages.length) return;
    var element = pipelineStages.splice(fromIndex, 1)[0];
    pipelineStages.splice(toIndex, 0, element);
    renderPipelineStages();
    updatePipelineDiagram();
  }

  function removePipelineStage(index) {
    pipelineStages.splice(index, 1);
    renderPipelineStages();
    updatePipelineDiagram();
  }

  function addPipelineStage() {
    var newStage = {
      id: Date.now() + Math.random(),
      worker: window.KAZMA_WORKERS && window.KAZMA_WORKERS.length ? window.KAZMA_WORKERS[0].name : "Worker",
      hitl: false,
      timeout: 300
    };
    pipelineStages.push(newStage);
    renderPipelineStages();
    updatePipelineDiagram();
    
    var container = $('pipeline-steps-container');
    if (container) {
      container.scrollTop = container.scrollHeight;
    }
  }

  function clearPipeline() {
    pipelineStages = [];
    renderPipelineStages();
    updatePipelineDiagram();
  }

  function generateMermaidCode() {
    if (pipelineStages.length === 0) {
      return 'graph TD\n  Empty[' + escapeMermaidLabel(t('swarm.diagram_cleared')) + ']';
    }
    
    var lines = ['graph TD'];
    pipelineStages.forEach(function(stage, index) {
      var stepNum = index + 1;
      var label = t('swarm.step_n', {n: stepNum}) + ': ' + escapeMermaidLabel(stage.worker);
      if (stage.hitl) {
        label = ' ' + label;
      }
      var nodeName = 'Step' + stepNum;
      lines.push('  ' + nodeName + '["' + label + '"]');
    });

    for (var i = 0; i < pipelineStages.length - 1; i++) {
      lines.push('  Step' + (i + 1) + ' --> Step' + (i + 2));
    }

    pipelineStages.forEach(function(stage, index) {
      var stepNum = index + 1;
      var nodeName = 'Step' + stepNum;
      // A step that waits for approval in the warning tone, the others in
      // the success tone (tokens, read now; Mermaid takes hex only).
      var tone = tokenHex(stage.hitl ? '--warning' : '--success');
      if (!tone) return;
      if (stage.hitl) {
        lines.push('  style ' + nodeName + ' fill:' + tone + ',fill-opacity:0.12,stroke:' + tone + ',stroke-width:2px');
      } else {
        lines.push('  style ' + nodeName + ' fill:' + tone + ',fill-opacity:0.06,stroke:' + tone + ',stroke-width:1px');
      }
    });

    return lines.join('\n');
  }

  function updatePipelineDiagram() {
    var code = generateMermaidCode();
    updateMermaidDiagram(code);
  }

  // The diagram's colours are the theme's tokens. Mermaid takes hex colours
  // only (its 'base' theme and a node's style line), so each token is
  // painted on a 1x1 probe and read back; the dashboard's charts and the
  // memory graph do the same. Mermaid was always 'dark' here, its HITL and
  // step colours fixed amber and green (UI refresh, 2026-11).
  var _tokenProbe = null;
  function tokenHex(name) {
    try {
      var v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
      if (!v) return '';
      if (!_tokenProbe) {
        var cv = document.createElement('canvas');
        cv.width = cv.height = 1;
        _tokenProbe = cv.getContext('2d', { willReadFrequently: true });
      }
      _tokenProbe.clearRect(0, 0, 1, 1);
      _tokenProbe.fillStyle = v;
      _tokenProbe.fillRect(0, 0, 1, 1);
      var d = _tokenProbe.getImageData(0, 0, 1, 1).data;
      if (!d[3]) return '';
      return '#' + [d[0], d[1], d[2]].map(function(c) { return ('0' + c.toString(16)).slice(-2); }).join('');
    } catch (e) { return ''; }
  }

  function isLightTheme() {
    return (document.documentElement.getAttribute('data-theme') || '') === 'light';
  }

  function initMermaid() {
    if (typeof mermaid === 'undefined') return;
    var vars = {
      background: tokenHex('--surface-card'),
      primaryColor: tokenHex('--surface-card'),
      primaryTextColor: tokenHex('--text-primary'),
      primaryBorderColor: tokenHex('--card-hairline'),
      lineColor: tokenHex('--text-muted'),
      textColor: tokenHex('--text-primary'),
    };
    var complete = Object.keys(vars).every(function(k) { return !!vars[k]; });
    try {
      mermaid.initialize(complete
        ? { startOnLoad: false, securityLevel: 'strict', theme: 'base',
            themeVariables: Object.assign({ darkMode: !isLightTheme() }, vars) }
        : { startOnLoad: false, securityLevel: 'strict', theme: isLightTheme() ? 'default' : 'dark' });
    } catch (e) { console.error("Mermaid init error:", e); }
  }

  // A theme or accent change redraws the open diagram in the new tokens.
  function onThemeChange() {
    var panel = $('panel-workflow-editor');
    if (!panel || panel.style.display === 'none') return;
    initMermaid();
    updatePipelineDiagram();
  }

  function updateMermaidDiagram(mermaidCode) {
    var target = $('workflow-mermaid');
    if (!target) return;
    target.removeAttribute('data-processed');
    if (typeof mermaid !== 'undefined') {
      try {
        var uniqueId = 'mermaid-' + Math.floor(Math.random() * 1000000);
        mermaid.render(uniqueId, mermaidCode, target).then(function(res) {
          if (typeof res === 'string') {
            target.innerHTML = res;
          } else if (res && typeof res.svg === 'string') {
            target.innerHTML = res.svg;
            if (typeof res.bindFunctions === 'function') {
              res.bindFunctions(target);
            }
          } else {
            target.innerHTML = '<pre style="color:var(--danger);font-family:var(--font-mono);">' + esc(mermaidCode) + '</pre>';
          }
        }).catch(function(err) {
          console.error("Mermaid render failed:", err);
          target.innerHTML = '<div style="color:var(--danger);font-family:var(--font-mono);font-size:0.75rem;padding:8px;border-radius:var(--radius);background:var(--danger-subtle);">' +
            '<div style="font-weight:600;margin-bottom:4px;">' + esc(t('swarm.mermaid_render_error')) + '</div>' +
            '<pre style="margin:0;font-family:inherit;white-space:pre-wrap;color:var(--text-secondary);">' + esc(err.message || err) + '</pre>' +
            '</div>';
        });
      } catch (e) {
        console.error("Mermaid sync error:", e);
        target.innerHTML = '<pre style="color:var(--danger);font-family:var(--font-mono);">' + esc(mermaidCode) + '</pre>';
      }
    } else {
      target.innerHTML = '<pre style="color:var(--danger);font-family:var(--font-mono);">' + esc(t('swarm.mermaid_not_loaded')) + '</pre>';
    }
  }

  function dispatchVisualPipeline() {
    var promptEl = $('pipeline-prompt');
    var prompt = promptEl ? promptEl.value.trim() : '';
    if (!prompt) {
      showError(t('swarm.err_master_prompt'));
      return;
    }
    
    if (pipelineStages.length === 0) {
      showError(t('swarm.err_add_step'));
      return;
    }

    var workers = pipelineStages.map(function(s) { return s.worker; });
    var hitlCheckpoints = [];
    pipelineStages.forEach(function(s, idx) {
      if (s.hitl) {
        hitlCheckpoints.push(idx + 1);
      }
    });

    var fallbackSelect = $('pipeline-fallback-select');
    var fallbackWorker = fallbackSelect ? fallbackSelect.value : '';
    var fallbackChain = fallbackWorker ? [fallbackWorker] : [];

    var payload = {
      background: true,  // answered at once; the stream carries the run (SW-S08)
      workers: workers,
      task: prompt,
      pattern: 'pipeline',
      timeout: parseFloat(($('pipeline-timeout') || {}).value) || 300,
      max_retries: 0,
      fallback_chain: fallbackChain,
      metadata: {
        hitl_checkpoints: hitlCheckpoints,
        step_timeouts: pipelineStages.map(function(s) { return s.timeout || 300; })
      }
    };

    var btn = $('btn-pipeline-run');
    if (btn) {
      btn.disabled = true;
      btn.textContent = t('swarm.executing');
    }

    var termCard = $('pipeline-terminal-card');
    if (termCard) termCard.style.display = 'block';
    
    var terminal = $('pipeline-terminal');
    if (terminal) {
      terminal.innerHTML = '<div style="color:var(--text-muted);font-style:italic;">' + esc(t('swarm.initializing_pipeline')) + '</div>';
    }

    var liveTimer = $('pipeline-live-timer');
    if (liveTimer) {
      liveTimer.style.display = 'inline';
      liveTimer.textContent = '0s';
    }
    
    pipelineTimerSec = 0;
    if (pipelineInterval) clearInterval(pipelineInterval);
    var startTime = Date.now();
    pipelineInterval = setInterval(function() {
      pipelineTimerSec = Math.round((Date.now() - startTime) / 1000);
      if (liveTimer) liveTimer.textContent = pipelineTimerSec + 's';
    }, 1000);

    var hitlGate = $('pipeline-hitl-gate');
    if (hitlGate) hitlGate.style.display = 'none';

    if (pipelineSSE) {
      try { pipelineSSE.close(); } catch (e) {}
      pipelineSSE = null;
    }

    fetch('/api/swarm/dispatch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    })
      .then(function(r) { return r.json(); })
      .then(function(data) {
        if (data.status === 'ok' || data.status === 'warning') {
          if (data.task_id) {
            pipelineActiveTaskId = data.task_id;
            connectPipelineSSE(data.task_id);
          } else {
            addPipelineTerminalLine('', esc(t('swarm.no_task_id')));
            resetPipelineRunBtn();
          }
        } else {
          addPipelineTerminalLine('', esc(t('swarm.dispatch_failed_msg', {msg: dispatchRefusalText(data, '')})));
          resetPipelineRunBtn();
        }
      })
      .catch(function(err) {
        addPipelineTerminalLine('', esc(t('swarm.network_error') + err.message));
        resetPipelineRunBtn();
      });
  }

  function addPipelineTerminalLine(icon, text) {
    var terminal = $('pipeline-terminal');
    if (!terminal) return;
    
    if (terminal.innerHTML.indexOf(t('swarm.initializing_pipeline')) !== -1) {
      terminal.innerHTML = '';
    }
    
    var line = document.createElement('div');
    line.style.cssText = 'margin-bottom:4px;display:flex;align-items:flex-start;gap:8px;animation:fadeIn 0.2s ease;';
    
    var iconSpan = document.createElement('span');
    iconSpan.textContent = icon;
    
    var textSpan = document.createElement('span');
    textSpan.style.flex = '1';
    textSpan.innerHTML = text;
    
    line.appendChild(iconSpan);
    line.appendChild(textSpan);
    terminal.appendChild(line);
    terminal.scrollTop = terminal.scrollHeight;
  }

  function connectPipelineSSE(taskId) {
    var source = new ResilientEventSource('/api/swarm/tasks/' + encodeURIComponent(taskId) + '/stream');
    pipelineSSE = source;

    source.addEventListener('task_started', function(e) {
      addPipelineTerminalLine('', esc(t('swarm.pipeline_started')));
    });

    source.addEventListener('worker_started', function(e) {
      var d = parseSseData(e); if (!d) return;
      addPipelineTerminalLine('', esc(t('swarm.worker_prefix')) + '<strong translate="no" style="color:var(--accent);">' + esc(d.worker) + '</strong> ' + esc(t('swarm.activated_step')) + (Number(d.step) || 0) + ')');
    });

    source.addEventListener('worker_progress', function(e) {
      var d = parseSseData(e); if (!d) return;
      var tokens = Number(d.tokens) || 0;
      addPipelineTerminalLine('', '<strong translate="no" style="color:var(--text-secondary);">' + esc(d.worker) + '</strong> ' + esc(t('swarm.working_processed')) + tokens + ' ' + esc(t('swarm.tokens_word')) + ')');
    });

    source.addEventListener('worker_completed', function(e) {
      var d = parseSseData(e); if (!d) return;
      var icon = d.status === 'success' ? '' : '';
      var color = d.status === 'success' ? 'var(--success)' : 'var(--danger)';
      addPipelineTerminalLine(icon, esc(t('swarm.worker_prefix')) + '<strong translate="no" style="color:' + color + ';">' + esc(workerLabel(d.worker)) + '</strong> ' + esc(t('swarm.completed_status')) + esc(stateLabel(d.status)));
    });

    source.addEventListener('checkpoint', function(e) {
      var d = parseSseData(e); if (!d) return;
      addPipelineTerminalLine('', esc(t('swarm.hitl_checkpoint')) + (Number(d.step) || 0) + esc(t('swarm.awaiting_confirm')));
      
      var hitlGate = $('pipeline-hitl-gate');
      var hitlPreview = $('pipeline-hitl-preview');
      if (hitlGate && hitlPreview) {
        hitlPreview.textContent = d.output_preview || t('swarm.no_preview_available');
        hitlGate.style.display = 'block';
        hitlGate.style.animation = 'slideDown 0.3s ease';
      }
    });

    source.addEventListener('handoff', function(e) {
      var d = parseSseData(e); if (!d) return;
      addPipelineTerminalLine((window.KazmaIcons ? '-> ' : ''), esc(t('swarm.handoff_label')) + '<span class="badge badge-info" translate="no">' + esc(d.from) + '</span>  <span class="badge badge-accent" translate="no">' + esc(d.to) + '</span>');
    });

    source.addEventListener('task_completed', function(e) {
      var d = parseSseData(e); if (!d) return;
      addPipelineTerminalLine('', esc(t('swarm.pipeline_finalized')));
      
      var res = d.result || {};
      var summary = res.synthesized_output || res.aggregated_output || t('swarm.no_synthesis');
      addPipelineTerminalLine('', '<strong>' + esc(t('swarm.synthesis_output')) + '</strong><div style="border:1px solid var(--card-hairline);border-radius:var(--tile-radius);padding:8px;margin-top:6px;max-height:150px;overflow-y:auto;white-space:pre-wrap;color:var(--text-secondary);">' + esc(summary) + '</div>');
      
      cleanupPipelineSession();
    });

    source.onerror = function() {
      console.warn("Pipeline SSE connection failed repeatedly, closing.");
      source.close();
      cleanupPipelineSession();
    };
  }

  function cleanupPipelineSession() {
    if (pipelineSSE) {
      try { pipelineSSE.close(); } catch (e) {}
      pipelineSSE = null;
    }
    if (pipelineInterval) {
      clearInterval(pipelineInterval);
      pipelineInterval = null;
    }
    resetPipelineRunBtn();
  }

  function resetPipelineRunBtn() {
    var btn = $('btn-pipeline-run');
    if (btn) {
      btn.disabled = false;
      btn.innerHTML = icon('rocket') + ' ' + esc(t('swarm.run_pipeline_btn'));
    }
  }

  function approvePipelineCheck() {
    if (!pipelineActiveTaskId) return;
    var hitlGate = $('pipeline-hitl-gate');
    if (hitlGate) hitlGate.style.display = 'none';

    fetch('/api/swarm/tasks/' + encodeURIComponent(pipelineActiveTaskId) + '/approve', { method: 'POST' })
      .then(readDecision)
      .then(function(data) {
        if (data._ok) {
          addPipelineTerminalLine('', esc(t('swarm.pipeline_checkpoint_approved')));
        } else {
          addPipelineTerminalLine('', esc(t('swarm.approval_failed', {msg: decisionErrorText(data)})));
        }
      })
      .catch(function(err) {
        addPipelineTerminalLine('', esc(t('swarm.network_error_approving', {msg: err.message})));
      });
  }

  function rejectPipelineCheck() {
    if (!pipelineActiveTaskId) return;
    var hitlGate = $('pipeline-hitl-gate');
    if (hitlGate) hitlGate.style.display = 'none';

    fetch('/api/swarm/tasks/' + encodeURIComponent(pipelineActiveTaskId) + '/reject', { method: 'POST' })
      .then(readDecision)
      .then(function(data) {
        if (data._ok) {
          addPipelineTerminalLine('', esc(t('swarm.pipeline_checkpoint_rejected')));
          cleanupPipelineSession();
        } else {
          addPipelineTerminalLine('', esc(t('swarm.rejection_failed', {msg: decisionErrorText(data)})));
        }
      })
      .catch(function(err) {
        addPipelineTerminalLine('', esc(t('swarm.network_error_rejecting', {msg: err.message})));
      });
  }

  // ══════════════════════════════════════════════════════
  // OPTION C: PLAYGROUND PANEL BEHAVIORS
  // ══════════════════════════════════════════════════════

  function onPlayPatternChange(val) {
    var hint = $('play-pattern-hint');
    if (!hint) return;
    switch (val) {
      case 'dispatch':
        hint.textContent = t('swarm.play_hint_dispatch');
        break;
      case 'broadcast':
        hint.textContent = t('swarm.play_hint_broadcast');
        break;
      case 'pipeline':
        hint.textContent = t('swarm.play_hint_pipeline');
        break;
      case 'fan_out':
        hint.textContent = t('swarm.play_hint_fan_out');
        break;
      case 'consult':
        hint.textContent = t('swarm.play_hint_consult');
        break;
      case 'conditional':
        hint.textContent = t('swarm.play_hint_conditional');
        break;
      default:
        hint.textContent = '';
    }
  }

  function runPlayground() {
    var workerList = selectedWorkers('play_selected_workers');

    var pattern = ($('play-pattern-select') || {}).value || 'dispatch';
    var task = ($('play-dispatch-task') || {}).value || '';

    if (!task.trim()) {
      showError(t('swarm.err_prompt_required'));
      return;
    }
    if (!workerList.length && pattern !== 'broadcast') {
      showError(t('swarm.err_select_worker'));
      return;
    }

    var payload = {
      background: true,  // answered at once; the stream carries the run (SW-S08)
      workers: workerList,
      task: task,
      pattern: pattern,
      timeout: parseFloat(($('play-adv-timeout') || {}).value) || 300,
      max_retries: parseInt(($('play-adv-retries') || {}).value, 10) || 0,
    };

    var metadataStr = ($('play-adv-metadata') || {}).value || '';
    if (metadataStr.trim()) {
      try {
        payload.metadata = JSON.parse(metadataStr);
      } catch (e) {
        showError(t('swarm.invalid_metadata_json', {msg: e.message}));
        return;
      }
    }

    var btn = $('btn-play-run');
    if (btn) { btn.disabled = true; btn.textContent = t('swarm.executing'); }

    var terminal = $('playground-terminal');
    if (terminal) {
      terminal.innerHTML = '<div style="color:var(--text-muted);font-style:italic;">' + esc(t('swarm.initializing_swarm')) + '</div>';
    }

    var timerEl = $('play-live-timer');
    if (timerEl) { timerEl.style.display = 'inline'; timerEl.textContent = '0s'; }

    setText('play-state-status', t('swarm.state_running'));
    var statusBadge = $('play-state-status');
    if (statusBadge) { statusBadge.className = 'badge badge-warning'; }
    setText('play-state-node', '—');
    setText('play-state-tokens', window.kazmaCount('swarm.tokens_inline', 0));
    setText('play-state-cost', '$0.0000');

    var hitlGate = $('play-hitl-gate');
    if (hitlGate) hitlGate.style.display = 'none';

    var startTime = Date.now();
    if (playgroundTimer) clearInterval(playgroundTimer);
    playgroundTimer = setInterval(function() {
      var elapsed = Math.round((Date.now() - startTime) / 1000);
      var timerEl = $('play-live-timer');
      if (timerEl) timerEl.textContent = elapsed + 's';
    }, 1000);

    if (playgroundSSE) {
      try { playgroundSSE.close(); } catch (e) {}
      playgroundSSE = null;
    }

    fetch('/api/swarm/dispatch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
      .then(function(r) { return r.json(); })
      .then(function(data) {
        if (data.status === 'ok' || data.status === 'warning') {
          if (data.task_id) {
            currentPlaygroundTaskId = data.task_id;
            connectPlaygroundSSE(data.task_id);
          } else {
            addTerminalLine('', esc(t('swarm.no_task_id')));
            resetPlaygroundBtn();
          }
        } else {
          addTerminalLine('', esc(t('swarm.dispatch_failed_msg', {msg: dispatchRefusalText(data, '')})));
          resetPlaygroundBtn();
        }
      })
      .catch(function(err) {
        addTerminalLine('', esc(t('swarm.network_error_dispatching', {msg: err.message})));
        resetPlaygroundBtn();
      });
  }

  function addTerminalLine(icon, text) {
    var terminal = $('playground-terminal');
    if (!terminal) return;
    
    if (terminal.innerHTML.indexOf(t('swarm.playground_idle')) !== -1 || terminal.innerHTML.indexOf(t('swarm.initializing_swarm')) !== -1) {
      terminal.innerHTML = '';
    }
    
    var line = document.createElement('div');
    line.style.cssText = 'margin-bottom:4px;display:flex;align-items:flex-start;gap:8px;animation:fadeIn 0.2s ease;';
    
    var iconSpan = document.createElement('span');
    iconSpan.textContent = icon;
    
    var textSpan = document.createElement('span');
    textSpan.style.flex = '1';
    textSpan.innerHTML = text;
    
    line.appendChild(iconSpan);
    line.appendChild(textSpan);
    terminal.appendChild(line);
    terminal.scrollTop = terminal.scrollHeight;
  }

  function connectPlaygroundSSE(taskId) {
    playgroundTotalTokens = 0;
    var source = new ResilientEventSource('/api/swarm/tasks/' + encodeURIComponent(taskId) + '/stream');
    playgroundSSE = source;

    source.addEventListener('task_started', function(e) {
      addTerminalLine('', esc(t('swarm.task_execution_started')));
    });

    source.addEventListener('worker_started', function(e) {
      var d = parseSseData(e); if (!d) return;
      addTerminalLine('', esc(t('swarm.worker_prefix')) + '<strong translate="no" style="color:var(--accent);">' + esc(d.worker) + '</strong> ' + esc(t('swarm.activated_step')) + (Number(d.step) || 0) + ')');
      setText('play-state-node', esc(d.worker));
    });

    source.addEventListener('worker_progress', function(e) {
      var d = parseSseData(e); if (!d) return;
      var tokens = d.tokens || 0;
      playgroundTotalTokens += tokens;
      setText('play-state-tokens', window.kazmaCount('swarm.tokens_inline', playgroundTotalTokens));
      
      var estCost = playgroundTotalTokens * 0.0000015;
      setText('play-state-cost', '$' + estCost.toFixed(4));

      addTerminalLine('', '<strong translate="no" style="color:var(--text-secondary);">' + esc(d.worker) + '</strong> ' + esc(t('swarm.working_processed')) + tokens + ' ' + esc(t('swarm.tokens_word')) + ')');
    });

    source.addEventListener('worker_completed', function(e) {
      var d = parseSseData(e); if (!d) return;
      var icon = d.status === 'success' ? '' : '';
      var color = d.status === 'success' ? 'var(--success)' : 'var(--danger)';
      addTerminalLine(icon, esc(t('swarm.worker_prefix')) + '<strong translate="no" style="color:' + color + ';">' + esc(workerLabel(d.worker)) + '</strong> ' + esc(t('swarm.completed_status')) + esc(stateLabel(d.status)));
    });

    source.addEventListener('checkpoint', function(e) {
      var d = parseSseData(e); if (!d) return;
      addTerminalLine('', esc(t('swarm.hitl_checkpoint')) + (Number(d.step) || 0) + esc(t('swarm.awaiting_confirm')));
      
      var hitlGate = $('play-hitl-gate');
      var hitlPreview = $('play-hitl-preview');
      if (hitlGate && hitlPreview) {
        hitlPreview.textContent = d.output_preview || t('swarm.no_preview_available');
        hitlGate.style.display = 'block';
        hitlGate.style.animation = 'slideDown 0.3s ease';
      }
      setText('play-state-status', t('swarm.state_awaiting'));
      var statusBadge = $('play-state-status');
      if (statusBadge) statusBadge.className = 'badge badge-warning';
    });

    source.addEventListener('handoff', function(e) {
      var d = parseSseData(e); if (!d) return;
      addTerminalLine('', esc(t('swarm.handoff_label')) + '<span class="badge badge-info" translate="no">' + esc(d.from) + '</span>  <span class="badge badge-accent" translate="no">' + esc(d.to) + '</span>');
    });

    source.addEventListener('task_completed', function(e) {
      var d = parseSseData(e); if (!d) return;
      addTerminalLine('', esc(t('swarm.task_finalized')));
      
      var res = d.result || {};
      var finalStatus = res.status || 'success';
      setText('play-state-status', stateLabel(finalStatus));
      var statusBadge = $('play-state-status');
      if (statusBadge) {
        statusBadge.className = 'badge badge-' + (finalStatus === 'success' ? 'success' : 'danger');
      }
      
      if (res.total_tokens) {
        setText('play-state-tokens', window.kazmaCount('swarm.tokens_inline', Number(res.total_tokens) || 0));
      }
      if (res.total_cost !== undefined) {
        setText('play-state-cost', '$' + parseFloat(res.total_cost).toFixed(4));
      }
      
      var summary = res.synthesized_output || res.aggregated_output || t('swarm.no_synthesis');
      addTerminalLine('', '<strong>' + esc(t('swarm.synthesis_output')) + '</strong><div style="border:1px solid var(--card-hairline);border-radius:var(--tile-radius);padding:8px;margin-top:6px;max-height:150px;overflow-y:auto;white-space:pre-wrap;color:var(--text-secondary);">' + esc(summary) + '</div>');
      
      cleanupPlaygroundSession();
    });

    source.onerror = function() {
      console.warn("Playground SSE connection failed repeatedly, closing.");
      source.close();
      cleanupPlaygroundSession();
    };
  }

  function cleanupPlaygroundSession() {
    if (playgroundSSE) {
      try { playgroundSSE.close(); } catch (e) {}
      playgroundSSE = null;
    }
    if (playgroundTimer) {
      clearInterval(playgroundTimer);
      playgroundTimer = null;
    }
    resetPlaygroundBtn();
  }

  function resetPlaygroundBtn() {
    var btn = $('btn-play-run');
    if (btn) { btn.disabled = false; btn.innerHTML = icon('zap') + ' ' + esc(t('swarm.run_task_btn')); }
  }

  function approvePlaygroundHitl() {
    if (!currentPlaygroundTaskId) return;
    var btnApprove = $('btn-play-approve');
    var btnReject = $('btn-play-reject');
    if (btnApprove) btnApprove.disabled = true;
    if (btnReject) btnReject.disabled = true;
    
    fetch('/api/swarm/tasks/' + encodeURIComponent(currentPlaygroundTaskId) + '/approve', { method: 'POST' })
      .then(readDecision)
      .then(function(data) {
        if (!data._ok) { showError(t('swarm.approve_failed', {msg: decisionErrorText(data)})); return; }
        showToast(t('swarm.playground_approved'), true);
        var hitlGate = $('play-hitl-gate');
        if (hitlGate) hitlGate.style.display = 'none';
        setText('play-state-status', t('swarm.state_running'));
        var statusBadge = $('play-state-status');
        if (statusBadge) statusBadge.className = 'badge badge-warning';
      })
      .catch(function(err) {
        showError(t('swarm.network_error_approving', {msg: err.message}));
      })
      .finally(function() {
        if (btnApprove) btnApprove.disabled = false;
        if (btnReject) btnReject.disabled = false;
      });
  }

  function rejectPlaygroundHitl() {
    if (!currentPlaygroundTaskId) return;
    var btnApprove = $('btn-play-approve');
    var btnReject = $('btn-play-reject');
    if (btnApprove) btnApprove.disabled = true;
    if (btnReject) btnReject.disabled = true;
    
    fetch('/api/swarm/tasks/' + encodeURIComponent(currentPlaygroundTaskId) + '/reject', { method: 'POST' })
      .then(readDecision)
      .then(function(data) {
        if (!data._ok) { showError(t('swarm.reject_failed', {msg: decisionErrorText(data)})); return; }
        showToast(t('swarm.playground_rejected'), true);
        var hitlGate = $('play-hitl-gate');
        if (hitlGate) hitlGate.style.display = 'none';
        cleanupPlaygroundSession();
        setText('play-state-status', t('swarm.state_rejected'));
        var statusBadge = $('play-state-status');
        if (statusBadge) statusBadge.className = 'badge badge-danger';
      })
      .catch(function(err) {
        showError(t('swarm.network_error_rejecting', {msg: err.message}));
      })
      .finally(function() {
        if (btnApprove) btnApprove.disabled = false;
        if (btnReject) btnReject.disabled = false;
      });
  }

  // ══════════════════════════════════════════════════════
  // BOOT
  // ══════════════════════════════════════════════════════

  function destroySwarmMouth() {
    try { if (_docListeners) _docListeners.abort(); } catch (e) {}
    _docListeners = null;
    try { if (pollInterval) clearInterval(pollInterval); } catch (e) {}
    pollInterval = null;
    try { if (window._activeTasksPoll) clearInterval(window._activeTasksPoll); } catch (e) {}
    window._activeTasksPoll = null;
    try { if (pipelineInterval) clearInterval(pipelineInterval); } catch (e) {}
    pipelineInterval = null;
    try { if (approvalPoll) clearInterval(approvalPoll); } catch (e) {}
    approvalPoll = null;
    try { if (playgroundSSE && playgroundSSE.close) playgroundSSE.close(); } catch (e) {}
    playgroundSSE = null;
    try { if (playgroundTimer) clearInterval(playgroundTimer); } catch (e) {}
    playgroundTimer = null;
    Object.keys(activeTasks).forEach(function (id) {
      var entry = activeTasks[id];
      try { if (entry && entry.sse && entry.sse.close) entry.sse.close(); } catch (e) {}
      try { if (entry && entry.timer) clearInterval(entry.timer); } catch (e) {}
    });
    activeTasks = {};
  }
  // Added to the leave hooks, never over another script's (AUD-030).
  window.kazmaAddLeaveHook(destroySwarmMouth);

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

  // ══════════════════════════════════════════════════════
  // AUTOSCALER TEMPLATES
  // ══════════════════════════════════════════════════════

  function loadTemplates() {
    fetch('/api/swarm/templates')
      .then(function(r) {
        // A refused read is a failure, never "No templates".
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      })
      .then(function(data) {
        renderTemplates(data.templates || [], data.instances || []);
      })
      .catch(function(err) {
        // A render bug read as a network failure here: the tab said "Failed
        // to load templates" over three good ones (2026-09-28). Name it.
        console.error('[swarm] templates:', err);
        var c = $('template-cards-container');
        if (c) c.innerHTML = '<div style="text-align:center;padding:24px;color:var(--text-muted);">' + (window.t ? t('swarm.templates_load_failed') : 'Failed to load') + '</div>';
      });
  }

  function renderTemplates(templates, instances) {
    var c = $('template-cards-container');
    if (!c) return;
    if (!c._templatesBound) {
      c._templatesBound = true;
      c.addEventListener('click', function(e) {
        var btn = e.target.closest('[data-action]');
        if (!btn) return;
        var act = btn.getAttribute('data-action');
        var name = btn.getAttribute('data-name');
        if (act === 'edit-template' && name) {
          editTemplate(name);
        } else if (act === 'delete-template' && name) {
          deleteTemplate(name);
        }
      });
    }
    if (!templates.length) {
      c.innerHTML = '<div style="text-align:center;padding:32px;color:var(--text-muted);">' + (window.t ? t('swarm.no_templates') : 'No templates') + '</div>';
      return;
    }
    // Count active instances per template name
    var instCount = {};
    (instances || []).forEach(function(i) {
      var tn = i.template_name || i.template || '';
      if (tn) instCount[tn] = (instCount[tn] || 0) + 1;
    });
    c.innerHTML = templates.map(function(tmpl) {
      var active = instCount[tmpl.name] || 0;
      var max = tmpl.max_instances || 5;
      var expertise = (tmpl.capabilities && tmpl.capabilities.expertise) ? tmpl.capabilities.expertise : [];
      var modelLabel = tmpl.model ? tmpl.model : (window.t ? t('swarm.model_auto') : 'auto (best available)');
      return '' +
        '<div class="card" style="margin-bottom:12px;">' +
          '<div style="display:flex;align-items:flex-start;justify-content:space-between;">' +
            '<div style="flex:1;">' +
              '<div style="display:flex;align-items:center;gap:8px;margin-bottom:6px;">' +
                '<span translate="no" style="font-weight:600;">' + esc(tmpl.name) + '</span>' +
                (tmpl.role ? '<span translate="no" class="badge badge-accent" style="font-size:0.65rem;">' + esc(tmpl.role) + '</span>' : '') +
                '<span class="badge badge-info" style="font-size:0.65rem;">' + active + '/' + max + ' ' + (window.t ? t('swarm.instances') : 'active') + '</span>' +
                (tmpl.catch_all ? '<span class="badge badge-success" style="font-size:0.65rem;">' + esc(window.t ? t('swarm.tmpl_catch_all') : 'Takes any task') + '</span>' : '') +
              '</div>' +
              '<div style="font-size:0.8rem;color:var(--text-tertiary);">' + (window.t ? t('swarm.model') : 'Model') + ': <span style="color:var(--text-secondary);font-family:var(--font-mono);">' + esc(modelLabel) + '</span></div>' +
              (expertise.length ? '<div translate="no" style="display:flex;gap:4px;margin-top:6px;flex-wrap:wrap;">' + expertise.map(function(tag){ return '<span class="badge badge-info" style="font-size:0.6rem;">' + esc(tag) + '</span>'; }).join('') + '</div>' : '') +
              (tmpl.system_prompt ? '<div translate="no" style="font-size:0.72rem;color:var(--text-muted);margin-top:6px;line-height:1.4;">' + esc(tmpl.system_prompt.slice(0, 140)) + (tmpl.system_prompt.length > 140 ? '…' : '') + '</div>' : '') +
            '</div>' +
            '<div style="display:flex;gap:4px;">' +
              '<button class="btn btn-sm btn-secondary" data-action="edit-template" data-name="' + esc(tmpl.name) + '" title="' + esc(t('swarm.edit_template')) + '"><span class="ki" data-icon="edit" aria-hidden="true"></span></button>' +
              '<button class="btn btn-sm btn-danger" data-action="delete-template" data-name="' + esc(tmpl.name) + '" title="' + esc(t('swarm.delete_template')) + '"><span class="ki" data-icon="x" aria-hidden="true"></span></button>' +
            '</div>' +
          '</div>' +
        '</div>';
    }).join('');
  }

  function resetTemplateForm() {
    var en = $('tmpl-edit-name'); if (en) en.value = '';
    var n = $('tmpl-name'); if (n) n.value = '';
    var r = $('tmpl-role'); if (r) r.value = '';
    var e = $('tmpl-expertise'); if (e) e.value = '';
    var m = $('tmpl-model'); if (m) m.value = '';
    var mx = $('tmpl-max'); if (mx) mx.value = '3';
    var p = $('tmpl-prompt'); if (p) p.value = '';
    var ca = $('tmpl-catch-all'); if (ca) ca.checked = false;
    var title = $('template-form-title'); if (title) title.textContent = (window.t ? t('swarm.add_template') : 'Add Template');
  }

  function editTemplate(name) {
    fetch('/api/swarm/templates')
      .then(function(r) { return r.json(); })
      .then(function(data) {
        var tmpl = (data.templates || []).find(function(tp) { return tp.name === name; });
        if (!tmpl) return;
        var en = $('tmpl-edit-name'); if (en) en.value = tmpl.name;
        var n = $('tmpl-name'); if (n) n.value = tmpl.name;
        var r = $('tmpl-role'); if (r) r.value = tmpl.role || '';
        var e = $('tmpl-expertise'); if (e) e.value = ((tmpl.capabilities && tmpl.capabilities.expertise) || []).join(', ');
        var m = $('tmpl-model'); if (m) m.value = tmpl.model || '';
        var mx = $('tmpl-max'); if (mx) mx.value = tmpl.max_instances || 3;
        var p = $('tmpl-prompt'); if (p) p.value = tmpl.system_prompt || '';
        var ca = $('tmpl-catch-all'); if (ca) ca.checked = tmpl.catch_all === true;
        var title = $('template-form-title'); if (title) title.textContent = (window.t ? t('swarm.edit_template') : 'Edit Template');
      });
  }

  function saveTemplate() {
    var name = ($('tmpl-name') || {}).value || '';
    var editName = ($('tmpl-edit-name') || {}).value || '';
    if (!name.trim()) { if (window.showToast) showToast(window.t ? t('swarm.tmpl_name_required') : 'Name required', 'error'); return; }
    var expertise = (($('tmpl-expertise') || {}).value || '').split(',').map(function(s){ return s.trim(); }).filter(Boolean);
    var payload = {
      name: name.trim(),
      role: (($('tmpl-role') || {}).value || '').trim(),
      capabilities: { expertise: expertise },
      model: (($('tmpl-model') || {}).value || '').trim(),
      max_instances: parseInt(($('tmpl-max') || {}).value || '3', 10) || 3,
      system_prompt: (($('tmpl-prompt') || {}).value || '').trim(),
      catch_all: !!(($('tmpl-catch-all') || {}).checked),
      worker_type: 'in_process',
    };
    // If editing (name changed), delete the old one first
    var delFirst = editName && editName !== name.trim();
    function doPost() {
      fetch('/api/swarm/templates', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      }).then(function(r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        if (window.showToast) showToast(window.t ? t('swarm.template_saved') : 'Template saved', 'success');
        resetTemplateForm();
        loadTemplates();
      }).catch(function(e) {
        if (window.showToast) showToast((window.t ? t('swarm.save_failed') : 'Save failed') + ': ' + e.message, 'error');
      });
    }
    if (delFirst) {
      fetch('/api/swarm/templates/' + encodeURIComponent(editName), { method: 'DELETE' })
        .then(function() { doPost(); })
        .catch(function() { doPost(); });
    } else {
      doPost();
    }
  }

  async function deleteTemplate(name) {
    var msg = t('swarm.ui.delete_template_message', { name: name });
    var ok = window.kazmaConfirm
      ? await window.kazmaConfirm({ message: msg, danger: true, confirmText: t('swarm.ui.delete') })
      : await window.confirm(msg);
    if (!ok) return;
    try {
      var r = await fetch('/api/swarm/templates/' + encodeURIComponent(name), { method: 'DELETE' });
      if (!r.ok) throw new Error('HTTP ' + r.status);
      if (window.showToast) showToast((window.t ? t('swarm.template_deleted') : 'Template deleted'), 'success');
      loadTemplates();
    } catch (e) {
      if (window.showToast) showToast(t('swarm.ui.delete_failed', { error: e.message }), 'error');
    }
  }

  function reapIdle() {
    fetch('/api/swarm/autoscaler/reap', { method: 'POST' })
      .then(function(r) { return r.json(); })
      .then(function(data) {
        var n = (data && data.reaped) || 0;
        if (window.showToast) showToast((window.t ? t('swarm.reaped') : 'Reaped') + ' ' + n, 'success');
        loadTemplates();
      })
      .catch(function() {
        if (window.showToast) showToast(t('swarm.ui.reap_failed'), 'error');
      });
  }

  // ══════════════════════════════════════════════════════
  // PUBLIC API
  // ══════════════════════════════════════════════════════

  window.KazmaSwarm = {
    switchTab: switchTab,
    refresh: refreshStatus,
    addWorker: addWorker,
    removeWorker: removeWorker,
    startWorker: startWorker,
    stopWorker: stopWorker,
    editWorker: editWorker,
    closeEditWorker: closeEditWorker,
    saveEditWorker: saveEditWorker,
    dispatch: dispatchTask,
    start: function() { swarmAction('start'); },
    stop: function() { swarmAction('stop'); },
    onPatternChange: onPatternChange,
    approveCheckpoint: approveCheckpoint,
    rejectCheckpoint: rejectCheckpoint,
    cancelTask: cancelTask,
    retryTask: retryTask,
    viewLogs: viewLogs,
    closeLogs: closeLogs,
    viewTaskDetail: viewTaskDetail,
    closeTaskDetail: closeTaskDetail,
    loadTaskHistory: loadTaskHistory,
    filterHistory: filterHistory,
    exportHistory: exportHistory,
    historyPrev: historyPrev,
    historyNext: historyNext,
    filterResults: filterResults,
    applyRole: applyRole,
    applySavedProfile: applySavedProfile,
    saveOutputTarget: saveOutputTarget,
    clearOutputTarget: clearOutputTarget,
    // Autoscaler templates
    loadTemplates: loadTemplates,
    saveTemplate: saveTemplate,
    editTemplate: editTemplate,
    deleteTemplate: deleteTemplate,
    reapIdle: reapIdle,
    resetTemplateForm: resetTemplateForm,
    
    // Visual Pipeline Editor hooks
    loadPipelineExample: loadPipelineExample,
    clearPipeline: clearPipeline,
    addPipelineStage: addPipelineStage,
    dispatchVisualPipeline: dispatchVisualPipeline,
    approvePipelineCheck: approvePipelineCheck,
    rejectPipelineCheck: rejectPipelineCheck,

    // Backward compatibility mappings
    onEditorInput: function() {},
    loadEditorExample: loadPipelineExample,
    copyEditorCode: function() { showToast(t('swarm.no_yaml'), true); },
    clearEditor: clearPipeline,

    onPlayPatternChange: onPlayPatternChange,
    runPlayground: runPlayground,
    approvePlaygroundHitl: approvePlaygroundHitl,
    rejectPlaygroundHitl: rejectPlaygroundHitl,
  };
})();
