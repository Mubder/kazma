/**
 * HITL (Human-in-the-Loop) Approval Panel
 *
 * Polls GET /api/pending-approvals for threads paused on interrupt(),
 * renders approval cards with tool name + arguments, and wires up
 * Approve / Deny buttons that POST to /api/approve/{thread_id}.
 *
 * Authentication uses an HttpOnly cookie (set by the server when
 * KAZMA_SECRET is configured). No secret is exposed in page source.
 * All fetch calls use credentials: 'same-origin' to send the cookie.
 */
(function () {
  'use strict';

  const POLL_INTERVAL_MS = 5000;
  const containerId = 'hitl-approvals-panel';
  // The poll timer lives on window, not in this closure: soft navigation
  // runs this file again on every visit, each run in a new closure, so a
  // closure-local guard never saw the earlier run's timer and every visit
  // added a poller of /api/pending-approvals, forever (audit 2026-10-26
  // AUD-030). A new run replaces the old timer, and leaving the page stops
  // it (the leave hook below).
  function _stopPolling() {
    if (window.__kazmaHitlPollTimer) clearInterval(window.__kazmaHitlPollTimer);
    window.__kazmaHitlPollTimer = null;
  }
  function _startPolling() {
    _stopPolling();
    window.__kazmaHitlPollTimer = setInterval(refreshPending, POLL_INTERVAL_MS);
  }

  function _hitlPatchArgsHtml(tool, args, loginLines) {
    var listed = receivedLoginLines(loginLines);
    if (listed != null) return '<pre>' + escapeHtml(listed) + '</pre>';
    var patches = null;
    if (tool === 'file_apply_patch' && args && typeof args === 'object') {
      patches = [args];
    } else if (tool === 'file_apply_patch_set' && args && Array.isArray(args.patches)) {
      patches = args.patches;
    }
    if (!patches || !patches.length) {
      var text;
      try {
        text = JSON.stringify(args || {}, null, 2);
      } catch (e) {
        text = String(args);
      }
      var shown = cardMarks(text);
      return hiddenMarksNote(shown[1]) + '<pre>' + jsonValues(escapeHtml(shown[0])) + '</pre>';
    }
    // AUD-120: the count is said in its plural form, in the page's language
    // ("3 file(s):" was English on every page); the header is its own row.
    var header = window.kazmaCount
      ? window.kazmaCount('dashboard.hitl_patch_files', patches.length)
      : String(patches.length);
    var out = [];
    patches.slice(0, 20).forEach(function (item, i) {
      if (!item || typeof item !== 'object') return;
      out.push('\n' + (i + 1) + '. ' + (item.path || args.path || '?'));
      var patch = String(item.patch || '').trim();
      if (patch) {
        out = out.concat(patch.split('\n').slice(0, 80));
        return;
      }
      String(item.old_string || '').split('\n').slice(0, 40).forEach(function (ln) {
        out.push('- ' + ln);
      });
      String(item.new_string || '').split('\n').slice(0, 40).forEach(function (ln) {
        out.push('+ ' + ln);
      });
    });
    var marked = cardMarks(out.join('\n'));
    return hiddenMarksNote(marked[1]) + '<div class="hitl-diff" role="region" aria-label="' +
      escapeHtml(t('dashboard.hitl_patch_preview', 'Patch preview')) + '">' +
      '<div class="hitl-diff-file">' + escapeHtml(header) + '</div>' +
      marked[0].split('\n').map(function (ln) {
        var cls = 'hitl-diff-ctx';
        if (/^\d+\.\s/.test(ln)) cls = 'hitl-diff-file';
        else if (/^(\+\+\+|---|@@|diff )/.test(ln)) cls = 'hitl-diff-meta';
        else if (ln.charAt(0) === '-') cls = 'hitl-diff-del';
        else if (ln.charAt(0) === '+') cls = 'hitl-diff-add';
        return '<div class="' + cls + '">' + escapeHtml(ln || ' ') + '</div>';
      }).join('') + '</div>';
  }

  // The follow cards' login list, rendered by the server (one copy, the
  // catalog's words). Kept between _hitlPatchArgsHtml and safeIcon:
  // tests/js/test_interface_words_localized.js runs that slice alone.
  function receivedLoginLines(loginLines) {
    if (typeof loginLines !== 'string' || !loginLines) return null;
    return loginLines;
  }

  // A card's text with each character it would not draw, or would draw in
  // another order (a right-to-left override), as a mark (KazmaBidi.
  // markHidden): "rm -rf ~/<RLO>txt.sh" read "rm -rf ~/hs.txt" (2026-12).
  function cardMarks(text) {
    var kb = window.KazmaBidi;
    return (kb && typeof kb.markHidden === 'function') ? kb.markHidden(text) : [String(text == null ? '' : text), 0];
  }

  // Each Arabic value of a card's details in its own direction.
  function jsonValues(html) {
    var kb = window.KazmaBidi;
    return (kb && typeof kb.jsonValues === 'function') ? kb.jsonValues(html) : html;
  }

  function hiddenMarksNote(count) {
    if (!count) return '';
    return '<p class="hitl-hidden-marks" dir="auto">' + escapeHtml(t('chat.hitl_hidden_marks',
      'The arguments hold invisible characters that can change how the text reads; each is shown as ⟨U+…⟩.')) + '</p>';
  }

  function t(key, fallback) {
    try {
      if (typeof window.t === 'function') {
        var v = window.t(key);
        if (v && v !== key) return v;
      }
    } catch (e) { /* ignore */ }
    return fallback || key;
  }

  function safeIcon(name) {
    try {
      if (window.KazmaIcons && typeof KazmaIcons.span === 'function') {
        var html = KazmaIcons.span(name);
        return (html && html !== 'undefined') ? html : '';
      }
    } catch (e) { /* ignore */ }
    return '';
  }

  function approvalHeaders() {
    return { 'Content-Type': 'application/json' };
  }

  function escapeHtml(text) {
    // Escape quotes too — the output is used inside HTML attributes
    // (data-tool / data-opt / data-tcid), where the textContent→innerHTML
    // trick left " unescaped and allowed attribute injection.
    return String(text == null ? '' : text)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  // A server's text, one block per line, each line taking its own direction
  // (UI 1, "text follows its own language"). A text in both languages comes
  // as one line per language (an approval's chat that went away, a card
  // with no language): under one dir="auto" both lines took the first
  // line's direction, and in an inline status they ran into one line (the
  // delete-chat review, 2026-11-28).
  function linesHtml(text) {
    return String(text == null ? '' : text).split('\n').map(function (line) {
      return '<span class="hitl-line" dir="auto" style="display:block">' + escapeHtml(line) + '</span>';
    }).join('');
  }

  // A note's value (a host, a tool, a time, a place) is content: shown as it
  // is, in its own direction, inside the catalog's sentence.
  function noteValue(value, dir, code) {
    var inner = escapeHtml(String(value == null ? '' : value));
    return '<bdi dir="' + dir + '" translate="no">' + (code ? '<code>' + inner + '</code>' : inner) + '</bdi>';
  }

  function fillNote(key, values) {
    var marks = {};
    var i = 0;
    var vars = {};
    Object.keys(values).forEach(function (name) {
      var mark = String.fromCharCode(1 + i++);
      marks[mark] = values[name];
      vars[name] = mark;
    });
    var text = t(key, '');
    if (!text || text === key) return '';
    Object.keys(vars).forEach(function (name) { text = text.split('{' + name + '}').join(vars[name]); });
    var html = escapeHtml(text);
    Object.keys(marks).forEach(function (mark) {
      html = html.split(mark).join(marks[mark]);
    });
    return html;
  }

  // Why the card asked and what it warns of (kazma_core safety/card_notes.py),
  // in the page's language from the catalog (chat.hitl_note_<code>, which
  // the chat card says too): of several calls, which one a reason is about.
  // A forget's forms are answered in the chat (the card says so below); a
  // public action's card says itself that it asks every time.
  function cardNotesHtml(item, isPublic) {
    var notes = Array.isArray(item.card_notes) ? item.card_notes : [];
    return notes.map(function (n) {
      if (!n || typeof n !== 'object' || !n.code) return '';
      var code = String(n.code);
      if (code === 'forget_mentions_forms' || code === 'forget_mentions_none') return '';
      if (isPublic && code === 'always_ask') return '';
      var html;
      if (code === 'outside_fetch') {
        html = fillNote('chat.hitl_note_outside_fetch', { host: noteValue(n.host, 'ltr') });
      } else if (code === 'already_done' || code === 'repeat_unknown') {
        var place = String(n.destination || '').trim();
        var where = place ? fillNote('chat.hitl_note_note_where', { destination: noteValue(place, 'auto') }) : '';
        html = fillNote('chat.hitl_note_' + code, {
          when: noteValue(n.when, 'ltr'), tool: noteValue(n.tool, 'ltr', true), where: where });
      } else if (code === 'git_programs') {
        html = fillNote('chat.hitl_note_git_programs',
          { items: noteValue((Array.isArray(n.items) ? n.items : []).map(String).join('; '), 'ltr') });
      } else if (code === 'note_where' || code === 'reason_of') {
        return '';
      } else {
        html = fillNote('chat.hitl_note_' + code, {});
      }
      if (!html) return '';
      var of = Array.isArray(n.of) ? n.of : [];
      if (of.length) {
        var sep = (window.KAZMA_LANG === 'ar') ? '، ' : ', ';
        html = fillNote('chat.hitl_note_reason_of', {
          reason: html,
          tools: of.map(function (tool) { return noteValue(tool, 'ltr', true); }).join(sep),
        }) || html;
      }
      return '<p class="hitl-approval-message hitl-reason" dir="auto">' + html + '</p>';
    }).join('');
  }

  // The chat of a decision went away before it was carried out
  // (/api/approve's 409 `chat_gone`, chat_runs_end.begin_drive): nothing
  // ran. The panel said nothing and the card went away with the next
  // refresh; now it says so, as the chat page does (a toast, and the card).
  function chatGoneText(body) {
    return String((body && body.error) || t('chat.decision_chat_gone',
      'This chat is no longer available, so your answer was not carried out and nothing was run.'));
  }

  // A decision nothing ran for and the card is settled: its chat went away
  // (`chat_gone`), or its person can no longer act in this space
  // (`asker_left`: Kazma closed it as denied). The server's words say which.
  function settledRefusal(status, body) {
    return status === 409 && !!body && (body.reason === 'chat_gone' || body.reason === 'asker_left');
  }

  function sayChatGone(text) {
    try {
      if (typeof window.showToast === 'function') window.showToast(text, 'warning', 8000);
    } catch (eGone) { /* the notice must never break the card */ }
  }

  function renderApprovals(pending) {
    var panel = document.getElementById(containerId);
    if (!panel) return;

    var list = panel.querySelector('.hitl-approval-list');
    var badge = panel.querySelector('.hitl-approval-count');
    var empty = panel.querySelector('.hitl-approval-empty');
    var clearBtn = document.getElementById('hitl-clear-all-btn');

    if (!list) return;

    if (!Array.isArray(pending)) pending = [];
    // One card per GATE, not per thread. Two-id twins (native + hash)
    // collapse on gate_id/alias. Two live gates on the same thread stay
    // two cards (HITL_VIEW_MODEL D).
    var seenGid = {};
    pending = pending.filter(function (item) {
      var gid = String((item && (item.gate_id || item.interrupt_id)) || '');
      var alias = String((item && item.alias_id) || '');
      if (!gid && !alias) return true;
      if ((gid && seenGid[gid]) || (alias && seenGid[alias])) return false;
      if (gid) seenGid[gid] = true;
      if (alias) seenGid[alias] = true;
      return true;
    });

    if (badge) {
      badge.textContent = String(pending.length);
      badge.style.display = pending.length > 0 ? 'inline-block' : 'none';
    }

    if (clearBtn) {
      clearBtn.style.display = pending.length > 0 ? 'inline-block' : 'none';
      clearBtn.textContent = t('dashboard.clear_all', 'Clear All');
    }

    if (pending.length === 0) {
      list.innerHTML = '';
      if (empty) empty.style.display = 'block';
      panel.classList.remove('has-pending');
      return;
    }

    if (empty) empty.style.display = 'none';
    panel.classList.add('has-pending');

    list.innerHTML = pending.map(function (item) {
      var threadId = escapeHtml(item.thread_id || '');
      var interruptId = escapeHtml(item.interrupt_id || item.gate_id || '');
      var gateId = escapeHtml(item.gate_id || item.interrupt_id || '');
      var toolName = escapeHtml(item.tool_name || item.tool || 'unknown');
      if (toolName === 'undefined' || toolName === 'null') toolName = 'unknown';
      var message = item.message != null ? String(item.message) : '';
      if (message === 'undefined' || message === 'null') message = '';
      var rawArgs = item.arguments || item.args || {};
      var toolRaw = item.tool_name || item.tool || '';
      var argsHtml = _hitlPatchArgsHtml(toolRaw, rawArgs, item.login_lines);
      // What is left to say beside the details (KazmaBidi.cardText), and
      // Kazma's warnings about the call: of several calls they were in the
      // chat's card alone.
      var said = window.KazmaBidi && window.KazmaBidi.cardText
        ? window.KazmaBidi.cardText({ message: message, message_note: item.message_note }, toolRaw, rawArgs) : message;
      var saidLines = said ? said.split('\n') : [];
      String(item.jail_note || '').split('\n').forEach(function (line) {
        if (line && saidLines.indexOf(line) === -1) saidLines.push(line);
      });
      var messageLines = saidLines.length ? linesHtml(saidLines.join('\n')) : '';
      message = escapeHtml(message);
      var icon = safeIcon('wrench');
      // Phase 3: semantic clarify/confirm → render per-option buttons
      var _kind = item.kind || 'security';
      if (_kind.indexOf('semantic_') === 0) {
        var _si = (item.items && item.items[0]) || {};
        var _sq = escapeHtml(_si.question || message || (window.kazmaT ? window.kazmaT('chat.needs_clarification', 'Needs clarification') : 'Needs clarification'));
        var _so = (_si.options || []);
        var _st = escapeHtml(_si.tool_call_id || '');
        var _ob = _so.map(function(o) {
          var c = o.id === 'cancel' ? 'btn-danger' : 'btn-primary';
          return '<button class="btn btn-sm ' + c + ' hitl-sem-opt-btn" data-thread-id="' + threadId +
                 '" data-tcid="' + _st + '" data-opt="' + escapeHtml(o.id) + '">' +
                 escapeHtml(o.label || o.id) + '</button>';
        }).join(' ');
        return (
          '<div class="hitl-approval-card" data-thread-id="' + threadId + '" data-interrupt-id="' + interruptId + '" data-gate-id="' + gateId + '">' +
          '  <div class="hitl-approval-header"><span class="hitl-tool-name">❓ ' + escapeHtml(t('chat.clarification_needed', 'Clarification Needed')) + '</span>' +
            (threadId ? '<span class="hitl-thread-id">' + threadId + '</span>' : '') + '</div>' +
          '  <div class="hitl-approval-message" dir="auto">' + _sq + '</div>' +
          '  <div class="hitl-approval-actions">' + _ob + '</div>' +
          '</div>'
        );
      }

      // A forget by text is approved only where its every form is delivered and shown
      // (the chat card, which sends the server's receipt): this panel draws none,
      // so it offers Deny and says where to answer (the high review's L3).
      var forgetCard = Array.isArray(item.card_notes) && item.card_notes.some(function (n) {
        return n && (n.code === 'forget_mentions_forms' || n.code === 'forget_mentions_none');
      });
      // Always-HITL tools (X ToU fail-safes) re-prompt even under YOLO —
      // hide the button so YOLO never reads as "approve once".
      var yoloOk = item.yolo_allowed !== false && !forgetCard;
      var effectCard = (item.effect_card && typeof item.effect_card === 'object') ? item.effect_card : null;
      // An always-ask card names the public action it approves (header and
      // button, catalog chat.hitl_public_<tool>[_btn], the chat card's words):
      // live 2026-10-16 an x_post card was approved as part of reading.
      var publicTitle = '';
      var publicButton = '';
      if (item.always_ask === true && toolRaw) {
        var _ptKey = 'chat.hitl_public_' + toolRaw;
        var _pt = t(_ptKey, '');
        if (_pt && _pt !== _ptKey) {
          publicTitle = _pt;
          publicButton = t(_ptKey + '_btn', t('dashboard.hitl_once', 'Once'));
        }
      }
      return (
        '<div class="hitl-approval-card' + (publicTitle ? ' hitl-public-action' : '') +
          '" data-thread-id="' + threadId + '" data-interrupt-id="' + interruptId + '" data-gate-id="' + gateId + '">' +
        '  <div class="hitl-approval-header">' +
        '    <span class="hitl-tool-name">' +
        (publicTitle ? '📢 ' + escapeHtml(publicTitle) : (icon ? icon + ' ' : '') + toolName) + '</span>' +
        (threadId
          ? '    <span class="hitl-thread-id" title="thread">' + threadId + '</span>'
          : '') +
        '  </div>' +
        (messageLines ? '<div class="hitl-approval-message">' + messageLines + '</div>' : '') +
        '  <div class="hitl-approval-args">' + argsHtml + '</div>' +
        cardNotesHtml(item, !!publicTitle) +
        // What a one-time card takes (why it asked is its notes above):
        // keyed on the card's one-time mark, never on YOLO being off.
        (item.always_ask !== true || forgetCard ? '' :
        '  <div class="hitl-approval-message" dir="auto" style="font-size:0.75rem;">' +
        escapeHtml(t('dashboard.hitl_always_note', 'This card takes a one-time approval only — YOLO cannot skip it.')) +
        '</div>') +
        (forgetCard
          ? '  <div class="hitl-approval-message hitl-forget-in-chat" dir="auto">' +
            escapeHtml(t('dashboard.hitl_forget_in_chat',
              'This forgets memories for good: answer it in the chat, where its card shows every form it forgets.')) +
            '</div>'
          : '') +
        '  <div class="hitl-approval-actions">' +
        // A card that asks before an outside action might repeat an earlier
        // one (effect_journal.repeat_of): its own answers, once, never a grant.
        (effectCard ? effectButtonsHtml(effectCard, threadId) +
          '    <span class="hitl-approval-status" style="display:none;"></span>' +
          '  </div>' +
        '</div>' :
        (forgetCard ? '' :
        '    <button class="btn btn-sm btn-success hitl-approve-btn" data-thread-id="' + threadId + '" data-scope="once">' +
        '      ' + safeIcon('check') + ' ' + (publicButton ? escapeHtml(publicButton) : t('dashboard.hitl_once', 'Once')) +
        '    </button>') +
        // An always-ask tool (X writes) takes a one-time approval only: no
        // "Allow tool" (it approved THIS call; the approve route refuses it).
        (item.always_ask === true || forgetCard ? '' :
        '    <button class="btn btn-sm btn-primary hitl-approve-tool-btn" data-thread-id="' + threadId + '" data-scope="tool" data-tool="' + toolName + '">' +
        '      ' + t('dashboard.hitl_allow_tool', 'Allow tool') +
        '    </button>') +
        (yoloOk
          ? '    <button class="btn btn-sm btn-warning hitl-approve-yolo-btn" data-thread-id="' + threadId + '" data-scope="yolo">' +
            '      ' + t('dashboard.hitl_yolo', 'YOLO') +
            '    </button>'
          : '') +
        '    <button class="btn btn-sm btn-danger hitl-deny-btn" data-thread-id="' + threadId + '">' +
        '      ' + safeIcon('x') + ' ' + t('dashboard.hitl_deny', 'Deny') +
        '    </button>' +
        '    <span class="hitl-approval-status" style="display:none;"></span>' +
        '  </div>' +
        '</div>')
      );
    }).join('');

    list.querySelectorAll('.hitl-approve-btn, .hitl-approve-tool-btn, .hitl-approve-yolo-btn').forEach(function (btn) {
      btn.addEventListener('click', function () {
        submitApproval(
          btn.getAttribute('data-thread-id'),
          true,
          btn,
          btn.getAttribute('data-scope') || 'once',
          btn.getAttribute('data-tool') || ''
        );
      });
    });
    list.querySelectorAll('.hitl-deny-btn').forEach(function (btn) {
      btn.addEventListener('click', function () {
        submitApproval(btn.getAttribute('data-thread-id'), false, btn, 'once', '');
      });
    });
    list.querySelectorAll('.hitl-effect-btn').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var answer = btn.getAttribute('data-answer') || '';
        submitApproval(btn.getAttribute('data-thread-id'), answer === 'again', btn, 'once', '', answer);
      });
    });
    // Phase 3: wire semantic per-option buttons
    list.querySelectorAll('.hitl-sem-opt-btn').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var tid = btn.getAttribute('data-thread-id');
        var tcid = btn.getAttribute('data-tcid');
        var optId = btn.getAttribute('data-opt');
        var card = btn.closest('.hitl-approval-card');
        if (card) card.querySelectorAll('button').forEach(function(b) { b.disabled = true; });
        var act = card ? card.querySelector('.hitl-approval-actions') : null;
        if (act) act.innerHTML = '<span>' + escapeHtml(t('chat.gate_resolving', 'Resolving…')) + '</span>';
        var payload = { action: optId === 'cancel' ? 'deny' : 'approve', scope: 'once', choices: {} };
        // Bind the decision to THIS gate — without interrupt_id a stale card
        // could approve a newly raised, different gate on the same thread.
        var iid = card ? (card.getAttribute('data-interrupt-id') || '') : '';
        var gid = card ? (card.getAttribute('data-gate-id') || '') : '';
        if (iid) payload.interrupt_id = iid;
        if (gid) payload.gate_id = gid;
        payload.choices[tcid] = optId;
        fetch('/api/approve/' + encodeURIComponent(tid), {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        }).then(function (r) {
          // A refused decision (a 4xx/5xx, `ok: false`) went straight to a
          // refresh, as if it had been taken (audit 2026-10-26 AUD-068).
          // Same reading as submitApproval: a gate no longer pending is
          // refreshed away; any other refusal says so, and the next poll
          // brings the card's options back.
          return r.json().catch(function () { return {}; }).then(function (body) {
            body = body || {};
            if (settledRefusal(r.status, body)) {
              var gone = chatGoneText(body);
              if (act) act.innerHTML = '<span class="text-warning">' + linesHtml(gone) + '</span>';
              sayChatGone(gone);
              setTimeout(refreshPending, 4000);
              return;
            }
            if (r.status === 409 || body.reason === 'not_pending') { refreshPending(); return; }
            if (!r.ok || body.ok === false) {
              var why = String(body.error || body.reason || ('HTTP ' + r.status));
              if (act) act.innerHTML = '<span class="text-danger">' +
                escapeHtml(t('chat.gate_failed_retry', 'Failed — retry')) +
                '</span> <span translate="no">' + linesHtml(why) + '</span>';
              return;
            }
            announceAnswered(tid, gid, iid);
            refreshPending();
          });
        })
          .catch(function() { if (act) act.innerHTML = '<span class="text-danger">' + escapeHtml(t('chat.gate_failed_retry', 'Failed — retry')) + '</span>'; });
      });
    });
  }

  /** A repeat card's answers, each a button that sends it (the route checks
   *  it against the card): Send it again / It went out / Skip about an
   *  unknown outcome, Do this one too / No about one done. */
  function effectButtonsHtml(effect, threadId) {
    var unknown = effect.kind === 'unknown';
    var words = {
      again: unknown ? t('chat.hitl_effect_again', 'Send it again') : t('chat.hitl_effect_too', 'Do this one too'),
      went_out: t('chat.hitl_effect_went_out', 'It went out'),
      skip: t('chat.hitl_effect_skip', 'Skip'),
      no: t('chat.hitl_effect_no', 'No'),
    };
    return (Array.isArray(effect.answers) ? effect.answers : []).filter(function (a) {
      return Object.prototype.hasOwnProperty.call(words, a);
    }).map(function (a) {
      var cls = a === 'again' ? 'btn-success' : (a === 'went_out' ? 'btn-primary' : 'btn-danger');
      return '    <button class="btn btn-sm ' + cls + ' hitl-effect-btn" data-thread-id="' + threadId +
        '" data-answer="' + escapeHtml(a) + '">' + escapeHtml(words[a]) + '</button>';
    }).join('');
  }

  async function submitApproval(threadId, approve, btn, scope, tool, effectAnswer) {
    var card = btn.closest('.hitl-approval-card');
    var statusEl = card ? card.querySelector('.hitl-approval-status') : null;
    var buttons = card ? card.querySelectorAll('button') : [];
    scope = scope || 'once';
    tool = tool || '';

    buttons.forEach(function (b) { b.disabled = true; });
    if (statusEl) {
      statusEl.textContent = approve
        ? t('dashboard.hitl_approving', 'Approving…')
        : t('dashboard.hitl_denying', 'Denying…');
      statusEl.style.display = 'inline-block';
    }

    var payload = {
      action: approve ? 'approve' : 'deny',
      scope: scope,
      tool: tool,
    };
    if (effectAnswer) payload.effect_answer = effectAnswer;
    // Bind the decision to THIS gate (stale-card protection, audit M-W1).
    var interruptId = card ? (card.getAttribute('data-interrupt-id') || '') : '';
    var gateId = card ? (card.getAttribute('data-gate-id') || '') : '';
    if (interruptId) payload.interrupt_id = interruptId;
    if (gateId) payload.gate_id = gateId;

    var url = '/api/approve/' + encodeURIComponent(threadId);
    // The window.KazmaApp.setIsThinking calls here and below were removed:
    // nothing defines KazmaApp.setIsThinking, so they never ran (audit
    // 2026-10-26 AUD-081). The card's status line is what says it.

    try {
      var resp = await fetch(url, {
        method: 'POST',
        headers: approvalHeaders(),
        credentials: 'same-origin',
        body: JSON.stringify(payload),
      });
      var body = {};
      try { body = await resp.json(); } catch (eParse) { body = {}; }
      if (resp.status === 409 && body.reason === 'forget_not_shown') {
        // Refused, not resolved: the card is still waiting for its asker in
        // the chat. Say so here; never remove it as if it were answered.
        if (statusEl) {
          statusEl.innerHTML = linesHtml(String(body.error || t('dashboard.hitl_forget_in_chat',
            'This forgets memories for good: answer it in the chat, where its card shows every form it forgets.')));
          statusEl.className = 'hitl-approval-status hitl-status-error';
          statusEl.style.display = 'inline-block';
        }
        buttons.forEach(function (b) { b.disabled = false; });
        return;
      }
      if (settledRefusal(resp.status, body)) {
        // Nothing ran and the card is settled: said here and in a toast,
        // then the card leaves with the refresh.
        var goneText = chatGoneText(body);
        if (statusEl) {
          statusEl.innerHTML = linesHtml(goneText);
          statusEl.className = 'hitl-approval-status hitl-status-denied';
          statusEl.style.display = 'inline-block';
        }
        sayChatGone(goneText);
        setTimeout(function () {
          if (card) card.remove();
          refreshPending();
        }, 4000);
        return;
      }
      if (resp.status === 409 || body.reason === 'not_pending') {
        if (body.running) {
          if (statusEl) {
            statusEl.textContent = t('dashboard.hitl_running', 'Running approved tool…');
            statusEl.className = 'hitl-approval-status';
            statusEl.style.display = 'inline-block';
          }
          if (card) card.remove();
          refreshPending();
          return;
        }
        // Twin/ghost card of a pause already claimed on the other row.
        // Remove it — refreshPending used to redraw live buttons forever.
        if (card) card.remove();
        refreshPending();
        return;
      }
      if (!resp.ok || body.ok === false) {
        var errText = String(body.error || body.reason || ('HTTP ' + resp.status));
        if (statusEl) {
          statusEl.innerHTML =
            (window.KazmaIcons ? KazmaIcons.span('alert') : '') + ' ' + linesHtml(errText) +
            ' <a href="#" class="hitl-dismiss-link" style="margin-inline-start:8px;color:var(--danger);text-decoration:underline;">' +
            t('dashboard.hitl_dismiss', 'Dismiss') + '</a>';
          statusEl.className = 'hitl-approval-status hitl-status-error';
          statusEl.style.display = 'inline-block';
          var dismissLink = statusEl.querySelector('.hitl-dismiss-link');
          if (dismissLink) {
            dismissLink.addEventListener('click', function(e) {
              e.preventDefault();
              if (card) card.remove();
              refreshPending();
            });
          }
        }
        buttons.forEach(function (b) { b.disabled = false; });
        return;
      }
      // Answered: every other surface showing this card waiting (the bell,
      // the chat, another tab) hears it now, not at its next poll (2026-12).
      announceAnswered(threadId, gateId, interruptId);
      if (statusEl) {
        statusEl.textContent = approve
          ? t('dashboard.hitl_approved', 'Approved — running')
          : t('dashboard.hitl_denied', 'Denied');
        statusEl.className = 'hitl-approval-status hitl-status-' + (approve ? 'ok' : 'denied');
        statusEl.style.display = 'inline-block';
      }
      setTimeout(function () {
        if (card) card.remove();
        refreshPending();
      }, 1500);
    } catch (err) {
      if (statusEl) {
        statusEl.innerHTML =
          (window.KazmaIcons ? KazmaIcons.span('alert') : '') + ' ' +
          escapeHtml(String((err && err.message) || err || (window.kazmaT ? window.kazmaT('chat.approval_failed', 'Approval failed') : 'Approval failed'))) +
          ' <a href="#" class="hitl-dismiss-link" style="margin-inline-start:8px;color:var(--danger);text-decoration:underline;">' +
          t('dashboard.hitl_dismiss', 'Dismiss') + '</a>';
        statusEl.className = 'hitl-approval-status hitl-status-error';
        statusEl.style.display = 'inline-block';
        var dismissCatch = statusEl.querySelector('.hitl-dismiss-link');
        if (dismissCatch) {
          dismissCatch.addEventListener('click', function(e) {
            e.preventDefault();
            if (card) card.remove();
            refreshPending();
          });
        }
      }
      buttons.forEach(function (b) { b.disabled = false; });
    }
  }

  // This run's window listeners, removed on leaving the page. A window flag
  // bound them once per tab instead, for good: after leaving the dashboard
  // every resolved gate still fetched /api/pending-approvals from whatever
  // page was open (audit 2026-10-26 AUD-030).
  var _pageListeners = new AbortController();
  // A card answered on this panel, said to the rest of the page and to the
  // other tabs of this browser (the event chat.js sends for its own cards).
  // The panel itself keeps the answered card a moment, saying what was done.
  function announceAnswered(threadId, gateId, interruptId) {
    try {
      window.dispatchEvent(new CustomEvent('kazma:hitl-resolved', { detail: {
        thread_id: threadId || '', gate_id: gateId || '', interrupt_id: interruptId || '',
        source: 'approvals-panel',
      } }));
    } catch (eEv) { /* no CustomEvent: the other surfaces catch up at their poll */ }
    try {
      localStorage.setItem('kazma:hitl-resolved', String(Date.now()));
    } catch (eLs) { /* blocked storage: this tab only */ }
  }

  function _bindHitlResolvedRefresh() {
    var opts = { signal: _pageListeners.signal };
    window.addEventListener('kazma:hitl-resolved', function (ev) {
      if (ev && ev.detail && ev.detail.source === 'approvals-panel') return;
      refreshPending();
    }, opts);
    window.addEventListener('storage', function (ev) {
      if (ev && ev.key === 'kazma:hitl-resolved') refreshPending();
    }, opts);
  }
  _bindHitlResolvedRefresh();

  function teardown() {
    _stopPolling();
    try { _pageListeners.abort(); } catch (e) { /* already aborted */ }
  }

  async function refreshPending() {
    try {
      var resp = await fetch('/api/pending-approvals', { credentials: 'same-origin' });
      if (!resp.ok) return;
      var data = await resp.json();
      renderApprovals(data.pending || []);
    } catch (err) {
      // Silently ignore — will retry on next poll
    }
  }

  function initHitlApproval() {
    var clearBtn = document.getElementById('hitl-clear-all-btn');
    if (clearBtn && !clearBtn.dataset.wired) {
      clearBtn.dataset.wired = 'true';
      clearBtn.textContent = t('dashboard.clear_all', 'Clear All');
      clearBtn.addEventListener('click', async function () {
        var msg = t('dashboard.clear_all_confirm', 'Clear all pending approvals?');
        var ok = window.kazmaConfirm
          ? await window.kazmaConfirm({ title: t('dashboard.clear_all', 'Clear All'), message: msg, danger: true, confirmText: t('dashboard.clear_all', 'Clear All') })
          : await window.confirm(msg);
        if (!ok) return;
        clearBtn.disabled = true;
        try {
          await window.kazmaSave('/api/pending-approvals/clear', { method: 'POST', credentials: 'same-origin' });
        } catch (e) {}
        clearBtn.disabled = false;
        refreshPending();
      });
    }

    refreshPending();
    _startPolling();
  }

  // Leaving the page stops the poller and the listeners. Added to the leave
  // hooks: dashboard.js on the same page used to overwrite them.
  window.kazmaAddLeaveHook(teardown);

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initHitlApproval);
  } else {
    initHitlApproval();
  }
  // window.KazmaHITL and window.__hitl_approval__ had no reader anywhere;
  // removed (audit 2026-10-26 AUD-081).
})();
