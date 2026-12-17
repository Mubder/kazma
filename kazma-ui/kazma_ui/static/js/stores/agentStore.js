/**
 * Central Alpine.js Reactive Store & WebSocket Client Manager for Kazma Agent Telemetry.
 *
 * Exposes `Alpine.store('agent')` to drive chat UI templates, "Kazma is Thinking..." status,
 * active tool execution badges, and HITL approval dialogs reactively.
 *
 * CRITICAL CONTRACT with chat.js:
 *   - beginTurn()  → Stop button / input lock for the current turn
 *   - endTurn()    → ALWAYS released on idle / error / stream_end
 *   - pauseForApproval() → HITL card visible; input locked for approval only
 * The socket is receive-only: turns are sent over SSE and approved, stopped,
 * steered and aborted over HTTP by chat.js; the socket paints the frames of
 * turns this tab watches (AUD-026 removed its send path, 2026-09-30).
 */

/**
 * What every page site that builds an approval card carries of it beside its
 * tool and arguments: its notes (a forget by text's forms above all), their
 * language, the jail note and what its message says beyond the call
 * (message_note) -- the page's one copy of kazma_core
 * safety/card_notes.py ``card_fields``. *sources*, best first (a frame, then
 * its data). The socket's two pause frames and the chat's recovered card
 * built the card from a fixed list without them: a forget card drew no
 * form, fetched no receipt, and every Approve was refused (the xhigh review
 * of c0e526477). Read by chat.js too (loaded after this file).
 */
function kazmaCardFields() {
  const out = {};
  for (let i = 0; i < arguments.length; i++) {
    const card = arguments[i];
    if (!card || typeof card !== 'object') continue;
    if (!out.card_notes && Array.isArray(card.card_notes)) {
      const notes = card.card_notes.filter((n) => n && typeof n === 'object');
      if (notes.length) out.card_notes = notes;
    }
    if (!out.card_lang && card.card_lang) out.card_lang = String(card.card_lang);
    if (!out.jail_note && typeof card.jail_note === 'string' && card.jail_note) out.jail_note = card.jail_note;
    // "" counts: the message says nothing beyond the call.
    if (out.message_note === undefined && typeof card.message_note === 'string') out.message_note = card.message_note;
  }
  return out;
}
window.kazmaCardFields = kazmaCardFields;

function registerAgentStore() {
  function _ti(key, fallback) {
    const m = window.CHAT_I18N || {};
    const v = m[key];
    return (v != null && String(v) !== '') ? String(v) : (fallback || key);
  }
  function _budgetSuffix(data, frame) {
    const src = Object.assign({}, frame || {}, data || {});
    const iter = src.iteration;
    const maxI = src.max_iterations;
    if (iter == null || maxI == null || maxI === '') return '';
    return ' · ' + iter + '/' + maxI;
  }
  function _tiFmt(key, fallback, vars) {
    let s = _ti(key, fallback);
    if (vars) {
      Object.keys(vars).forEach((k) => {
        s = s.replace(new RegExp('\\{' + k + '\\}', 'g'), String(vars[k]));
      });
    }
    return s;
  }

  /** Localize server/EN CoT status lines for Arabic (and structured step codes). */
  function _localizeStatus(raw, data) {
    const msg = String(raw || '').trim();
    const d = data || {};
    const step = String(d.step || '').toLowerCase();
    const tool = String(d.tool || d.tool_name || '').trim();
    const scope = String(d.scope || '').trim() || 'tool';
    const nTools = Array.isArray(d.tools) ? d.tools.length : 0;

    if (step === 'preparing' || /^preparing to execute\b/i.test(msg)) {
      // A count in its plural form (window.kazmaCount, base.html): "1 tools"
      // and "{n} أدوات" for every number were the one-form label's.
      const mN = msg.match(/preparing to execute\s+(\d+)\s+tools?/i);
      if (mN) return window.kazmaCount('chat.preparing_n_tools', Number(mN[1]));
      if (/^\d+\s+tools?$/i.test(tool) || (nTools > 1 && !tool)) {
        const n = nTools > 1 ? nTools : Number((tool.match(/^(\d+)/) || [])[1]) || 0;
        return window.kazmaCount('chat.preparing_n_tools', n);
      }
      const tname = tool || (msg.replace(/^preparing to execute\s+/i, '').replace(/\.{2,}$/, '').trim()) || 'tool';
      if (/^\d+\s+tools?$/i.test(tname)) {
        return window.kazmaCount('chat.preparing_n_tools', Number((tname.match(/^(\d+)/) || [])[1]) || 0);
      }
      return _tiFmt('preparing_tool', 'Preparing to execute {tool}…', { tool: tname });
    }
    if (step === 'resuming' || /resuming graph execution/i.test(msg) || /resuming execution/i.test(msg)) {
      return /graph/i.test(msg)
        ? _ti('resuming_graph', 'Resuming graph execution…')
        : _ti('resuming_execution', 'Resuming execution…');
    }
    if (/processing approval/i.test(msg)) {
      return _ti('processing_approval', 'Processing approval…');
    }
    if (/approval completed successfully/i.test(msg)) {
      return _ti('approval_complete', 'Approval completed successfully!');
    }
    if (/continuing after deny/i.test(msg)) {
      return _ti('continuing_after_deny', 'Continuing after deny…');
    }
    const afterAppr = msg.match(/running after\s+(\w+)\s+approval/i);
    if (afterAppr) {
      return _tiFmt('running_after_approval', 'Running after {scope} approval…', {
        scope: afterAppr[1] || scope,
      });
    }
    const still = msg.match(/still working after approval\s*\((\d+)\s*s\)/i);
    if (still) {
      return _tiFmt('still_working_approval', 'Still working after approval ({s}s)…', {
        s: still[1],
      });
    }
    const stillWork = msg.match(/still working\s*…?\s*\((\d+)\s*s\)/i);
    if (stillWork) {
      return _tiFmt('still_working_sec', 'Still working… ({s}s)', {
        s: stillWork[1],
      });
    }
    const runTool = msg.match(/^running\s+(.+?)\s*[.…]*$/i);
    if (runTool && !/after/i.test(msg)) {
      return _tiFmt('running_tool', 'Running {tool}…', { tool: runTool[1] });
    }
    return msg;
  }

  Alpine.store('agent', {
    // ── Reactive State Properties ───────────────────────────
    isThinking: false,
    statusMessage: _ti('thinking', 'Kazma is thinking…'),
    activeNode: '',
    activeTool: null, // { name: string, status: string, inputs: object|null, result: string|null, error: string|null }
    pendingApproval: null, // { thread_id: string, tool: string, args: object, tools: array, message: string }
    messages: [],
    sessionId: null,
    connectionStatus: 'disconnected',

    // ── Internal Socket Handles ──────────────────────────────
    _socket: null,
    _reconnectTimer: null,
    _reconnectDelay: 1000,
    _maxReconnectDelay: 16000,
    /** True while the watched turn runs (set by its status frames on this bus). */
    _turnActive: false,
    /** True when we close the socket on purpose (session switch / reconnect). */
    _intentionalClose: false,
    /** Last telemetry frame received (ms epoch) — feeds the liveness ticker. */
    _lastFrameAt: 0,
    /** Turn Delivery V2: seq tracker for the current connection. */
    _cursor: null,
    /** Liveness ticker started once (worker-backed, throttle-immune). */
    _livenessStarted: false,
    _livenessWorker: null,
    _livenessUrl: null,
    _livenessTimer: null,

    // ── UI bridge helpers ────────────────────────────────────
    _chat() {
      return window.KazmaChat || null;
    },
    _applyTurnEvent(ev) {
      try {
        if (window.KazmaChat && typeof window.KazmaChat.applyTurnEvent === 'function') {
          return window.KazmaChat.applyTurnEvent(ev);
        }
      } catch (e) { /* projector optional */ }
      return false;
    },
    _frameTurnId(data, frame) {
      return String((data && data.turn_id) || (frame && frame.turn_id) || '');
    },
    _isSupersededFrame(data, frame) {
      const chat = window.KazmaChat;
      if (!chat) return false;
      const type = frame && frame.type;
      const statusVal = (frame && frame.status) || (data && data.status);
      // HITL must always paint — dropping paused_for_approval left the
      // card only on Dashboard (2026-09-02).
      if (type === 'hitl' || type === 'approval_required' || type === 'approval_needed'
          || statusVal === 'paused_for_approval') {
        return false;
      }
      const tid = this._frameTurnId(data, frame);
      if (tid && typeof chat.isRetiredTurn === 'function' && chat.isRetiredTurn(tid)) {
        return true;
      }
      const live = type === 'token' || type === 'llm_delta' || type === 'done'
        || type === 'turn_complete' || type === 'status' || type === 'status_update'
        || type === 'tool_start' || type === 'tool_lifecycle';
      if (!tid && live && typeof chat.hasRetiredTurns === 'function' && chat.hasRetiredTurns()) {
        return true;
      }
      return false;
    },
    _progress(step) {
      const chat = this._chat();
      if (chat && typeof chat.logProgress === 'function') chat.logProgress(step);
    },
    _endTurn() {
      this.isThinking = false;
      this.activeNode = '';
      this.activeTool = null;
      // Server always emits idle after a graph pause so the thinking spinner
      // clears — but if HITL is still waiting, keep the approval lock. Check
      // BOTH the store card (pendingApproval) and an active inline card in the
      // message stream: renderHitlCard clears pendingApproval to hide the
      // bottom card, so pendingApproval alone no longer signals a pending
      // approval (incident 2026-08-16 dedup).
      const chat = this._chat();
      // Document truth, not a DOM scan: a fossil card with live-looking
      // buttons must not keep the approval lock on after the gate settled,
      // and a genuinely pending gate must hold it even if its card has not
      // painted yet. Falls back to the DOM predicate for cached clients.
      const liveGate = !!(chat && typeof chat.hasLiveGate === 'function' && chat.hasLiveGate());
      if (liveGate) {
        this._turnActive = false;
        if (chat && typeof chat.pauseForApproval === 'function') {
          chat.pauseForApproval(this.pendingApproval);
        }
        return false;
      }
      this._turnActive = false;
      if (chat && typeof chat.endTurn === 'function') chat.endTurn();
      return true;
    },
    /** A turn ends once. Its end arrives as `done` and again as
     *  `turn_complete`; the second one ended the NEXT turn when a message was
     *  sent between them: that turn ran on with no Stop (2026-12-16). */
    _endTurnOnce(turnId) {
      const id = String(turnId || '');
      this._endedTurns = this._endedTurns || [];
      if (id && this._endedTurns.indexOf(id) !== -1) return;
      if (this._endTurn() && id) {
        this._endedTurns.push(id);
        if (this._endedTurns.length > 50) this._endedTurns.shift();
      }
    },
    _pauseForApproval(approval) {
      this.isThinking = false;
      this.activeTool = null;
      this._turnActive = false;
      // The question this tab is waiting on; chat.js holds the input lock on
      // it. There is no second card: TurnView paints the inline bubble; the
      // Alpine strip is gone (HITL_VIEW_MODEL C).
      this.pendingApproval = approval;
      const chat = this._chat();
      if (chat && typeof chat._hitlApproval === 'function') {
        chat._hitlApproval(approval);
        return;
      }
      if (chat && typeof chat.pauseForApproval === 'function') {
        chat.pauseForApproval(approval);
      }
    },
    _resetTurnState() {
      this._turnActive = false;
      this.isThinking = false;
      this.activeNode = '';
      this.activeTool = null;
      this.pendingApproval = null;
      this.statusMessage = _ti('thinking', 'Kazma is thinking…');
    },


    // ── Connection Lifecycle ─────────────────────────────────
    /**
     * Turn Delivery V2 liveness ticker.
     *
     * Runs inside a Web Worker when available: Chrome's intensive throttling
     * clamps PAGE timers to ≤1/min in tabs hidden >5 min, but WORKER timers
     * are never throttled. Dead-socket detection therefore keeps its 5s
     * cadence regardless of tab state — replacing the old in-page watchdog
     * whose detection latency balloled exactly when the tab was hidden.
     * (The server also protocol-pings; this catches the black-holed-socket
     * case where neither side notices until it tries to talk.)
     */
    _startLivenessTicker() {
      if (this._livenessStarted) return;
      this._livenessStarted = true;
      const tick = () => { try { this._livenessCheck(); } catch (e) { /* never throw */ } };
      if (typeof Worker !== 'undefined') {
        try {
          const src = 'setInterval(function(){postMessage(0)},5000);';
          const blob = new Blob([src], { type: 'text/javascript' });
          this._livenessUrl = URL.createObjectURL(blob);
          const w = new Worker(this._livenessUrl);
          w.onmessage = tick;
          this._livenessWorker = w;
          return;
        } catch (e) { /* CSP / no workers — fall through */ }
      }
      this._livenessTimer = setInterval(tick, 5000);
    },

    /**
     * End the liveness ticker (disconnect). Soft navigation runs this file
     * again on every Chat visit and registers a new store; the old store's
     * worker was never terminated, so every visit left one Web Worker
     * ticking for good (audit 2026-10-26 AUD-030). connect() starts it again.
     */
    _stopLivenessTicker() {
      if (this._livenessWorker) {
        try { this._livenessWorker.terminate(); } catch (e) { /* already gone */ }
        this._livenessWorker = null;
      }
      if (this._livenessUrl) {
        try { URL.revokeObjectURL(this._livenessUrl); } catch (e) { /* ignore */ }
        this._livenessUrl = null;
      }
      if (this._livenessTimer) {
        clearInterval(this._livenessTimer);
        this._livenessTimer = null;
      }
      this._livenessStarted = false;
    },

    /** Page-context liveness action (invoked from worker ticks). */
    _livenessCheck() {
      if (!this._turnActive || !this._socket) return;
      if (this._socket.readyState !== WebSocket.OPEN) return;
      const silentFor = Date.now() - (this._lastFrameAt || 0);
      if (silentFor < 45000) return; // server heartbeats ≤15s during turns
      console.warn(
        '[AgentStore] Liveness: no frames for ' +
          Math.round(silentFor / 1000) + 's during an active turn; reconnecting'
      );
      // The turn keeps running server-side (detached + journaled); on
      // reconnect the ?last_seq= handshake replays everything missed.
      this._intentionalClose = false;
      this._closeSocket();
      this._scheduleReconnect();
    },

    async connect(sessionId) {
      if (!sessionId) return;
      // A chat that was deleted, or moved under another id, is not bound or
      // connected to again (its socket was closed saying so).
      if (this._goneSession === sessionId) return;
      this._startLivenessTicker();
      if (this.sessionId === sessionId && this._socket && this._socket.readyState === WebSocket.OPEN) {
        return;
      }
      // Already connecting to the same session — avoid close/reopen thrash.
      if (
        this.sessionId === sessionId &&
        this._socket &&
        this._socket.readyState === WebSocket.CONNECTING
      ) {
        return;
      }

      // Switching sessions must never inherit a stuck turn from the previous one.
      if (this.sessionId && this.sessionId !== sessionId) {
        this._resetTurnState();
        const chat = this._chat();
        if (chat && typeof chat.endTurn === 'function') chat.endTurn();
      }

      this.sessionId = sessionId;
      // Intentional close for reconnect/switch — do not treat as a drop that
      // starts the SessionStore poller (that caused chat blink every 2s).
      this._intentionalClose = true;
      this._closeSocket();
      const attempt = this._connectionAttempt = (this._connectionAttempt || 0) + 1;
      // A socket observes only an existing tenant-owned shell. Creation is
      // HTTP, inside the authentication/tenant/CSRF middleware, and stays out
      // of the sidebar until a first message makes the shell durable.
      let bindStatus = 0;
      try {
        const bound = await fetch('/api/chat/sessions', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ session_id: sessionId }),
        });
        bindStatus = bound.status;
        if (!bound.ok) throw new Error(`Session unavailable (${bound.status})`);
      } catch (err) {
        if (attempt !== this._connectionAttempt) return;
        this.connectionStatus = 'disconnected';
        this._intentionalClose = false;
        console.warn('[AgentStore] Could not bind telemetry session:', err);
        if (![400, 401, 403, 404].includes(bindStatus)) this._scheduleReconnect();
        return;
      }
      if (attempt !== this._connectionAttempt || this.sessionId !== sessionId) return;
      // Turn Delivery V2: fresh seq tracker per connection + resume cursor.
      // The persisted cursor tells the server where we stopped reading; its
      // journal replays everything after it on accept.
      this._cursor = (window.KazmaDeliveryCursor || {
        createTracker: () => ({ observeSeq: () => 'dupe', last: () => null, reset: () => {} }),
        loadPersisted: () => 0,
        persist: () => {},
      }).createTracker();
      const cursorSeq = window.KazmaDeliveryCursor
        ? KazmaDeliveryCursor.loadPersisted(sessionId)
        : 0;

      const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      const wsUrl =
        `${protocol}//${window.location.host}/ws/chat/${encodeURIComponent(sessionId)}` +
        (cursorSeq > 0 ? `?last_seq=${encodeURIComponent(cursorSeq)}` : '');

      // Auth via the same-origin kazma-session cookie, which the browser sends
      // automatically on the WS handshake (+ loopback trust for localhost).
      // The old meta-tag / ?token= path was removed: it leaked the bearer
      // token into page source, proxy logs, history, and referrer headers
      // (audit MED #6).

      this.connectionStatus = 'connecting';
      try {
        this._socket = new WebSocket(wsUrl);
      } catch (err) {
        console.error('[AgentStore] Failed creating WebSocket:', err);
        this._intentionalClose = false;
        this._scheduleReconnect();
        return;
      }

      this._socket.onopen = () => {
        this._intentionalClose = false;
        this.connectionStatus = 'connected';
        this._reconnectDelay = 1000;
        if (this._reconnectTimer) {
          clearTimeout(this._reconnectTimer);
          this._reconnectTimer = null;
        }
        console.log(`[AgentStore] Connected to telemetry bus: ${sessionId}`);
      };

      this._socket.onmessage = (evt) => {
        try {
          const frame = JSON.parse(evt.data);
          this.handleSocketMessage(frame);
        } catch (err) {
          console.warn('[AgentStore] Malformed WS frame received:', evt.data, err);
        }
      };

      this._socket.onerror = (err) => {
        console.warn('[AgentStore] WebSocket transport error:', err);
      };

      this._socket.onclose = (evt) => {
        this.connectionStatus = 'disconnected';
        const code = evt ? evt.code : 0;
        const reason = evt ? evt.reason : '';
        const intentional = !!this._intentionalClose;
        this._intentionalClose = false;
        console.warn(`[AgentStore] Telemetry socket closed for session ${sessionId} (code=${code}, reason=${reason || 'none'})`);

        if (code === 4403 && (reason === 'deleted' || reason === 'moved')) {
          // The chat is gone: nothing binds or connects to it again, and the
          // page says so at its next message. A chat app's chat, named by its
          // sender, begins again with its next message.
          if (String(sessionId).indexOf('gw-') !== 0) this._goneSession = sessionId;
          this._endTurn();
          return;
        }

        // Unexpected drop mid-turn: reconcile with server truth (resync paints
        // the durable result or keeps waiting — the reconnect handshake replays
        // the journal).
        if (!intentional && this._turnActive) {
          this._endTurn();
          try {
            if (window.KazmaChat && typeof window.KazmaChat.resync === 'function' && this.sessionId) {
              window.KazmaChat.resync('ws-drop');
            }
          } catch (e) { /* ignore */ }
        }

        if (code === 4003) {
          console.warn('[AgentStore] WebSocket connection rejected (4003 Unauthorized). Pausing auto-reconnect.');
          try {
            const chat = this._chat();
            if (chat && typeof chat.appendErrorMessage === 'function') {
              chat.appendErrorMessage(_ti('ws_login_expired',
                'Live updates stopped: your sign-in expired. Refresh the page.'));
            }
          } catch (e) { /* ignore */ }
          this._endTurn();
          return;
        }

        if (!intentional) {
          this._scheduleReconnect();
        }
      };
    },

    disconnect() {
      this._connectionAttempt = (this._connectionAttempt || 0) + 1;
      this._intentionalClose = true;
      this._closeSocket();
      this._stopLivenessTicker();
      this._resetTurnState();
      this.sessionId = null;
      this.connectionStatus = 'disconnected';
    },

    _closeSocket() {
      if (this._reconnectTimer) {
        clearTimeout(this._reconnectTimer);
        this._reconnectTimer = null;
      }
      if (this._socket) {
        this._socket.onopen = null;
        this._socket.onmessage = null;
        this._socket.onerror = null;
        this._socket.onclose = null;
        if (this._socket.readyState === WebSocket.OPEN || this._socket.readyState === WebSocket.CONNECTING) {
          this._socket.close();
        }
        this._socket = null;
      }
    },

    _scheduleReconnect() {
      if (this._reconnectTimer) return;
      this._reconnectTimer = setTimeout(() => {
        this._reconnectTimer = null;
        this._reconnectDelay = Math.min(this._reconnectDelay * 2, this._maxReconnectDelay);
        if (this.sessionId) {
          console.log(`[AgentStore] Reconnecting to WS session ${this.sessionId}...`);
          this.connect(this.sessionId);
        }
      }, this._reconnectDelay);
    },

    // ── Deterministic Dual-Schema Event Dispatcher ────────────
    handleSocketMessage(frame) {
      if (!frame || !frame.type) return;

      const type = frame.type;
      const data = frame.data || {};

      // Liveness bookkeeping: any frame proves the socket is alive.
      this._lastFrameAt = Date.now();

      // ── Turn Delivery V2: cursor bookkeeping ─────────────────────
      // Every journaled frame carries a monotonic per-thread seq. Track it,
      // persist for the next reconnect's ?last_seq= handshake, and treat a
      // GAP as an immediate resync trigger — never wait for a terminal.
      if (frame.seq != null && this.sessionId) {
        const verdict = this._cursor
          ? this._cursor.observeSeq(frame.seq)
          : 'dupe';
        if (window.KazmaDeliveryCursor) {
          KazmaDeliveryCursor.persist(this.sessionId, frame.seq);
        }
        if (verdict === 'gap') {
          console.warn('[AgentStore] Seq gap at seq=' + frame.seq + ' — resyncing');
          try {
            if (window.KazmaChat && typeof window.KazmaChat.resync === 'function') {
              window.KazmaChat.resync('seq-gap');
            }
          } catch (e) { /* ignore */ }
        }
      }

      // Mid-turn send retired the previous turn_id. Old WS tokens/done
      // must not resurrect `_turnActive`, arm the watchdog, or paint
      // the first bubble (seq tracking above still runs).
      if (type !== 'resumed' && type !== 'pong' && type !== 'ping'
          && this._isSupersededFrame(data, frame)) {
        return;
      }

      // Keep chat.js idle-watchdog armed on any live frame
      try {
        if (window.KazmaChat && typeof window.KazmaChat.noteTurnActivity === 'function') {
          if (type !== 'pong' && type !== 'ping') window.KazmaChat.noteTurnActivity();
        }
      } catch (e) { /* ignore */ }

      // Hidden-tab awareness (plan P4): badge the title while a turn runs
      // in a background tab; fire a desktop Notification on terminal.
      try {
        const V = window.KazmaTurnVisibility;
        if (V) {
          if (type === 'token' || type === 'llm_delta' || type === 'status_update' ||
              type === 'status' || type === 'tool_start' || type === 'tool_lifecycle') {
            V.noteActivity(type === 'token' || type === 'llm_delta' ? 'token' : 'tool',
                           data.tool_name || '');
          } else if (type === 'done' || type === 'turn_complete') {
            const summary = (data && data.content) ? String(data.content) : '';
            V.endTurn(summary.length > 120 ? summary.slice(0, 117) + '\u2026' : summary);
          }
        }
      } catch (e) { /* visibility UX is best-effort */ }

      // Both SSE and WS mutate the same in-memory TurnDocument. Seq-dedup
      // in applyEvent is the dual-paint guard (Law 3). Do not skip frames
      // based on a live-SSE flag — a missed WS-only HITL card is worse.

      // Structured resume handshake (V2) — replaces the old prose frame +
      // regex matching ("Reconnected — previous turn still running…").
      if (type === 'resumed') {
        const r = data || {};
        console.log(
          '[AgentStore] Resumed: from=' + r.from + ' to=' + r.to +
          ' count=' + r.count + ' gap=' + !!r.gap + ' running=' + !!r.running
        );
        if (r.gap) {
          // Cursor predates journal retention — snapshot resync is the only
          // correct recovery; replay would be silently partial. Reading
          // resumes at the head the server named (`to`): the journal restarts
          // at seq 1 on a server restart, and keeping the old saved cursor
          // sent the same `?last_seq=` -- the same gap -- on every reconnect.
          if (window.KazmaDeliveryCursor && typeof KazmaDeliveryCursor.adoptHead === 'function') {
            KazmaDeliveryCursor.adoptHead(this.sessionId, r.to, this._cursor);
          }
          try {
            if (window.KazmaChat && typeof window.KazmaChat.resync === 'function') {
              window.KazmaChat.resync('resume-gap');
            }
          } catch (e) { /* ignore */ }
        } else if (r.to != null) {
          // Seed past the replay window: the server may legitimately skip
          // non-resumable frames (command confirmations) inside it, and the
          // tracker must not read those skips as gaps. Everything <= to is
          // accounted for; real gaps after head are still detected.
          if (this._cursor && this._cursor.seed) this._cursor.seed(Number(r.to));
          if (window.KazmaDeliveryCursor && this.sessionId) {
            KazmaDeliveryCursor.persist(this.sessionId, Number(r.to));
          }
          // Turns that ended after the cursor are not replayed (their frames
          // re-ran a drawn reply: "working" again, or no answer); the page
          // reads them from /messages.
          if (Number(r.ended) > 0) {
            try {
              if (window.KazmaChat && typeof window.KazmaChat.resync === 'function') {
                window.KazmaChat.resync('resume-ended');
              }
            } catch (e) { /* ignore */ }
          }
        }
        if (r.running) {
          this.isThinking = true;
          this._turnActive = true;
          this.statusMessage = _ti('thinking', 'Kazma is thinking…');
          try {
            if (window.KazmaChat && typeof window.KazmaChat.noteTurnActivity === 'function') {
              window.KazmaChat.noteTurnActivity();
            }
          } catch (e) { /* ignore */ }
        }
        return;
      }

      switch (type) {
        case 'user_message': {
          // Another tab or device asked a question on this thread; the
          // server fans it out before the reply's first frame so this tab
          // opens a new block for it (chat.beginObservedTurn drops our own
          // sends). Replayed copies are history -- a reload has the row.
          if (frame.replay || data.replay) break;
          const chat = this._chat();
          if (chat && typeof chat.beginObservedTurn === 'function') {
            try { chat.beginObservedTurn(data); } catch (e) { /* never break the socket */ }
          }
          break;
        }

        case 'context_compacted': {
          // Context-integrity S3-1: same chip as the SSE path (streaming.js),
          // mirrored here for WS telemetry frames.
          try {
            if (window.KazmaChat && typeof window.KazmaChat.showContextCompacted === 'function') {
              // The chip is one per turn: name the turn wherever the frame does.
              const compacted = Object.assign({}, data || frame || {});
              if (!compacted.turn_id && frame && frame.turn_id) compacted.turn_id = frame.turn_id;
              window.KazmaChat.showContextCompacted(compacted);
            } else if (window.showToast) {
              window.showToast('🗜️ ' + ((data && data.detail) || _ti('context_compacted', 'Earlier context was compacted')), 'info', 6000);
            }
          } catch (e) { /* ignore */ }
          break;
        }

        case 'task_plan': {
          // The same plan card as the stream. One part; a later frame replaces it.
          const chat = this._chat();
          if (chat && typeof chat.applyJournalFrame === 'function') {
            const plan = Object.assign({}, data || {});
            if (plan.seq == null && frame && frame.seq != null) plan.seq = frame.seq;
            if (!plan.turn_id && frame && frame.turn_id) plan.turn_id = frame.turn_id;
            try { chat.applyJournalFrame('task_plan', plan); } catch (e) { /* never break the socket */ }
          }
          break;
        }

        case 'thinking': {
          // The model's thinking text: the same painter as the stream
          // (chat.applyJournalFrame -> the turn's `thinking` block), never
          // the answer. The seq makes the stream's copy and this one one.
          const chat = this._chat();
          if (chat && typeof chat.applyJournalFrame === 'function') {
            const thought = Object.assign({}, data || {});
            if (thought.seq == null && frame && frame.seq != null) thought.seq = frame.seq;
            if (!thought.turn_id && frame && frame.turn_id) thought.turn_id = frame.turn_id;
            if (!thought.content && frame && frame.content) thought.content = frame.content;
            try { chat.applyJournalFrame('thinking', thought); } catch (e) { /* never break the socket */ }
          }
          break;
        }

        case 'memory_explain': {
          // The memory the turn was shown: the same painter as the stream
          // (chat.applyJournalFrame -> the turn's `memory` row).
          const chat = this._chat();
          if (chat && typeof chat.applyJournalFrame === 'function') {
            try { chat.applyJournalFrame('memory_explain', data || frame || {}); } catch (e) { /* never break the socket */ }
          }
          break;
        }

        case 'status':
        case 'status_update': {
          const statusVal = frame.status || data.status;
          if (statusVal === 'thinking') {
            this.isThinking = true;
            this._turnActive = true;
            // Prefer server heartbeat message ("Still working… (45s)") when present
            this.statusMessage = (data && data.message)
              ? String(data.message)
              : _ti('thinking', 'Kazma is thinking…');
            this.statusMessage += _budgetSuffix(data, frame);
            if (frame.active_node || data.active_node) this.activeNode = frame.active_node || data.active_node;
            this._progress({
              kind: 'status',
              title: this.statusMessage,
              state: 'running',
            });
            // (V2) Reconnect delivery is owned by the structured 'resumed'
            // handshake + journal replay — no prose matching here.
          } else if (statusVal === 'routing_node') {
            this.isThinking = true;
            this._turnActive = true;
            this.activeNode = frame.active_node || data.active_node || 'Supervisor';
            this.statusMessage = _tiFmt('routing', 'Routing: {node}', { node: this.activeNode })
              + _budgetSuffix(data, frame);
            this._progress({
              kind: 'plan',
              title: _tiFmt('routing_arrow', 'Routing → {node}', { node: this.activeNode })
                + _budgetSuffix(data, frame),
              state: 'running',
            });
          } else if (statusVal === 'synthesizing') {
            // The graph finished tool execution and is now composing the
            // final answer. Keep the thinking indicator alive so the user
            // doesn't see "Done 0s" during the gap between tool completion
            // and the backfilled response text arriving.
            this.isThinking = true;
            this._turnActive = true;
            this.statusMessage = _ti('synthesizing', 'Composing response…');
            this._progress({
              kind: 'status',
              title: _ti('synthesizing', 'Composing response…'),
              state: 'running',
            });
          } else if (statusVal === 'paused_for_approval') {
            // Replayed frames are history — a settled approval's retained
            // status frame must not flash the fallback card on refresh
            // (2026-09-03). The registry reconciler paints real pending.
            if (frame.replay || data.replay) break;
            this._progress({
              kind: 'status',
              title: _ti('waiting_approval', 'Waiting for approval'),
              detail: frame.tool || data.tool || data.message || '',
              state: 'info',
            });
            this._pauseForApproval(Object.assign({
              thread_id: frame.thread_id || data.thread_id || this.sessionId,
              tool: frame.tool || data.tool || '',
              args: frame.args || data.args || {},
              tools: frame.tools || data.tools || [],
              message: frame.message || data.message || '',
              interrupt_id: frame.interrupt_id || data.interrupt_id || '',
              // kind/items drive the semantic clarify/confirm option cards
              // in chat.js — dropping them degraded every WS approval to a
              // generic Approve/Deny (SSE passed them through correctly).
              kind: frame.kind || data.kind || '',
              items: frame.items || data.items || null,
              yolo_allowed: frame.yolo_allowed !== undefined
                ? frame.yolo_allowed
                : (data.yolo_allowed !== undefined ? data.yolo_allowed : undefined),
              always_ask: frame.always_ask === true || data.always_ask === true,
            }, kazmaCardFields(frame, data)));
          } else if (statusVal === 'idle') {
            // Do not finalize a still-streaming turn: journaled idle fans
            // out while SSE tokens are still flowing. done/turn_complete
            // is the terminal.
            var stIdle = window.KazmaChat && typeof window.KazmaChat.turnStatus === 'function'
              ? window.KazmaChat.turnStatus()
              : '';
            if (stIdle !== 'streaming') this._endTurn();
          }
          break;
        }

        case 'tool_start':
        case 'tool_lifecycle': {
          this.isThinking = true;
          this._turnActive = true;
          const toolStatus = frame.status || data.status || 'tool_running';
          const tName = frame.tool_name || data.tool_name || 'tool';
          if (type === 'tool_start' || toolStatus === 'tool_running') {
            this.activeTool = {
              name: tName,
              status: 'running',
              inputs: frame.input || data.inputs || null,
              result: null,
              error: null,
            };
            let detail = '';
            try {
              const raw = this.activeTool.inputs;
              detail = typeof raw === 'string' ? raw : JSON.stringify(raw || {});
            } catch (e) {
              detail = String(this.activeTool.inputs || '');
            }
            this._progress({
              kind: 'tool',
              title: tName,
              detail: detail || '',
              state: 'running',
            });
            this.statusMessage = _tiFmt('running_tool', 'Running {tool}…', { tool: tName });
          } else if (toolStatus === 'tool_completed') {
            if (this.activeTool) {
              this.activeTool.status = 'completed';
              this.activeTool.result = frame.output || data.result || 'Done';
            }
            this._progress({
              kind: 'tool',
              title: tName,
              detail: String(frame.output || data.result || ''),
              state: 'done',
            });
          } else if (toolStatus === 'tool_failed') {
            if (this.activeTool) {
              this.activeTool.status = 'failed';
              this.activeTool.error = frame.output || data.error || 'Execution failed';
            }
            this._progress({
              kind: 'tool',
              title: tName,
              detail: String(frame.output || data.error || 'failed'),
              state: 'failed',
            });
          }
          break;
        }

        case 'tool_completed':
          this.isThinking = true;
          if (this.activeTool) {
            this.activeTool.status = 'completed';
            this.activeTool.result = frame.output || 'Done';
            this._progress({
              kind: 'tool',
              title: this.activeTool.name || 'tool',
              detail: String(frame.output || 'Done').slice(0, 200),
              state: 'done',
            });
          }
          break;

        case 'approval_timeout':
          try {
            if (window.KazmaChat && typeof window.KazmaChat.markApprovalTimedOut === 'function') {
              window.KazmaChat.markApprovalTimedOut(
                (data && data.message) || (frame && frame.message) || '',
                data || {}
              );
            }
          } catch (e) { /* ignore */ }
          break;

        case 'tool_call':
        case 'tool_result':
        case 'turn_heartbeat': {
          // Journal frames the stream paints; a watching tab has only this
          // socket, so they go through the same painters (chat.js).
          const chat = this._chat();
          if (chat && typeof chat.applyJournalFrame === 'function') {
            try { chat.applyJournalFrame(type, data); } catch (e) { /* never break the socket */ }
          }
          if (type !== 'turn_heartbeat') {
            this.isThinking = true;
            this._turnActive = true;
          }
          break;
        }

        case 'hitl': {
          // Gate transitions: the approve route journals approved/denied, and
          // a tab that did not click must still see the gate settle -- or its
          // block keeps saying "approval" under the answer (2026-09-26).
          const st = String((data && data.state) || frame.state || 'pending');
          if (st === 'pending' && (frame.replay || data.replay)) break;
          const chat = this._chat();
          if (chat && typeof chat.applyJournalFrame === 'function') {
            try { chat.applyJournalFrame('hitl', data); } catch (e) { /* never break the socket */ }
          }
          const iid = String((data && data.interrupt_id) || frame.interrupt_id || '');
          if (st === 'pending') {
            this.isThinking = false;
            this._turnActive = false;
            this.pendingApproval = Object.assign({
              thread_id: frame.thread_id || data.thread_id || this.sessionId,
              tool: frame.tool || data.tool || '',
              args: frame.args || data.args || {},
              tools: frame.tools || data.tools || [],
              message: frame.message || data.message || '',
              interrupt_id: iid,
              kind: frame.kind || data.kind || '',
              items: frame.items || data.items || null,
            }, kazmaCardFields(frame, data));
          } else if (this.pendingApproval
              && (!iid || String(this.pendingApproval.interrupt_id || '') === iid)) {
            this.pendingApproval = null;
          }
          break;
        }

        case 'approval_required':
          this._progress({
            kind: 'status',
            title: _ti('waiting_approval', 'Waiting for approval'),
            detail: frame.tool || data.tool || frame.message || '',
            state: 'info',
          });
          this._pauseForApproval(Object.assign({
            thread_id: frame.thread_id || data.thread_id || this.sessionId,
            tool: frame.tool || data.tool || '',
            args: frame.args || data.args || {},
            tools: frame.tools || data.tools || [],
            message: frame.message || data.message || '',
            interrupt_id: frame.interrupt_id || data.interrupt_id || '',
            // kind/items drive the semantic clarify/confirm option cards
            // (see the paused_for_approval case above).
            kind: frame.kind || data.kind || '',
            items: frame.items || data.items || null,
            yolo_allowed: frame.yolo_allowed !== undefined
              ? frame.yolo_allowed
              : (data.yolo_allowed !== undefined ? data.yolo_allowed : undefined),
            always_ask: frame.always_ask === true || data.always_ask === true,
            // The registry's view of this gate travels with the frame. Without
            // it the page held a pending gate it could not show: the row was
            // withheld and the render invariant fired on every approval the
            // socket delivered before the stream did (2026-09-26).
            gate_views: data.gate_views || frame.gate_views || undefined,
            view: data.view || frame.view || undefined,
            turn_id: data.turn_id || frame.turn_id || undefined,
          }, kazmaCardFields(frame, data)));
          break;

        case 'approval_started':
        case 'approval_progress':
        case 'approval_resuming':
          this.isThinking = true;
          this._turnActive = true;
          {
            let raw =
              (data && data.message) ||
              (type === 'approval_resuming'
                ? 'Resuming graph execution...'
                : type === 'approval_progress'
                  ? (data && data.tool
                      ? 'Preparing to execute ' + data.tool + '...'
                      : 'Processing approval...')
                  : 'Processing approval...');
            // Prefer structured step when present
            if (type === 'approval_resuming' && !(data && data.message)) {
              raw = 'Resuming graph execution...';
            }
            if (type === 'approval_started' && !(data && data.message)) {
              raw = 'Processing approval...';
            }
            this.statusMessage = _localizeStatus(raw, Object.assign({}, data, {
              step:
                (data && data.step) ||
                (type === 'approval_resuming'
                  ? 'resuming'
                  : type === 'approval_progress'
                    ? 'preparing'
                    : ''),
              tool: (data && (data.tool || data.tool_name)) || frame.tool || '',
            }));
          }
          this._progress({
            kind: 'thought',
            title: this.statusMessage,
            state: 'running',
          });
          break;

        case 'approval_complete':
          // Prefer idle (always sent after this). If idle is dropped, still
          // release Stop so the user is never trapped after a finished turn.
          this.isThinking = false;
          if (!this.pendingApproval) {
            this._endTurn();
          }
          break;

        case 'done':
        case 'turn_complete': {
          const finalText = data.content || frame.content || '';
          const isReplay = !!(data && data.replay) || !!(frame && frame.replay);
          // A terminal carries the gate views of the turn it ends. The
          // stream applies them first; the socket dropped them, so a
          // watching tab judged the finished turn by a stale pending view.
          {
            const chatGv = this._chat();
            if (chatGv && typeof chatGv.ingestGateViews === 'function') {
              try { chatGv.ingestGateViews(data); } catch (e) { /* never break the socket */ }
            }
          }
          // A stream Kazma closed for its restart: the turn did not end
          // (FA-262). Its notice, and no content to take for the answer.
          if (data && data.stopped_for_shutdown && !isReplay) {
            const chatSd = this._chat();
            if (chatSd && typeof chatSd.applyShutdownNotice === 'function') {
              try { chatSd.applyShutdownNotice(data); } catch (e) { /* never break the socket */ }
            }
          }
          // A reconnect catch-up carries the content column. On a pause
          // that column is the last stretch. Applying it after history
          // had already painted the stretches replaced the first narration
          // with that stretch and left the real one beside it (2026-12-09).
          // /messages is the record of those stretches.
          if (finalText && !isReplay) {
            this._applyTurnEvent({
              type: 'done',
              content: finalText,
              seq: data.seq || frame.seq,
              turn_id: data.turn_id || frame.turn_id,
              model: data.model || '',
              interrupted: !!(data.interrupted || frame.interrupted),
              source: 'done',
            });
          }
          // Usage stats (tokens/cost + cumulative session totals) → badges +
          // workbench summary bar. Runs BEFORE _endTurn so finalizeProgress
          // sees the turn's usage when it renders the summary line.
          if (window.KazmaChat && typeof window.KazmaChat.applyTurnStats === 'function') {
            try { window.KazmaChat.applyTurnStats(data || {}); } catch (e) { /* stats must never break the turn */ }
          }
          if (!this.pendingApproval) {
            this._endTurnOnce((data && data.interrupted) ? '' : ((data && data.turn_id) || frame.turn_id));
          }
          break;
        }

        case 'approval_error':
          console.error('[AgentStore] Approval error:', frame);
          this._endTurn();
          {
            const errMsg = (data && (data.error || data.message)) || 'Approval failed';
            const chat = this._chat();
            if (chat && typeof chat.appendErrorMessage === 'function') {
              chat.appendErrorMessage(errMsg);
            }
          }
          break;

        case 'token':
        case 'llm_delta': {
          this.isThinking = true;
          this._turnActive = true;
          const text = frame.content || data.content;
          if (!text) break;
          const isFull = !!(data && data.full) || !!(frame && frame.full);
          this._applyTurnEvent({
            type: type === 'llm_delta' ? 'llm_delta' : 'token',
            content: text,
            full: isFull,
            seq: data.seq || frame.seq,
            turn_id: data.turn_id || frame.turn_id,
            model: data.model || '',
            source: 'ws',
          });
          break;
        }

        case 'stream_end': {
          var stEnd = window.KazmaChat && typeof window.KazmaChat.turnStatus === 'function'
            ? window.KazmaChat.turnStatus()
            : '';
          if (stEnd !== 'streaming') this._endTurn();
          break;
        }

        case 'error':
        case 'graph_error':
          console.error('[AgentStore] Graph error:', frame);
          {
            const errMsg = frame.message || data.message || 'Graph execution error';
            if (window.KazmaChat && typeof window.KazmaChat.appendErrorMessage === 'function') {
              window.KazmaChat.appendErrorMessage(errMsg);
            }
          }
          this._endTurn();
          break;

        case 'capacity': {
          try {
            const reply = (data && data.reply) || frame.reply || '';
            if (reply) {
              this._applyTurnEvent({
                type: 'capacity',
                reply: reply,
                seq: data.seq || frame.seq,
                turn_id: data.turn_id || frame.turn_id,
                source: 'capacity',
              });
            }
            if (window.KazmaChat && typeof window.KazmaChat.refreshCapacity === 'function') {
              window.KazmaChat.refreshCapacity();
            }
          } catch (e) { /* ignore */ }
          break;
        }

        case 'steer': {
          // WS steer ack — previously unhandled, so the "demoted: true"
          // notification (hard steer timed out, fell back to soft) never
          // reached the user.
          const sMsg =
            (data && data.message) ||
            ((data && data.demoted)
              ? 'Hard steer timed out — applied as a soft steer hint instead.'
              : 'Steer applied.');
          this._progress({
            kind: 'status',
            title: sMsg,
            detail: '',
            state: 'info',
          });
          break;
        }

        case 'snapshot': {
          // Time Travel: live snapshot captured — same contract as the SSE
          // dispatch in streaming.js. Previously fell into the unhandled
          // default, spamming the console on every supervisor iteration.
          try {
            if (window.KazmaReplay && typeof window.KazmaReplay.onLiveSnapshot === 'function') {
              window.KazmaReplay.onLiveSnapshot(data || frame);
            }
          } catch (e) { /* replay panel not open */ }
          break;
        }

        case 'thread_rewound': {
          // Time Travel restore (any surface): the same painter as the stream.
          try {
            if (window.KazmaChat && typeof window.KazmaChat.applyThreadRewound === 'function') {
              window.KazmaChat.applyThreadRewound(data || frame || {});
            }
          } catch (e) { /* never break the socket */ }
          break;
        }

        default:
          console.debug('[AgentStore] Unhandled telemetry event type:', type, frame);
      }
    },
  });
}

// Registration must survive soft-nav: nav.js re-runs this script AFTER
// Alpine already booted (alpine:init has fired and will never fire again),
// leaving $store.agent dead for the whole session — status strip, WS bus,
// and the HITL bottom card all silently no-oped (audit P0-1).
if (window.Alpine) {
  registerAgentStore();
} else {
  document.addEventListener('alpine:init', registerAgentStore);
}
