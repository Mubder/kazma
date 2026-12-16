/* ═══════════════════════════════════════════════════════
   Kazma TurnDocument — parts projector (P1/P2 + C)
   Pure logic, DOM-free. A turn is reasoning / tool / status / hitl / text.
   content + activity are derived. Works in the browser and under Node.
   applyEvent is the only mutator; seq-deduped so SSE + WS can both feed it.
   ═══════════════════════════════════════════════════════ */
(function (root) {
  'use strict';

  function textOf(parts) {
    var text = '';
    if (!Array.isArray(parts)) return text;
    for (var i = 0; i < parts.length; i++) {
      var p = parts[i];
      if (p && p.type === 'text' && String(p.text || '').trim()) {
        text = String(p.text).trim();
      }
    }
    return text;
  }

  /**
   * FNV-1a, 32 bits, over UTF-8 bytes. `Math.imul` is an exact 32-bit
   * multiply, so this is reproducible digit for digit in any language that
   * can do the same — which is the whole point: turn_document.py computes
   * the identical value. See `legacyTurnId`.
   */
  function fnv1a32(str, seed) {
    var h = (seed >>> 0) || 0x811c9dc5;
    var s = String(str == null ? '' : str);
    for (var i = 0; i < s.length; i++) {
      var c = s.charCodeAt(i);
      // Inline UTF-8 so the byte stream matches Python's `.encode("utf-8")`
      // without depending on TextEncoder (absent in some embedded views).
      var bytes;
      if (c < 0x80) bytes = [c];
      else if (c < 0x800) bytes = [0xc0 | (c >> 6), 0x80 | (c & 0x3f)];
      else if (c >= 0xd800 && c <= 0xdbff && i + 1 < s.length) {
        var lo = s.charCodeAt(i + 1);
        if (lo >= 0xdc00 && lo <= 0xdfff) {
          i++;
          var cp = 0x10000 + ((c - 0xd800) << 10) + (lo - 0xdc00);
          bytes = [
            0xf0 | (cp >> 18), 0x80 | ((cp >> 12) & 0x3f),
            0x80 | ((cp >> 6) & 0x3f), 0x80 | (cp & 0x3f),
          ];
        } else {
          bytes = [0xef, 0xbf, 0xbd];      // lone surrogate → U+FFFD
        }
      } else if (c >= 0xd800 && c <= 0xdfff) {
        bytes = [0xef, 0xbf, 0xbd];
      } else {
        bytes = [0xe0 | (c >> 12), 0x80 | ((c >> 6) & 0x3f), 0x80 | (c & 0x3f)];
      }
      for (var b = 0; b < bytes.length; b++) {
        h = Math.imul(h ^ bytes[b], 0x01000193) >>> 0;
      }
    }
    return h >>> 0;
  }

  function hex8(n) {
    var s = (n >>> 0).toString(16);
    while (s.length < 8) s = '0' + s;
    return s;
  }

  /** The tool call this part belongs to, as the graph named it. */
  function toolCallIdOf(part) {
    if (!part || typeof part !== 'object') return '';
    return String(part.call_id || part.tool_call_id || '');
  }

  /** A key-less "running" tool part that a later stamp of its tool
   *  finished. Key-less parts key on name + state + text, so a running
   *  stamp and its done stamp never merge; producers that dropped the call
   *  id wrote exactly that pair and "Running..." stuck beside the finished
   *  row (turn e99d06a0b33f, 2026-09-24). Keyed parts are never touched; a
   *  key-less running part with no finished twin stays. Mirrors
   *  turn_document.py `_stale_running_twin`. */
  function staleRunningTwin(parts, i) {
    var p = parts[i];
    if (!p || toolCallIdOf(p) || String(p.state || '') !== 'running') return false;
    var name = String(p.name || p.title || '');
    for (var j = i + 1; j < parts.length; j++) {
      var later = parts[j];
      if (later && typeof later === 'object' &&
          String(later.type || '') === 'tool' &&
          String(later.name || later.title || '') === name &&
          (later.state === 'done' || later.state === 'failed')) return true;
    }
    return false;
  }

  /**
   * Activity rows for the workbench.
   *
   * `gateState` is the SAME resolver the renderer orders and labels gates
   * with. Without it this function was a third independent answer to "what
   * state is this gate in" — it read the raw part stamp, so the workbench
   * could print "Waiting for approval" next to a card reading "Approved".
   * Callers that have no resolver (hydration, legacy messages) get the
   * part's own stamp, which is the right answer when there is nothing
   * better to consult.
   *
   * Every row carries `id`, the part's own key. The renderer needs a stable
   * handle to keep an expanded row expanded and a focused control focused
   * while the row's content changes (UNIFIED_TURN_BLOCK.md §3), and deriving
   * it here means the row id and the part key cannot drift apart.
   */
  // What a turn's memory part keeps of the memory_explain payload: the count
  // of each kind and at most MEMORY_HITS hits, each cut at MEMORY_HIT_CHARS
  // code points (Array.from counts as Python does). Mirrors
  // turn_document.py:memory_part.
  var MEMORY_HITS = 12;
  var MEMORY_HIT_CHARS = 160;
  var MEMORY_KINDS = [
    ['beliefs', 'fact'], ['episodes', 'turn'], ['weekly_summaries', 'weekly'], ['knowledge', 'knowledge'],
  ];

  function memoryPartOf(payload) {
    if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return null;
    var counts = {};
    var hits = [];
    MEMORY_KINDS.forEach(function (pair) {
      var rows = (Array.isArray(payload[pair[0]]) ? payload[pair[0]] : []).filter(function (h) {
        return h && typeof h === 'object' && !Array.isArray(h);
      });
      counts[pair[1]] = rows.length;
      rows.forEach(function (h) {
        if (hits.length >= MEMORY_HITS) return;
        var hit = { kind: pair[1], text: Array.from(String(h.content || '')).slice(0, MEMORY_HIT_CHARS).join('') };
        var sources = (Array.isArray(h.sources) ? h.sources : []).filter(Boolean).map(String).slice(0, 3);
        if (sources.length) hit.sources = sources;
        hits.push(hit);
      });
    });
    return { type: 'memory', counts: counts, hits: hits };
  }

  function memoryFields(part) {
    var counts = (part && part.counts && typeof part.counts === 'object') ? part.counts : {};
    var out = {};
    MEMORY_KINDS.forEach(function (pair) { out[pair[1]] = parseInt(counts[pair[1]], 10) || 0; });
    var hits = (part && Array.isArray(part.hits) ? part.hits : []).filter(function (h) {
      return h && typeof h === 'object';
    }).map(function (h) { return Object.assign({}, h); });
    return { counts: out, hits: hits };
  }

  function activityOf(parts, gateState) {
    var rows = [];
    if (!Array.isArray(parts)) return rows;
    var resolveGate = typeof gateState === 'function'
      ? gateState
      : function (part) { return String((part && part.state) || 'pending'); };
    for (var i = 0; i < parts.length; i++) {
      var p = parts[i];
      if (!p || typeof p !== 'object') continue;
      var kind = String(p.type || '');
      // `ts: null` used to be written on every row that had no timestamp.
      // Python omits the key, so the two normalizers produced different
      // shapes for the same part — invisible to both suites because each
      // had its own examples (UNIFIED_TURN_BLOCK_PHASE0.md §6.1).
      var row;
      if (kind === 'reasoning' && String(p.text || '').trim()) {
        rows.push({
          id: partKey(p),
          kind: 'thought',
          title: 'Thoughts',
          detail: String(p.text),
          state: 'done',
        });
      } else if (kind === 'tool') {
        if (staleRunningTwin(parts, i)) continue;
        row = {
          id: partKey(p),
          kind: 'tool',
          title: String(p.name || p.title || 'tool'),
          detail: String(p.result || p.detail || p.args || ''),
          state: String(p.state || 'done'),
        };
        if (p.ts) row.ts = p.ts;
        rows.push(row);
      } else if (kind === 'status' && String(p.title || '').trim()) {
        row = {
          id: partKey(p),
          kind: 'status',
          title: String(p.title),
          state: String(p.state || 'done'),
        };
        if (p.ts) row.ts = p.ts;
        rows.push(row);
      } else if (kind === 'hitl') {
        var hs = String(resolveGate(p) || 'pending');
        var htitle = 'Waiting for approval';
        if (hs === 'awaiting') htitle = 'Waiting for approval';
        else if (hs === 'approved' || hs === 'inflight') htitle = 'Approved';
        else if (hs === 'denied') htitle = 'Denied';
        else if (hs === 'timeout' || hs === 'error' || hs === 'settled' || hs === 'done') {
          htitle = 'Approval resolved';
        }
        row = {
          id: partKey(p),
          kind: 'status',
          title: htitle,
          detail: String(p.tool || p.detail || ''),
          state: 'info',
        };
        if (p.ts) row.ts = p.ts;
        rows.push(row);
      } else if (kind === 'memory') {
        // What memory the model was shown this turn: never running, and the
        // renderer builds its words from the counts and hits.
        var mem = memoryFields(p);
        rows.push({ id: partKey(p), kind: 'memory', title: 'Memory used', state: 'info',
          counts: mem.counts, hits: mem.hits });
      }
    }
    return rows;
  }

  function activityForMessage(msg) {
    if (!msg || typeof msg !== 'object') return [];
    if (Array.isArray(msg.activity) && msg.activity.length) return msg.activity;
    return activityOf(msg.parts);
  }

  function splitStreamAndFinal(streamed, finalText) {
    var streamedS = String(streamed || '').trim();
    var finalS = String(finalText || '').trim();
    if (!streamedS && !finalS) return { reasoning: '', text: '' };
    if (!streamedS) return { reasoning: '', text: finalS };
    if (!finalS) return { reasoning: '', text: streamedS };
    if (streamedS === finalS) return { reasoning: '', text: finalS };
    var probe = streamedS.length > 80 ? streamedS.slice(0, 80) : streamedS;
    var fProbe = finalS.length > 80 ? finalS.slice(0, 80) : finalS;
    if (finalS.indexOf(probe) === 0 || streamedS.indexOf(fProbe) === 0) {
      // A recheck can stream the same answer twice. Terminal text wins
      // even when the accumulated stream starts with it and is longer.
      return { reasoning: '', text: finalS };
    }
    // The stream is the narrations and then the answer. The answer is the
    // suffix, not a second copy inside the thoughts.
    if (finalS && streamedS.slice(streamedS.length - finalS.length) === finalS) {
      return { reasoning: streamedS.slice(0, streamedS.length - finalS.length).trim(), text: finalS };
    }
    return { reasoning: streamedS, text: finalS };
  }

  function partKey(part) {
    var kind = String((part && part.type) || '');
    if (kind === 'text') {
      // Stretch 0 keeps the legacy answer key, so the node appendMessage
      // already built stays that stretch. Later stretches are their own keys.
      if (part.stretch != null && part.stretch !== '' && String(part.stretch) !== '0') {
        return 'text#' + String(part.stretch);
      }
      return 'text';
    }
    if (kind === 'reasoning') return 'reasoning';
    if (kind === 'tool') {
      // One slot PER CALL, keyed by the graph's own run id when the
      // producer sent one. The old key was name + state + result[:80], so
      // the SAME call changed identity the moment its state went
      // running→done or its result grew: a re-keyed row loses its expanded
      // state and its focus on every update, and two concurrent calls to
      // one tool collided into a single key. Mirrors turn_document.py.
      var callId = toolCallIdOf(part);
      if (callId) return 'tool#' + callId;
      // Legacy frames carry no call id. Keep the content-derived key so
      // old transcripts still dedupe the way they were written.
      return 'tool:' + String(part.name || part.title || '') + ':' +
        String(part.state || '') + ':' +
        String(part.result || part.detail || '').slice(0, 80);
    }
    if (kind === 'status') return 'status:' + String(part.title || '');
    // One per turn: the memory the turn was shown.
    if (kind === 'memory') return 'memory';
    // One plan card per turn. A later task_plan frame replaces it.
    if (kind === 'plan') return 'plan';
    // One per running stretch of the turn (a turn that pauses for approval
    // thinks again after it): the model's thinking text, shown apart from
    // the answer when the owner asks (agent.show_thinking). Mirrors
    // turn_document.py::_part_key.
    if (kind === 'thinking') return 'thinking:' + String(part.segment || '');
    // One slot PER GATE, keyed by interrupt id — NOT one slot per turn.
    // A turn can pause more than once (sequential "Allow this tool" clicks).
    // Collapsing every gate into a single 'hitl' slot meant the second gate
    // overwrote the first, so the document held one decision while the
    // transcript showed two cards — and the renderer had no authority left
    // to reconcile against. Mirrors turn_document.py::_part_key.
    if (kind === 'hitl') return 'hitl:' + interruptIdOf(part);
    return kind + ':' + JSON.stringify(part).slice(0, 80);
  }

  var HITL_RANK = {
    pending: 0,
    approved: 1,
    denied: 1,
    inflight: 2,
    settled: 3,
    done: 3,
    timeout: 3,
    error: 3,
  };

  function hitlRank(state) {
    var s = String(state || 'pending').toLowerCase();
    return Object.prototype.hasOwnProperty.call(HITL_RANK, s) ? HITL_RANK[s] : 0;
  }

  /** A tool call only moves forward: running → anything terminal. */
  function toolRank(state) {
    var s = String(state || 'done').toLowerCase();
    return (s === 'running' || s === 'pending' || s === '') ? 0 : 1;
  }

  /**
   * Merge two stamps of the SAME tool call.
   *
   * Reached only when both share a key, which with a call id means they
   * are genuinely the same call. A late `running` frame must not un-finish
   * a call that already reported, and a terminal frame that carries no
   * result must not blank the one the earlier frame delivered.
   */
  function mergeToolPart(existing, incoming) {
    if (!incoming || typeof incoming !== 'object') {
      return existing && typeof existing === 'object' ? existing : {};
    }
    if (!existing || typeof existing !== 'object' || existing.type !== 'tool') {
      return incoming;
    }
    if (toolRank(incoming.state) < toolRank(existing.state)) return existing;
    var out = {};
    var k;
    for (k in existing) {
      if (Object.prototype.hasOwnProperty.call(existing, k)) out[k] = existing[k];
    }
    for (k in incoming) {
      if (Object.prototype.hasOwnProperty.call(incoming, k)) out[k] = incoming[k];
    }
    out.type = 'tool';
    if (!String(incoming.result || '').trim() && String(existing.result || '').trim()) {
      out.result = existing.result;
    }
    // The one-line summary (the call's arguments) survives the result.
    if (!String(incoming.summary || '').trim() && String(existing.summary || '').trim()) {
      out.summary = existing.summary;
    }
    return out;
  }

  function interruptIdOf(part) {
    if (!part || typeof part !== 'object') return '';
    if (part.interrupt_id) return String(part.interrupt_id);
    if (part.payload && part.payload.interrupt_id) return String(part.payload.interrupt_id);
    return '';
  }

  function hitlToolOf(part) {
    if (!part || typeof part !== 'object') return '';
    var t = String(part.tool || part.tool_name || '').trim();
    if (t) return t;
    if (part.payload && typeof part.payload === 'object') {
      return String(part.payload.tool || part.payload.tool_name || '').trim();
    }
    return '';
  }

  /** Every gate in this turn, in the order they were asked. */
  function hitlPartsOf(parts) {
    var out = [];
    if (!Array.isArray(parts)) return out;
    for (var i = 0; i < parts.length; i++) {
      if (parts[i] && parts[i].type === 'hitl') out.push(parts[i]);
    }
    return out;
  }

  /** The gate still waiting on the operator, else the most recent one.
   *  Gates normally settle in order, but a replayed stamp must not let a
   *  resolved gate mask one that is still holding the graph. */
  function hitlPartOf(parts) {
    var all = hitlPartsOf(parts);
    var found = null;
    for (var i = 0; i < all.length; i++) {
      if (String(all[i].state || 'pending') === 'pending') return all[i];
      found = all[i];
    }
    return found;
  }

  /**
   * Merge two records of the SAME stretch's thinking text. It only grows
   * while the stretch runs, and the page may hold more of it than the last
   * checkpoint stored (or the other way round): the longer record of the
   * same text wins, and otherwise the later one. Mirrors
   * turn_document.py::_merge_thinking_part; shared cases in
   * tests/fixtures/unified_turn/merge/thinking_merge.json.
   */
  function mergeThinkingPart(existing, incoming) {
    if (!incoming || typeof incoming !== 'object') {
      return existing && typeof existing === 'object' ? existing : {};
    }
    var oldT = String((existing && existing.text) || '');
    var newT = String(incoming.text || '');
    var text = newT;
    if (!newT || (oldT.indexOf(newT) === 0 && oldT.length > newT.length)) text = oldT;
    var out = { type: 'thinking', segment: String(incoming.segment || ''), text: text };
    // The closed duration survives a later checkpoint that only grew the text.
    var secs = Number(incoming.seconds);
    if (!(secs > 0) && existing) secs = Number(existing.seconds);
    if (secs > 0) out.seconds = Math.round(secs);
    return out;
  }

  /** The turn's thinking text: every stretch's, in order, one paragraph
   *  apart. "" when the model sent none (no block is drawn then). Mirrors
   *  turn_document.py::_thinking_of. */
  function thinkingOf(parts) {
    var out = [];
    if (!Array.isArray(parts)) return '';
    for (var i = 0; i < parts.length; i++) {
      var p = parts[i];
      if (!p || p.type !== 'thinking') continue;
      var t = String(p.text || '').trim();
      if (t) out.push(t);
    }
    return out.join('\n\n');
  }

  function mergeReasoningPart(existing, incoming) {
    if (!incoming || typeof incoming !== 'object') {
      return existing && typeof existing === 'object' ? existing : {};
    }
    if (!existing || typeof existing !== 'object' || existing.type !== 'reasoning') {
      var fresh = {};
      var fk;
      for (fk in incoming) {
        if (Object.prototype.hasOwnProperty.call(incoming, fk)) fresh[fk] = incoming[fk];
      }
      fresh.type = 'reasoning';
      return fresh;
    }
    var oldT = String(existing.text || '');
    var newT = String(incoming.text || '');
    var out = {};
    var ek, ik;
    for (ek in existing) {
      if (Object.prototype.hasOwnProperty.call(existing, ek)) out[ek] = existing[ek];
    }
    for (ik in incoming) {
      if (Object.prototype.hasOwnProperty.call(incoming, ik)) out[ik] = incoming[ik];
    }
    out.type = 'reasoning';
    if (!newT) out.text = oldT;
    else if (!oldT || newT === oldT || newT.indexOf(oldT) !== -1) out.text = newT;
    else if (oldT.indexOf(newT) !== -1) out.text = oldT;
    else {
      var cut = earlierCutOf(oldT, newT);
      out.text = cut !== null ? oldT.slice(0, cut) + newT
        : oldT.replace(/\s+$/, '') + '\n\n' + newT;
    }
    return out;
  }

  /** Shortest overlap that counts as "the same narration, later". */
  var REASONING_MIN_OVERLAP = 64;

  /** Where `old` ends with an earlier cut of `nw`, or null. A durable
   *  checkpoint stores the narration mid-stream and the full narration
   *  arrives later; appending it printed the notes twice, the first copy
   *  stopping mid-sentence (turn e99d06a0b33f, 2026-09-24). Mirrors
   *  turn_document.py `_earlier_cut_of`; shared cases in
   *  tests/fixtures/unified_turn/merge/reasoning_merge.json. */
  function earlierCutOf(old, nw) {
    if (nw.length < REASONING_MIN_OVERLAP) return null;
    var probe = nw.slice(0, REASONING_MIN_OVERLAP);
    var at = old.indexOf(probe);
    while (at >= 0) {
      if (nw.indexOf(old.slice(at)) === 0) return at;
      at = old.indexOf(probe, at + 1);
    }
    return null;
  }

  /** Merge one gate's part with a newer stamp of the SAME gate.
   *  Gates with ids never reach each other here — partKey gives each its own
   *  slot. The id/tool mismatch branches are the fallback for id-less legacy
   *  frames, which all share the empty-id slot. */
  function mergeHitlPart(existing, incoming) {
    if (!incoming || typeof incoming !== 'object') {
      return existing && typeof existing === 'object' ? existing : {};
    }
    if (!existing || typeof existing !== 'object' || existing.type !== 'hitl') {
      var fresh = {};
      var fk;
      for (fk in incoming) {
        if (Object.prototype.hasOwnProperty.call(incoming, fk)) fresh[fk] = incoming[fk];
      }
      fresh.type = 'hitl';
      return fresh;
    }
    var oldId = interruptIdOf(existing);
    var newId = interruptIdOf(incoming);
    if (oldId && newId && oldId !== newId) {
      var nextGate = {};
      var nk;
      for (nk in incoming) {
        if (Object.prototype.hasOwnProperty.call(incoming, nk)) nextGate[nk] = incoming[nk];
      }
      nextGate.type = 'hitl';
      return nextGate;
    }
    var oldTool = hitlToolOf(existing);
    var newTool = hitlToolOf(incoming);
    if (oldTool && newTool && oldTool !== newTool) {
      var toolGate = {};
      var tk;
      for (tk in incoming) {
        if (Object.prototype.hasOwnProperty.call(incoming, tk)) toolGate[tk] = incoming[tk];
      }
      toolGate.type = 'hitl';
      return toolGate;
    }
    if (hitlRank(incoming.state) < hitlRank(existing.state)) return existing;
    var out = {};
    var ek;
    for (ek in existing) {
      if (Object.prototype.hasOwnProperty.call(existing, ek)) out[ek] = existing[ek];
    }
    var ik;
    for (ik in incoming) {
      if (Object.prototype.hasOwnProperty.call(incoming, ik)) out[ik] = incoming[ik];
    }
    out.type = 'hitl';
    var incPayload = incoming.payload;
    var oldPayload = existing.payload;
    if (!incPayload && oldPayload) out.payload = oldPayload;
    else if (incPayload && oldPayload && typeof incPayload === 'object' && typeof oldPayload === 'object') {
      var mp = {};
      var pk;
      for (pk in oldPayload) {
        if (Object.prototype.hasOwnProperty.call(oldPayload, pk)) mp[pk] = oldPayload[pk];
      }
      for (pk in incPayload) {
        if (Object.prototype.hasOwnProperty.call(incPayload, pk)) mp[pk] = incPayload[pk];
      }
      out.payload = mp;
    }
    var iid = newId || oldId;
    if (iid) {
      out.interrupt_id = iid;
      if (out.payload && typeof out.payload === 'object' && !out.payload.interrupt_id) {
        var pp = {};
        for (pk in out.payload) {
          if (Object.prototype.hasOwnProperty.call(out.payload, pk)) pp[pk] = out.payload[pk];
        }
        pp.interrupt_id = iid;
        out.payload = pp;
      }
    }
    return out;
  }

  function activityToParts(activity) {
    var out = [];
    if (!Array.isArray(activity)) return out;
    for (var i = 0; i < activity.length; i++) {
      var row = activity[i];
      if (!row || typeof row !== 'object') continue;
      var kind = String(row.kind || '');
      if (kind === 'tool') {
        var toolPart = {
          type: 'tool',
          name: String(row.title || 'tool'),
          result: String(row.detail || ''),
          state: String(row.state || 'done'),
        };
        // A stored row keyed by call id must come back as the same part,
        // or a history load would split one call into two rows.
        var rid = String(row.id || '');
        if (rid.indexOf('tool#') === 0) toolPart.call_id = rid.slice(5);
        else if (row.call_id) toolPart.call_id = String(row.call_id);
        out.push(toolPart);
      } else if (kind === 'thought') {
        var detail = String(row.detail || '');
        if (detail.trim()) out.push({ type: 'reasoning', text: detail });
      } else if (kind === 'memory') {
        var memRow = memoryFields(row);
        out.push({ type: 'memory', counts: memRow.counts, hits: memRow.hits });
      } else if (kind === 'status' || kind === 'info') {
        // A row whose id names another part is that part's RENDERING,
        // not a part of its own. Reviving it mints a duplicate with a
        // different key — belt to the braces above: even a caller that
        // folds a derived activity list cannot conjure a second row.
        var rid = String(row.id || '');
        if (rid.indexOf('hitl:') === 0 || rid.indexOf('reasoning') === 0
            || rid.indexOf('tool') === 0) continue;
        var title = String(row.title || '').trim();
        if (title) out.push({ type: 'status', title: title, state: String(row.state || 'done') });
      }
    }
    return out;
  }

  function stretchOf(part) {
    if (!part || part.type !== 'text' || part.stretch == null || part.stretch === '') return null;
    var n = Number(part.stretch);
    return isFinite(n) ? n : null;
  }

  function anyStretch(list) {
    for (var i = 0; i < (list || []).length; i++) {
      if (stretchOf(list[i]) != null) return true;
    }
    return false;
  }

  /** Unkeyed text only. Stretched parts are not the single legacy answer. */
  function unkeyedText(parts) {
    var text = '';
    for (var i = 0; i < (parts || []).length; i++) {
      var p = parts[i];
      if (p && p.type === 'text' && stretchOf(p) == null && String(p.text || '').trim()) {
        text = String(p.text).trim();
      }
    }
    return text;
  }

  function reasoningAlreadyShown(part, out) {
    var body = String((part && part.text) || '').trim();
    if (!body) return true;
    var chunks = [];
    for (var i = 0; i < out.length; i++) {
      if (out[i] && out[i].type === 'text' && String(out[i].text || '').trim()) {
        chunks.push(String(out[i].text).trim());
      }
    }
    if (!chunks.length) return false;
    var joined = chunks.join('\n\n');
    if (joined.indexOf(body) >= 0 || body.indexOf(joined) === 0) return true;
    var paras = body.split(/\n\n+/);
    for (var p = 0; p < paras.length; p++) {
      var para = paras[p].trim();
      if (!para) continue;
      var hit = false;
      for (var c = 0; c < chunks.length; c++) {
        if (chunks[c] === para || chunks[c].indexOf(para) >= 0 || para.indexOf(chunks[c]) >= 0) {
          hit = true;
          break;
        }
      }
      if (!hit) return false;
    }
    return true;
  }

  /** Whether two texts are one stretch, the shorter an earlier state of it. */
  function sameStretchText(a, b) {
    var one = String(a || '').trim();
    var other = String(b || '').trim();
    return one.indexOf(other) === 0 || other.indexOf(one) === 0;
  }

  /**
   * Parts in event order: each text stretch keeps its place. An unkeyed
   * text (a legacy final, or the content column) updates the last stretch
   * instead of becoming a second answer. A reasoning blob already present
   * as those stretches is not copied again. A final text that becomes a
   * stretch of its own is `placed`: when the run's own stretch comes for
   * that number with other words, it takes the place and the answer goes on
   * to the end. Mirrors turn_document.py:_merge_ordered.
   */
  function mergeOrdered(existing, incoming) {
    var out = [];
    var seen = {};
    var moved = '';
    function atKey(key) {
      for (var i = 0; i < out.length; i++) {
        if (partKey(out[i]) === key) return i;
      }
      return -1;
    }
    function add(part, replace) {
      if (!part) return;
      if (part.type === 'text' && stretchOf(part) == null) return;
      // A terminal activity row often has no call id. The keyed row is
      // that call; appending the keyless copy put a tool after the answer.
      if (part.type === 'tool' && !toolCallIdOf(part)) {
        var name = String(part.name || part.title || '');
        for (var ti = 0; ti < out.length; ti++) {
          if (out[ti] && out[ti].type === 'tool' && toolCallIdOf(out[ti])
              && String(out[ti].name || out[ti].title || '') === name) return;
        }
      }
      var key = partKey(part);
      var at = seen[key] ? atKey(key) : -1;
      if (at >= 0) {
        if (!replace) return;
        if (part.type === 'text') {
          if (!!out[at].placed !== !!part.placed && !sameStretchText(out[at].text, part.text)) {
            if (part.placed) { moved = String(part.text || ''); return; }
            moved = String(out[at].text || '');
            out.splice(at, 1);
            out.push(part);
            return;
          }
          var copy = {};
          var k;
          for (k in out[at]) {
            if (Object.prototype.hasOwnProperty.call(out[at], k)) copy[k] = out[at][k];
          }
          copy.text = mergeLiveStretch(String(out[at].text || ''), 0, String(part.text || '')).live;
          copy.type = 'text';
          copy.stretch = stretchOf(part);
          if (!part.placed) delete copy.placed;
          out[at] = copy;
        } else if (part.type === 'tool') out[at] = mergeToolPart(out[at], part);
        else if (part.type === 'hitl') out[at] = mergeHitlPart(out[at], part);
        else if (part.type === 'reasoning') out[at] = mergeReasoningPart(out[at], part);
        else if (part.type === 'thinking') out[at] = mergeThinkingPart(out[at], part);
        else if (part.type === 'plan' || part.type === 'memory') {
          var repl = {};
          for (k in part) {
            if (Object.prototype.hasOwnProperty.call(part, k)) repl[k] = part[k];
          }
          out[at] = repl;
        }
        return;
      }
      if (part.type === 'reasoning' && reasoningAlreadyShown(part, out)) return;
      seen[key] = 1;
      out.push(part);
    }
    var i;
    for (i = 0; i < existing.length; i++) add(existing[i], false);
    for (i = 0; i < incoming.length; i++) add(incoming[i], true);
    var bare = unkeyedText(incoming) || unkeyedText(existing) || moved.trim();
    if (!bare) return out;
    var stretches = [];
    var last = -1;
    for (i = 0; i < out.length; i++) {
      if (stretchOf(out[i]) != null) { stretches.push(i); last = i; }
    }
    if (last < 0) {
      out.push({ type: 'text', text: bare });
      return out;
    }
    for (i = 0; i < stretches.length - 1; i++) {
      if (String(out[stretches[i]].text || '').trim() === bare) return out;
    }
    var earlier = [];
    for (i = 0; i < stretches.length - 1; i++) {
      var bit = String(out[stretches[i]].text || '').trim();
      if (bit) earlier.push(bit);
    }
    var prefix = earlier.join('\n\n');
    var use = bare;
    if (prefix && bare.indexOf(prefix) === 0) use = bare.slice(prefix.length).trim();
    if (!use) return out;
    var cur = String(out[last].text || '').trim();
    // A tool already sits after this narration. The checkpoint's answer is
    // the next stretch, after that tool. Writing it into the narration left
    // the tool after the answer on reload (2026-12-09).
    if (last < out.length - 1) {
      if (cur && use.indexOf(cur) === 0) {
        var rest = use.slice(cur.length);
        if (!rest.trim()) return out;
        if (rest.indexOf('\n\n') < 0) {
          var grown = {};
          var gk;
          for (gk in out[last]) {
            if (Object.prototype.hasOwnProperty.call(out[last], gk)) grown[gk] = out[last][gk];
          }
          grown.text = mergeLiveStretch(cur, 0, use).live;
          grown.type = 'text';
          out[last] = grown;
          return out;
        }
        use = rest.trim();
      } else if (cur.indexOf(use) === 0) return out;
      var nxtStretch = 0;
      for (i = 0; i < out.length; i++) {
        var got = stretchOf(out[i]);
        if (got != null && got + 1 > nxtStretch) nxtStretch = got + 1;
      }
      out.push({ type: 'text', text: use, stretch: nxtStretch, placed: true });
      return out;
    }
    var doubled = use && cur.indexOf(use) === 0 && cur.slice(-use.length) === use
      && cur.length > use.length && cur.slice(0, cur.length - use.length).trim() === use;
    var sameStretch = use.indexOf(cur) === 0 || cur.indexOf(use) === 0;
    if (!doubled && !sameStretch && stretches.length > 1) {
      var more = 0;
      for (i = 0; i < out.length; i++) {
        var gotMore = stretchOf(out[i]);
        if (gotMore != null && gotMore + 1 > more) more = gotMore + 1;
      }
      out.push({ type: 'text', text: use, stretch: more, placed: true });
      return out;
    }
    var nextText = doubled
      ? use
      : (sameStretch ? mergeLiveStretch(cur, 0, use).live : use);
    var updated = {};
    var uk;
    for (uk in out[last]) {
      if (Object.prototype.hasOwnProperty.call(out[last], uk)) updated[uk] = out[last][uk];
    }
    updated.text = nextText;
    updated.type = 'text';
    out[last] = updated;
    return out;
  }

  function mergeParts(existing, incoming) {
    existing = (existing || []).filter(function (p) { return p && typeof p === 'object'; });
    incoming = (incoming || []).filter(function (p) { return p && typeof p === 'object'; });
    if (anyStretch(existing) || anyStretch(incoming)) return mergeOrdered(existing, incoming);
    var oldText = textOf(existing);
    var newText = textOf(incoming);
    var out = [];
    var seen = {};

    function add(part, replace) {
      if (part.type === 'text') return;
      var key = partKey(part);
      if (seen[key]) {
        if (replace && part.type === 'hitl') {
          for (var ri = 0; ri < out.length; ri++) {
            if (partKey(out[ri]) === key) { out[ri] = mergeHitlPart(out[ri], part); return; }
          }
        }
        if (replace && part.type === 'reasoning') {
          for (var rj = 0; rj < out.length; rj++) {
            if (partKey(out[rj]) === key) { out[rj] = mergeReasoningPart(out[rj], part); return; }
          }
        }
        if (replace && part.type === 'tool') {
          // With a call id the key is stable across running→done, so the
          // second stamp of a call arrives HERE rather than as a new part.
          // Dropping it (the old behavior for every duplicate key) would
          // freeze every tool row at "running".
          for (var rt = 0; rt < out.length; rt++) {
            if (partKey(out[rt]) === key) { out[rt] = mergeToolPart(out[rt], part); return; }
          }
        }
        if (replace && part.type === 'memory') {
          // The latest record of the turn's memory wins.
          for (var rm = 0; rm < out.length; rm++) {
            if (partKey(out[rm]) === key) { out[rm] = Object.assign({}, part); return; }
          }
        }
        if (replace && part.type === 'plan') {
          for (var rp = 0; rp < out.length; rp++) {
            if (partKey(out[rp]) === key) { out[rp] = Object.assign({}, part); return; }
          }
        }
        if (replace && part.type === 'thinking') {
          for (var rk = 0; rk < out.length; rk++) {
            if (partKey(out[rk]) === key) { out[rk] = mergeThinkingPart(out[rk], part); return; }
          }
        }
        return;
      }
      seen[key] = 1;
      out.push(part);
    }
    for (var i = 0; i < existing.length; i++) add(existing[i]);
    for (var j = 0; j < incoming.length; j++) add(incoming[j], true);

    if (
      oldText && newText && oldText.trim() !== newText.trim() &&
      newText.indexOf(oldText.length > 80 ? oldText.slice(0, 80) : oldText) !== 0
    ) {
      var displacedText = oldText;
      var oldS = oldText.trim();
      var newS = newText.trim();
      if (newS && oldS.slice(oldS.length - newS.length) === newS && oldS !== newS) {
        displacedText = oldS.slice(0, oldS.length - newS.length).trim();
      }
      var displaced = displacedText ? { type: 'reasoning', text: displacedText } : null;
      if (!displaced) {
        var chosenEarly = newText || oldText;
        if (chosenEarly) out.push({ type: 'text', text: chosenEarly });
        return out;
      }
      var rkey = partKey(displaced);
      if (seen[rkey]) {
        for (var di = 0; di < out.length; di++) {
          if (partKey(out[di]) === rkey) {
            out[di] = mergeReasoningPart(out[di], displaced);
            break;
          }
        }
      } else {
        out.unshift(displaced);
        seen[rkey] = 1;
      }
    }
    var chosen = newText || oldText;
    if (chosen) out.push({ type: 'text', text: chosen });
    return out;
  }

  function partsFromStream(streamed, finalText, activity) {
    var split = splitStreamAndFinal(streamed, finalText);
    var incoming = [];
    if (split.reasoning) incoming.push({ type: 'reasoning', text: split.reasoning });
    incoming = incoming.concat(activityToParts(activity));
    if (split.text) incoming.push({ type: 'text', text: split.text });
    return mergeParts([], incoming);
  }

  /** Wall clock, in one place so a test can pin it. */
  function nowMs() {
    if (typeof root.__kazmaNowMs === 'function') return root.__kazmaNowMs();
    return Date.now();
  }

  function empty(turnId) {
    return {
      turnId: String(turnId || ''),
      // Delivery order of FRAMES on this thread.
      seq: 0,
      // Authoritative revision of this TURN's durable state, as the server
      // stamped it. A different counter from `seq`, deliberately: one
      // orders frames, the other orders writes, and
      // UNIFIED_TURN_BLOCK.md §6 forbids comparing them.
      rev: 0,
      schema: 0,
      // Elapsed time as the SERVER last reported it, and the local instant
      // that report arrived. The header may tick a display forward from
      // `elapsedAtMs`; it may not treat the result as a fact about the
      // turn, and it never restarts the clock on reconnect (plan §3).
      // Deriving elapsed from a client clock is how the live task card
      // printed "Done 0s" while the graph was still working.
      elapsedS: 0,
      elapsedAtMs: 0,
      seen: {},
      status: 'streaming',
      // A person stopped the turn: asked (`stopping`), and the server's word
      // that it took (`stopped`, with status 'done'). Never set by a guess.
      stopping: false,
      stopped: false,
      model: '',
      stream: '',
      // The stretch streaming after the turn's first tool call. It is the
      // live last row of the progress panel, never a text part, until the
      // next tool settles it or the turn's end makes it the answer.
      narrationLive: '',
      // How much of narrationLive the journal replay has already matched.
      // 0 appends. -1 means a snapshot seeded the stretch and the next
      // chunk must be aligned before anything is appended.
      liveAck: 0,
      parts: [],
    };
  }

  function eventKey(ev) {
    if (ev && ev.seq != null && ev.seq !== '' && Number(ev.seq) > 0) {
      return 'seq:' + String(ev.seq);
    }
    var t = String((ev && ev.type) || '');
    if (t === 'hitl' || t === 'approval_required' || t === 'approval_needed'
        || t === 'paused_for_approval') {
      var iid = String((ev && (ev.interrupt_id
        || (ev.payload && ev.payload.interrupt_id))) || '');
      var hs = String((ev && ev.state) || '');
      return 'hitl:' + iid + ':' + hs;
    }
    var step = (ev && ev.step) || {};
    // A step with an id ('tool#<call id>') is that step's own event: two
    // calls of one tool whose arguments open alike are two rows. Keyed by
    // name, state and the first 40 characters of the detail, the second
    // call's start and end were taken for the first's and dropped -- live
    // 2026-11-05 a turn ran 16 calls and showed 12, a failed one "Done".
    if (t === 'progress' && step.id) {
      var pd = String(step.detail || '');
      return 'p:' + String(step.id) + ':' + String(step.state || '') + ':'
        + pd.length + ':' + pd.slice(0, 40);
    }
    var c = String((ev && (ev.content || ev.reply || step.title || '')) || '');
    var st = String(step.state || ev.state || '');
    var d = String(step.detail || ev.detail || '').slice(0, 40);
    return 'h:' + t + ':' + c.length + ':' + c.slice(0, 48) + ':' + st + ':' + d;
  }

  function replaceToolPart(parts, incoming) {
    var name = String((incoming && (incoming.name || incoming.title)) || '');
    var callId = toolCallIdOf(incoming);
    var next = (parts || []).slice();
    var found = -1;
    for (var i = next.length - 1; i >= 0; i--) {
      if (!next[i] || next[i].type !== 'tool') continue;
      if (callId) {
        // Identity beats name. Two concurrent calls to one tool used to
        // land on the same row because "last part with this name" was the
        // only handle there was.
        if (toolCallIdOf(next[i]) === callId) { found = i; break; }
        continue;
      }
      if (String(next[i].name || next[i].title || '') === name
          && !toolCallIdOf(next[i])) {
        found = i;
        break;
      }
    }
    if (found >= 0) {
      next[found] = mergeToolPart(next[found], incoming);
      return next;
    }
    return mergeParts(next, [incoming]);
  }

  /**
   * Move streamed narration into the thoughts region.
   *
   * Called the moment a turn produces a tool call or a gate: whatever the
   * model said BEFORE asking to act was thinking out loud, not the reply.
   *
   * Without this the narration sits in the answer region until something
   * displaces it. Mid-turn there is no final text to compare against, so
   * `splitStreamAndFinal(stream, stream)` classifies everything streamed
   * as `text`; the separation only happens retroactively when a differing
   * final arrives — which on a resume leg is the backfill frame. The
   * reader sees the text swap the instant they click Approve.
   *
   * `stream` is cleared as well, because the next leg's tokens append to
   * it: leaving it would let `partsFromStream` rebuild a text part
   * containing the narration we just folded away.
   *
   * Idempotent (invariant U04): with no text part left there is nothing
   * to move, so a replayed or duplicated frame is a no-op.
   */
  function foldNarration(doc) {
    if (!doc || doc.status === 'done') return doc;
    var parts = doc.parts || [];
    var narration = '';
    var kept = [];
    for (var i = 0; i < parts.length; i++) {
      var p = parts[i];
      if (p && p.type === 'text') {
        var t = String(p.text || '').trim();
        if (t) narration = t;
        continue;
      }
      kept.push(p);
    }
    // A stretch that streamed straight into the panel (the turn is already
    // stepped) settles here too, so it stays in the panel and leaves the
    // live row. Skip it when the text part already holds the same words.
    var live = String(doc.narrationLive || '').trim();
    if (live && narration.indexOf(live) === -1) {
      narration = narration ? narration.replace(/\s+$/, '') + '\n\n' + live : live;
    }
    doc.narrationLive = '';
    doc.liveAck = 0;
    if (!narration) return doc;
    doc.parts = mergeParts(kept, [{ type: 'reasoning', text: narration }]);
    doc.stream = '';
    return doc;
  }

  /** True once this turn has called a tool. Later streamed text is a step,
   *  not the answer, until the turn ends. */
  function turnIsStepped(doc) {
    var parts = (doc && doc.parts) || [];
    for (var i = 0; i < parts.length; i++) {
      if (parts[i] && parts[i].type === 'tool') return true;
    }
    return false;
  }

  /** The plan step running now: the key (`id`, else `n`) of the latest plan
   *  part's running step, or ''. A tool records it when it starts, so the
   *  plan outline can fold each tool under the step that called it (the
   *  owner's long-task steps, option B, 10 Dec). Mirrors
   *  turn_document.py:running_plan_step. */
  function runningPlanStep(parts) {
    parts = parts || [];
    for (var i = parts.length - 1; i >= 0; i--) {
      var p = parts[i];
      if (!p || p.type !== 'plan' || !Array.isArray(p.steps)) continue;
      for (var j = 0; j < p.steps.length; j++) {
        var s = p.steps[j] || {};
        if (s.status === 'running') return planStepKey(s);
      }
      return '';
    }
    return '';
  }

  /** A plan step's key: its id, else its number. */
  function planStepKey(step) {
    if (!step) return '';
    return String(step.id || '') || (step.n != null ? String(step.n) : '');
  }

  function eventToParts(ev) {
    var type = String((ev && ev.type) || '');
    var step = (ev && ev.step) || {};
    if (type === 'progress' && step && step.kind) {
      return activityToParts([step]);
    }
    if (type === 'tool_start' || type === 'tool_call' || type === 'tool_lifecycle') {
      var toolState = ev.status === 'tool_completed' ? 'done'
        : (ev.status === 'tool_failed' ? 'failed' : 'running');
      var inputs = String(ev.inputs || ev.args || ev.detail || step.detail || '');
      var startPart = {
        type: 'tool',
        name: String(ev.tool_name || ev.name || step.title || 'tool'),
        result: String(ev.result || ev.error || inputs),
        summary: inputs.slice(0, 240),
        state: toolState,
      };
      if (ev.tool_call_id) startPart.call_id = String(ev.tool_call_id);
      return [startPart];
    }
    if (type === 'tool_result') {
      var endPart = {
        type: 'tool',
        name: String(ev.tool_name || ev.name || 'tool'),
        result: String(ev.result || ev.detail || ''),
        // A call refused before it ran, or failing, ends failed (FA-253).
        state: ev.state === 'failed' ? 'failed' : 'done',
      };
      if (ev.tool_call_id) endPart.call_id = String(ev.tool_call_id);
      return [endPart];
    }
    if (type === 'status' || type === 'status_update') {
      var title = String((ev.message || ev.title || ev.status || step.title || '')).trim();
      if (!title) return [];
      return [{ type: 'status', title: title, state: 'running' }];
    }
    return [];
  }

  // An action has one start boundary even when multiple transports/reporters
  // describe it. A later update must not consume the next model invocation's
  // text. Use document identity, not event sequence or rendered content.
  // Callers require an action ID before destructive reclassification: legacy
  // telemetry without identity cannot establish a new stream boundary.
  function hasPart(doc, part) {
    var key = partKey(part);
    return (doc.parts || []).some(function (existing) {
      return partKey(existing) === key;
    });
  }

  /** Keep the longer of two copies of one stretch. Never shrink. */
  function mergeLiveStretch(current, ack, incoming) {
    current = String(current || '');
    incoming = String(incoming || '');
    if (!incoming) return { live: current, ack: ack };
    if (!current || incoming.indexOf(current) === 0) {
      if (current.length >= incoming.length) return { live: current, ack: ack };
      return { live: incoming, ack: -1 };
    }
    if (current.indexOf(incoming) === 0 || current.slice(-incoming.length) === incoming) {
      return { live: current, ack: ack };
    }
    if (incoming.slice(-current.length) === current || incoming.length > current.length) {
      return { live: incoming, ack: -1 };
    }
    return { live: current, ack: ack };
  }

  /**
   * Apply one journal delta to the live stretch.
   *
   * A snapshot seeds the stretch, then the journal replays from an older
   * cursor. Those chunks are already in the seed. Appending them showed
   * the stretch twice. Chunks after the seed append, as a live token does.
   */
  function absorbLive(live, ack, chunk) {
    live = String(live || '');
    chunk = String(chunk || '');
    ack = Number(ack);
    if (!isFinite(ack)) ack = 0;
    if (!chunk) return { live: live, ack: ack };
    if (ack >= live.length) {
      var grown = live + chunk;
      return { live: grown, ack: grown.length };
    }
    if (ack < 0) {
      var at = live.lastIndexOf(chunk);
      if (at >= 0) return { live: live, ack: at + chunk.length };
      var added = live + chunk;
      return { live: added, ack: added.length };
    }
    if (live.slice(ack, ack + chunk.length) === chunk) {
      return { live: live, ack: ack + chunk.length };
    }
    var later = live.indexOf(chunk, ack);
    if (later >= 0) return { live: live, ack: later + chunk.length };
    var tail = live + chunk;
    return { live: tail, ack: tail.length };
  }

  function reasoningText(parts) {
    var text = '';
    for (var i = 0; i < (parts || []).length; i++) {
      var p = parts[i];
      if (p && p.type === 'reasoning' && String(p.text || '').trim()) {
        text = String(p.text).trim();
      }
    }
    return text;
  }

  /**
   * An open turn's checkpoint text stays the text part it already is.
   *
   * Moving it into a side buffer painted it twice (the answer and the
   * live row) or hid it. A replay must not append the seed again, so the
   * next chunk is aligned (`liveAck` -1) instead of concatenated.
   * A text part that starts with the folded narration is the glued
   * checkpoint: the prefix is already a reasoning part, and only the
   * suffix is this stretch.
   */
  function peelGluedText(next) {
    var reasoning = reasoningText(next.parts);
    if (!reasoning) return;
    var parts = next.parts || [];
    for (var i = parts.length - 1; i >= 0; i--) {
      var p = parts[i];
      if (!p || p.type !== 'text') continue;
      var t = String(p.text || '').trim();
      if (t.indexOf(reasoning) === 0 && t !== reasoning) {
        var copy = {};
        var k;
        for (k in p) {
          if (Object.prototype.hasOwnProperty.call(p, k)) copy[k] = p[k];
        }
        copy.text = t.slice(reasoning.length).trim();
        parts[i] = copy;
      }
      break;
    }
  }

  function liftOpenStretch(next, ev) {
    if (!(ev.open || ev.pending)) return next;
    peelGluedText(next);
    var parts = next.parts || [];
    var last = parts.length ? parts[parts.length - 1] : null;
    if (last && last.type === 'text') next.liveAck = -1;
    next.narrationLive = '';
    // A stepped turn that is still open is streaming, unless a gate is
    // waiting. A plain reply keeps the status hydrate already chose.
    if (turnIsStepped(next)) {
      var hitl = hitlPartOf(next.parts);
      if (!(hitl && String(hitl.state || 'pending') === 'pending')) {
        next.status = 'streaming';
      }
    }
    return next;
  }

  /** The stretch still being written: the trailing text part. */
  function openTextIndex(parts) {
    if (!parts || !parts.length) return -1;
    var last = parts[parts.length - 1];
    return (last && last.type === 'text') ? parts.length - 1 : -1;
  }

  function nextStretch(parts) {
    var n = 0;
    for (var i = 0; i < (parts || []).length; i++) {
      var s = stretchOf(parts[i]);
      if (s != null && s + 1 > n) n = s + 1;
    }
    return n;
  }

  /**
   * Write *chunk* into the open text stretch. A tool, a thought or a gate
   * closes the stretch: the next chunk starts a new part after it, and
   * the earlier part stays where it was.
   */
  function writeChunk(next, chunk, full) {
    chunk = String(chunk || '');
    if (!chunk) return;
    var parts = (next.parts || []).slice();
    var at = openTextIndex(parts);
    var part;
    if (at < 0) {
      part = { type: 'text', text: '', stretch: nextStretch(parts) };
      parts.push(part);
      at = parts.length - 1;
      next.liveAck = 0;
    } else {
      part = {};
      var k;
      for (k in parts[at]) {
        if (Object.prototype.hasOwnProperty.call(parts[at], k)) part[k] = parts[at][k];
      }
      if (part.stretch == null || part.stretch === '') part.stretch = nextStretch(parts.slice(0, at));
      parts[at] = part;
    }
    var absorbed = full
      ? mergeLiveStretch(String(part.text || ''), next.liveAck, chunk)
      : absorbLive(String(part.text || ''), next.liveAck, chunk);
    part.text = absorbed.live;
    next.liveAck = absorbed.ack;
    next.parts = parts;
    next.narrationLive = '';
    next.stream = String(part.text || '');
    next.status = 'streaming';
  }

  /** The turn's end: the last stretch is the answer. Earlier stretches stay. */
  function settleAnswer(next, finalText) {
    finalText = String(finalText || '').trim();
    if (!finalText) return;
    var parts = (next.parts || []).slice();
    var stretches = [];
    var i;
    for (i = 0; i < parts.length; i++) {
      if (parts[i] && parts[i].type === 'text') stretches.push(i);
    }
    if (!stretches.length) {
      parts.push({ type: 'text', text: finalText, stretch: 0 });
      next.parts = parts;
      next.stream = finalText;
      return;
    }
    var last = stretches[stretches.length - 1];
    // A plain reply has one stretch. When the terminal text is a different
    // sentence, the stream was not the answer: keep it as reasoning, the
    // same rule partsFromStream has always used. A stepped turn does not
    // do this — its earlier stretches are already their own parts.
    if (stretches.length === 1 && !turnIsStepped(next)) {
      var only = String(parts[last].text || '').trim();
      if (only && only !== finalText && finalText.indexOf(only) !== 0 && only.indexOf(finalText) !== 0) {
        var kept = [];
        for (i = 0; i < parts.length; i++) {
          if (i !== last) kept.push(parts[i]);
        }
        next.parts = mergeParts(kept, partsFromStream(only, finalText));
        next.stream = finalText;
        return;
      }
    }
    for (i = 0; i < stretches.length - 1; i++) {
      if (String(parts[stretches[i]].text || '').trim() === finalText) return;
    }
    var earlier = [];
    for (i = 0; i < stretches.length - 1; i++) {
      var bit = String(parts[stretches[i]].text || '').trim();
      if (bit) earlier.push(bit);
    }
    var prefix = earlier.join('\n\n');
    var use = finalText;
    if (prefix && finalText.indexOf(prefix) === 0) use = finalText.slice(prefix.length).trim();
    if (!use) return;
    // Trimmed, as the final text is: a live stretch after a tool starts with
    // a blank line, and read with it the final copy of the same answer
    // looked like another sentence and was drawn under it (2026-12-16).
    var cur = String(parts[last].text || '').trim();
    if (!(use.indexOf(cur) === 0 || cur.indexOf(use) === 0)) {
      // A different sentence is the next stretch, not a rewrite of the
      // narration already on screen.
      parts.push({ type: 'text', text: use, stretch: nextStretch(parts) });
      next.parts = parts;
      next.stream = use;
      return;
    }
    var nextText = mergeLiveStretch(cur, 0, use).live;
    var copy = {};
    var k;
    for (k in parts[last]) {
      if (Object.prototype.hasOwnProperty.call(parts[last], k)) copy[k] = parts[last][k];
    }
    if (copy.stretch == null || copy.stretch === '') copy.stretch = stretches.length - 1;
    copy.text = nextText;
    parts[last] = copy;
    next.parts = parts;
    next.stream = nextText;
  }

  function applyEvent(doc, ev) {
    if (!doc) doc = empty('');
    ev = ev || {};
    var key = eventKey(ev);
    if (doc.seen && doc.seen[key]) return doc;
    var next = {
      turnId: doc.turnId || String(ev.turn_id || ev.turnId || ''),
      seq: doc.seq || 0,
      rev: Number(doc.rev || 0),
      schema: Number(doc.schema || 0),
      elapsedS: Number(doc.elapsedS || 0),
      elapsedAtMs: Number(doc.elapsedAtMs || 0),
      seen: {},
      status: doc.status || 'streaming',
      stopping: !!doc.stopping,
      stopped: !!doc.stopped,
      model: doc.model || '',
      stream: doc.stream || '',
      narrationLive: String(doc.narrationLive || ''),
      liveAck: (doc.liveAck == null ? 0 : Number(doc.liveAck)),
      parts: (doc.parts || []).slice(),
    };
    var sk;
    for (sk in (doc.seen || {})) {
      if (Object.prototype.hasOwnProperty.call(doc.seen, sk)) next.seen[sk] = 1;
    }
    next.seen[key] = 1;
    var seq = Number(ev.seq);
    if (seq > next.seq) next.seq = seq;
    if (ev.model) next.model = String(ev.model);
    if (ev.turn_id && !next.turnId) next.turnId = String(ev.turn_id);

    var type = String(ev.type || '');
    if (type === 'stop_requested' || type === 'stop_refused') {
      next.stopping = type === 'stop_requested' && doc.status !== 'done';
      return next;
    }
    if (type === 'stopped') {
      next.stopping = false;
      next.stopped = true;
      next.narrationLive = '';
      next.liveAck = 0;
      next.status = 'done';
      // The server released its approvals with it: none is still asking.
      for (var sp = 0; sp < next.parts.length; sp++) {
        if (next.parts[sp] && next.parts[sp].type === 'hitl' && next.parts[sp].state === 'pending') {
          next.parts[sp] = mergeHitlPart(next.parts[sp], { type: 'hitl', state: 'denied' });
        }
      }
      return next;
    }
    if (type === 'hydrate') {
      // ── U05: an old snapshot cannot regress an authoritative revision ──
      // /messages and /status are fetched in parallel on every resync, and
      // a slow response can land after newer state is already applied.
      // Without a revision the only defence was that mergeParts happens to
      // be additive, which says nothing about `status`: a stale row could
      // still stamp the turn done, or paused, over the truth.
      var evRev = Number(ev.rev);
      if (!isFinite(evRev) || evRev < 0) evRev = 0;
      if (evRev > 0 && evRev < Number(doc.rev || 0)) return doc;
      if (evRev > next.rev) next.rev = evRev;
      var evSchema = Number(ev.schema);
      if (isFinite(evSchema) && evSchema > next.schema) next.schema = evSchema;
      if (Array.isArray(ev.parts) && ev.parts.length) {
        // MERGE, never replace. A snapshot covers what was DURABLE when it
        // was taken; tokens streamed since are not in it, so assigning it
        // over the document dropped live content, and an omitted part is
        // ambiguity, not an authoritative removal (plan §5, §6.6).
        // Replacement needs explicit removal semantics, which no producer
        // sends today.
        // One sentence cannot be both the thinking and the reply.
        //
        // A paused row carries BOTH: `_hitl_persist_parts` writes the
        // narration as `reasoning`, while the text checkpoints written
        // during streaming (`DurablePresentation`) already left a `text`
        // part with the same string, and upsert merges rather than
        // replaces. Merging the snapshot verbatim therefore put the
        // narration back in the answer region (measured in the live
        // page, 2026-09-20).
        //
        // When a snapshot contradicts itself this way the CLASSIFICATION
        // wins: something deliberately said "this is a thought", and
        // nothing deliberately said "this is the answer".
        var thoughts = {};
        var ti2;
        for (ti2 = 0; ti2 < ev.parts.length; ti2++) {
          var tp = ev.parts[ti2];
          if (tp && tp.type === 'reasoning' && String(tp.text || '').trim()) {
            thoughts[String(tp.text).trim()] = 1;
          }
        }
        var incoming = [];
        for (ti2 = 0; ti2 < ev.parts.length; ti2++) {
          var ip = ev.parts[ti2];
          if (ip && ip.type === 'text' && thoughts[String(ip.text || '').trim()]) {
            continue;
          }
          incoming.push(ip);
        }
        next.parts = mergeParts(next.parts, incoming);
      }
      // The `content` column is the row's text WITHOUT a classification:
      // at a pause the server stores the narration there and records in
      // `parts` that it is a thought (`_hitl_persist_parts`). Re-adding it
      // as a text part here put it straight back under the CoT block one
      // event after the gate folded it away — measured in the live page,
      // 2026-09-20.
      //
      // So: if this snapshot's own parts already call this exact text a
      // thought, believe them. Legacy rows, which carry content and no
      // parts, are unaffected.
      if (ev.content) {
        var evText = String(ev.content);
        var asThought = evText.trim();
        var classified = false;
        if (asThought && Array.isArray(ev.parts)) {
          for (var ci = 0; ci < ev.parts.length; ci++) {
            var cp = ev.parts[ci];
            if (cp && (cp.type === 'reasoning' || cp.type === 'text')
                && String(cp.text || '').trim() === asThought) {
              classified = true;
              break;
            }
          }
        }
        if (!classified) {
          next.parts = mergeParts(next.parts, [{ type: 'text', text: evText }]);
          next.stream = evText;
        }
      }
      // Activity is DERIVED from parts, so folding both in double-counts.
      // A stored row carries both (the /messages serializer sends
      // `parts` and `activity`), and activity_of renders a gate as a
      // status row — which activityToParts turned back into a `status`
      // part keyed status:Approved, distinct from the hitl part it came
      // from. Every reload grew one phantom row per gate. Only consult
      // activity when there are no parts to derive it from, which is the
      // legacy row this branch exists for.
      var hadParts = Array.isArray(ev.parts) && ev.parts.length;
      if (!hadParts && Array.isArray(ev.activity) && ev.activity.length) {
        next.parts = mergeParts(next.parts, activityToParts(ev.activity));
      }
      // The gate that matters is the one still waiting, not the newest one:
      // a turn that paused twice ends with the SECOND gate's part even while
      // the first is what the graph is blocked on.
      var hydratedHitl = hitlPartOf(next.parts);
      var hState = hydratedHitl ? String(hydratedHitl.state || 'pending') : '';
      if (hState === 'pending' && (ev.open || ev.pending)) next.status = 'paused';
      else if ((hState === 'approved' || hState === 'denied' || hState === 'inflight')
          && (ev.open || ev.pending)) next.status = 'streaming';
      else next.status = (ev.open || ev.pending) ? 'paused' : 'done';
      if (ev.stopped) {
        next.stopping = false;
        next.stopped = true;
        next.status = 'done';
      }
      peelGluedText(next);
      return liftOpenStretch(next, ev);
    }
    if (type === 'token' || type === 'llm_delta') {
      // A socket joining mid-stream can deliver done before the POST's
      // first token. That unseen token would reopen the answer, and the
      // POST's own done is already in seen. Keep newer output eligible.
      if (doc.status === 'done' && seq > 0 && seq < doc.seq) return doc;
      // Every stretch is a text part, in the order it was written. A tool
      // below it does not move it. Before the first tool this part is the
      // answer; after it, a later stretch is, and only once the turn ends.
      writeChunk(next, String(ev.content || ''), !!ev.full);
      return next;
    }
    if (type === 'task_plan') {
      // The runtime task's plan. One part; a later frame replaces it.
      // Absent when the runtime switch is off: the server sends no frame.
      var rawSteps = Array.isArray(ev.steps) ? ev.steps : [];
      var planSteps = [];
      for (var ps = 0; ps < rawSteps.length; ps++) {
        var src = rawSteps[ps];
        if (!src || typeof src !== 'object') continue;
        var st = String(src.status || 'pending');
        if (st !== 'pending' && st !== 'running' && st !== 'done' && st !== 'blocked' && st !== 'failed') {
          st = 'pending';
        }
        planSteps.push({
          n: Number(src.n) || (ps + 1),
          id: String(src.id || ''),
          title: String(src.title || ''),
          status: st,
          kind: String(src.kind || ''),
        });
      }
      next.parts = mergeParts(next.parts, [{
        type: 'plan',
        steps: planSteps,
        waiting: !!ev.waiting,
      }]);
      return next;
    }
    if (type === 'thinking') {
      // The model's thinking text (the `thinking` frame): its own part,
      // never the answer -- `stream` and the text part are untouched.
      var thought = String(ev.content || '');
      if (!thought) return doc;
      var segment = String(ev.segment || '');
      var sofar = '';
      for (var ti = 0; ti < next.parts.length; ti++) {
        var tp = next.parts[ti];
        if (tp && tp.type === 'thinking' && String(tp.segment || '') === segment) {
          sofar = String(tp.text || '');
        }
      }
      next.parts = mergeParts(next.parts, [{ type: 'thinking', segment: segment, text: sofar + thought }]);
      return next;
    }
    if (type === 'turn_heartbeat') {
      // The one frame that carries a server-measured elapsed. Monotone:
      // a replayed older heartbeat must not walk the clock backwards.
      var hb = Number(ev.elapsed_s);
      if (isFinite(hb) && hb >= next.elapsedS) {
        next.elapsedS = hb;
        next.elapsedAtMs = nowMs();
      }
      return next;
    }
    if (type === 'done' || type === 'turn_complete') {
      var doneMs = Number(ev.duration_ms);
      if (isFinite(doneMs) && doneMs > 0) {
        var doneS = doneMs / 1000;
        if (doneS >= next.elapsedS) next.elapsedS = doneS;
        next.elapsedAtMs = nowMs();
      }
      // A pause has not answered. The narration is already the text
      // stretches; the frame's content must not be copied in again.
      // A finished turn's last stretch is the answer and stays where it
      // streamed. Earlier stretches stay above it.
      next.narrationLive = '';
      if (ev.interrupted) {
        var said = String(ev.content || '').trim();
        if (said && textOf(next.parts).indexOf(said) < 0) writeChunk(next, said, true);
        next.status = 'paused';
        next.liveAck = 0;
        return next;
      }
      settleAnswer(next, String(ev.content || next.stream || ''));
      next.liveAck = 0;
      next.status = 'done';
      return next;
    }
    if (type === 'capacity') {
      var reply = String(ev.reply || ev.content || '');
      if (reply) {
        next.parts = mergeParts(next.parts, partsFromStream(next.stream, reply));
        next.stream = reply;
      }
      next.narrationLive = '';
      next.liveAck = 0;
      next.status = 'done';
      return next;
    }
    if (type === 'hitl' || type === 'approval_needed' || type === 'paused_for_approval'
        || type === 'approval_required') {
      var hitlState = String(ev.state || 'pending');
      var hitlPayload = ev.payload || ev;
      var iid = String(ev.interrupt_id || (hitlPayload && hitlPayload.interrupt_id) || '');
      var hitlPart = {
        type: 'hitl',
        tool: String(ev.tool || (ev.step && ev.step.title) || ''),
        state: hitlState,
        interrupt_id: iid,
        payload: hitlPayload,
      };
      // Carried only when THIS client watched the decision happen. The
      // renderer lets it outrank a stale gate-registry row; see the hydrate
      // branch, which strips it, because a part read back from the server is
      // never this tab's live decision.
      if (ev.view && typeof ev.view === 'object') hitlPart.view = ev.view;
      else if (hitlPayload && typeof hitlPayload === 'object' && hitlPayload.view
          && typeof hitlPayload.view === 'object') {
        hitlPart.view = hitlPayload.view;
      }
      // Only a NEW request starts a boundary. Claims, settlement, and repeat
      // announcements describe the earlier request, potentially while the
      // next response is already streaming. Folding on those erased both
      // the answer region and its token prefix until another token arrived.
      // A new request does not move the text already on screen. The
      // stretch stays; the gate is a row above the answer, not a fold.
      if (hitlState === 'pending' && iid && !hasPart(next, hitlPart)) {
        next.narrationLive = '';
      }
      next.parts = mergeParts(next.parts, [hitlPart]);
      // Any pending gate pauses the turn — not just the newest one. With one
      // part per gate, "the last hitl part" is the gate asked most recently,
      // which after a sequential approve is the SETTLED one; reading status
      // off it reported "streaming" while the graph sat blocked.
      var mergedHitl = hitlPartOf(next.parts);
      var resolved = String((mergedHitl && mergedHitl.state) || hitlState);
      if (doc.status === 'done' || doc.status === 'error') return next;
      if (resolved === 'pending') next.status = 'paused';
      else if (resolved === 'approved' || resolved === 'denied' || resolved === 'inflight') {
        next.status = 'streaming';
      } else if (next.status === 'paused') {
        // A settled gate is not a completed turn. Only the turn's terminal
        // event can close it; further model output may still be in flight.
        next.status = 'streaming';
      }
      return next;
    }
    var extra = eventToParts(ev);
    if (extra.length) {
      var toolish = extra.length === 1 && extra[0].type === 'tool';
      // A tool STARTING is the same signal a gate is: the model said
      // something and then asked to act, so what it said was thinking.
      // Only on start -- a tool_result arriving must not fold whatever
      // the next leg has already begun streaming.
      // A tool starting closes the open stretch. The text stays where it
      // streamed; the tool is the next part. A result must not move it.
      if (toolish && String(extra[0].state || '') === 'running'
          && toolCallIdOf(extra[0]) && !hasPart(next, extra[0])) {
        next.narrationLive = '';
        next.liveAck = 0;
      }
      if (toolish && !extra[0].step && !hasPart(next, extra[0])) {
        var runningStep = runningPlanStep(next.parts);
        if (runningStep) extra[0].step = runningStep;
      }
      next.parts = toolish
        ? replaceToolPart(next.parts, extra[0])
        : mergeParts(next.parts, extra);
    }
    return next;
  }

  /**
   * Stable id for an assistant row that never got a turn_id.
   *
   * MUST equal turn_document.py:legacy_turn_id byte for byte. It did not:
   * Python hashed with sha256[:16] and this used a 32-bit string hash, so
   * the same stored row was "legacy-879abd24dca7291f" on the server and
   * "legacy-9587b3b6" in the browser. Both suites were green because each
   * had its own examples — the drift shared fixtures exist to catch
   * (UNIFIED_TURN_BLOCK_PHASE0.md §6.1).
   *
   * Two FNV-1a-32 passes with different offset bases give 64 bits without
   * 64-bit arithmetic, which JavaScript cannot do exactly. sha256 was the
   * other option and would have meant shipping a hash implementation to
   * the browser for an id nobody verifies.
   */
  function legacyTurnId(msg) {
    msg = msg || {};
    var raw = String(msg.ts || '') + '|' + String(msg.content || '');
    return 'legacy-' + hex8(fnv1a32(raw, 0x811c9dc5))
      + hex8(fnv1a32(raw, 0x9e3779b1));
  }

  function hydrateMessage(msg) {
    if (!msg || typeof msg !== 'object') return msg;
    if (String(msg.role || '').toLowerCase() !== 'assistant') return msg;
    var out = {};
    var k;
    for (k in msg) {
      if (Object.prototype.hasOwnProperty.call(msg, k)) out[k] = msg[k];
    }
    var parts = Array.isArray(out.parts) ? out.parts : null;
    var activity = Array.isArray(out.activity) ? out.activity : null;
    if (!parts || !parts.length) {
      parts = partsFromStream('', String(out.content || ''), activity);
      if (parts && parts.length) out.parts = parts;
    }
    if (parts && parts.length && !(activity && activity.length)) {
      var derived = activityOf(parts);
      if (derived.length) out.activity = derived;
    }
    if (!String(out.turn_id || out.turnId || '').trim()) {
      out.turn_id = legacyTurnId(out);
    }
    return out;
  }

  function fromMessage(msg) {
    msg = hydrateMessage(msg || {});
    var doc = empty(String(msg.turn_id || msg.turnId || ''));
    return applyEvent(doc, {
      type: 'hydrate',
      turn_id: doc.turnId,
      content: msg.content || '',
      parts: msg.parts,
      activity: msg.activity,
      model: msg.model || '',
      open: msg.open,
      pending: msg.pending,
      stopped: msg.stopped,
      // Carried so a later resync can tell this snapshot's age. A row from
      // before revisions existed reads as 0, which is older than anything.
      rev: msg.rev,
      schema: msg.schema,
    });
  }

  function _esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function _planTone(status) {
    if (status === 'done') return 'tone-success';
    if (status === 'running') return 'tone-accent';
    if (status === 'blocked' || status === 'failed') return 'tone-danger';
    return 'tone-muted';
  }

  function _planMark(status) {
    var tone = _planTone(status);
    var cls = 'task-plan-mark ' + tone;
    if (status === 'done') return '<span class="' + cls + '" data-mark="done" aria-hidden="true">\u2713</span>';
    if (status === 'running') {
      return '<span class="' + cls + '" data-mark="running" aria-hidden="true"><span class="task-plan-spin"></span></span>';
    }
    if (status === 'blocked') return '<span class="' + cls + '" data-mark="blocked" aria-hidden="true">!</span>';
    if (status === 'failed') return '<span class="' + cls + '" data-mark="failed" aria-hidden="true">\u2715</span>';
    if (status === 'unfinished') return '<span class="' + cls + '" data-mark="unfinished" aria-hidden="true">\u2013</span>';
    return '<span class="' + cls + '" data-mark="pending" aria-hidden="true"></span>';
  }

  /**
   * The plan as a FINISHED turn shows it: a step still running or pending
   * is "unfinished" (not done), unless the task waits for the person. No
   * turn drives it any more; the card showed step 1 running under a
   * "Completed" header (live 2026-12-15). The server says the same of a
   * task that ended (plan_card.step_status); this also holds for a turn
   * stored before that, or one whose task never recorded its end.
   */
  function planAtTurnEnd(part) {
    if (!part || part.waiting || !Array.isArray(part.steps)) return part;
    var changed = false;
    var steps = part.steps.map(function (s) {
      var st = String((s && s.status) || '');
      if (st !== 'running' && st !== 'pending') return s;
      changed = true;
      var copy = {};
      for (var k in s) if (Object.prototype.hasOwnProperty.call(s, k)) copy[k] = s[k];
      copy.status = 'unfinished';
      return copy;
    });
    if (!changed) return part;
    var out = {};
    for (var key in part) if (Object.prototype.hasOwnProperty.call(part, key)) out[key] = part[key];
    out.steps = steps;
    return out;
  }

  /** The turn's plan part (the last `plan` with steps), or null. */
  function planOf(parts) {
    parts = parts || [];
    for (var i = parts.length - 1; i >= 0; i--) {
      var p = parts[i];
      if (p && p.type === 'plan' && Array.isArray(p.steps) && p.steps.length) return p;
    }
    return null;
  }

  /** Whether a tool part is on screen: a row in the flow, or folded under
   *  its plan step. The one rule the view's rows and the header's count
   *  both read: a `task_plan` call is drawn as the plan card, never as a
   *  tool, while the card is shown ("5 tools" over 2 rows, live 11 Dec). */
  function toolShown(part, planShown) {
    if (!part || part.type !== 'tool') return false;
    return !(planShown && String(part.name || '') === 'task_plan');
  }

  /** The plan card. *words* supplies the catalog strings (title, count, status, waiting).
   *  *blockDir* is KazmaBidi.blockDir. Each step title sits in its own direction.
   *  The status word is the visible label at the row's end; the mark shares its colour. */
  function _planToolsHtml(tools, words, blockDir) {
    var html = '<ul class="task-plan-tools">';
    for (var t = 0; t < tools.length; t++) {
      var tool = tools[t] || {};
      var state = String(tool.state || 'done');
      var mark = (state === 'running' || state === 'pending') ? 'run'
        : ((state === 'failed' || state === 'error') ? 'bad' : 'ok');
      var name = String(tool.name || 'tool');
      var label = typeof words.toolName === 'function' ? String(words.toolName(name) || name) : name;
      var summary = String(tool.summary || '').split('\n')[0].slice(0, 160);
      var sdir = 'auto';
      if (summary && typeof blockDir === 'function') {
        var sd = String(blockDir(summary) || '');
        if (sd === 'ltr' || sd === 'rtl') sdir = sd;
      }
      html += '<li class="task-plan-tool" data-state="' + _esc(mark) + '">'
        + '<span class="task-plan-tool-mark" data-mark="' + _esc(mark) + '" aria-hidden="true">'
        + (mark === 'run' ? '<span class="task-plan-spin"></span>' : (mark === 'bad' ? '\u2715' : '\u2713'))
        + '</span><span class="task-plan-tool-name" translate="no">' + _esc(label) + '</span>'
        + (summary ? '<bdi class="task-plan-tool-summary" dir="' + sdir + '" translate="no">' + _esc(summary) + '</bdi>' : '')
        + '</li>';
    }
    return html + '</ul>';
  }

  /** The plan card. *words* supplies the catalog strings (title, count, status, waiting,
   *  toolName, tools). *tools*: the turn's tool parts; each that recorded its step
   *  (`step`) folds under that step -- the outline (option B, owner 10 Dec): the
   *  running step is open, a finished step folds to one line with its tool count. */
  function planCardHtml(part, words, blockDir, tools) {
    words = words || {};
    var steps = (part && part.steps) || [];
    var byStep = {};
    (tools || []).forEach(function (tp) {
      if (!tp || tp.type !== 'tool' || !tp.step || String(tp.name || '') === 'task_plan') return;
      var k = String(tp.step);
      (byStep[k] = byStep[k] || []).push(tp);
    });
    var heading = String(words.title || '');
    if (typeof words.count === 'function') {
      var counted = String(words.count(steps.length) || '');
      if (counted) heading = heading ? (heading + ' \u00B7 ' + counted) : counted;
    }
    var html = '<h3 class="task-plan-title" translate="yes">' + _esc(heading) + '</h3><ul class="task-plan-steps">';
    for (var i = 0; i < steps.length; i++) {
      var s = steps[i] || {};
      var title = String(s.title || '');
      var dir = 'auto';
      if (typeof blockDir === 'function') {
        var d = String(blockDir(title) || '');
        if (d === 'ltr' || d === 'rtl') dir = d;
      }
      var status = String(s.status || '');
      var word = typeof words.status === 'function' ? words.status(status) : '';
      var n = s.n;
      if (root.KazmaFormat && typeof root.KazmaFormat.number === 'function') {
        try { n = root.KazmaFormat.number(s.n); } catch (eN) { n = s.n; }
      }
      var line = _planMark(status)
        + '<span class="task-plan-line"><bdi dir="' + dir + '">' + _esc(n) + '. ' + _esc(title) + '</bdi></span>'
        + '<span class="task-plan-status ' + _planTone(status) + '" translate="yes">' + _esc(word) + '</span>';
      var stepTools = byStep[planStepKey(s)] || [];
      if (!stepTools.length) {
        html += '<li class="task-plan-step" data-status="' + _esc(status) + '">' + line + '</li>';
        continue;
      }
      var counted2 = typeof words.tools === 'function' ? String(words.tools(stepTools.length) || '') : '';
      var openIt = status === 'running' || status === 'pending';
      html += '<li class="task-plan-step has-tools" data-status="' + _esc(status) + '">'
        + '<details class="task-plan-fold" data-step="' + _esc(planStepKey(s)) + '"' + (openIt ? ' open' : '') + '>'
        + '<summary class="task-plan-fold-line">' + line
        + (counted2 ? '<span class="task-plan-tool-count" translate="yes">' + _esc(counted2) + '</span>' : '')
        + '</summary>' + _planToolsHtml(stepTools, words, blockDir) + '</details></li>';
    }
    html += '</ul>';
    if (part && part.waiting) {
      html += '<p class="task-plan-wait tone-warning" translate="yes">' + _esc(words.waiting || '') + '</p>';
    }
    return html;
  }

  root.KazmaTurnDocument = {
    textOf: textOf,
    activityOf: activityOf,
    memoryPartOf: memoryPartOf,
    activityForMessage: activityForMessage,
    mergeParts: mergeParts,
    mergeHitlPart: mergeHitlPart,
    mergeReasoningPart: mergeReasoningPart,
    mergeThinkingPart: mergeThinkingPart,
    thinkingOf: thinkingOf,
    mergeToolPart: mergeToolPart,
    activityToParts: activityToParts,
    toolCallIdOf: toolCallIdOf,
    toolRank: toolRank,
    legacyTurnId: legacyTurnId,
    fnv1a32: fnv1a32,
    hitlPartsOf: hitlPartsOf,
    hitlPartOf: hitlPartOf,
    hitlRank: hitlRank,
    // partKey / interruptIdOf are the document's identity functions. The
    // renderer keys its DOM slots off the SAME functions, so "which node is
    // this part" can never drift from "which part is this".
    partKey: partKey,
    interruptIdOf: interruptIdOf,
    partsFromStream: partsFromStream,
    splitStreamAndFinal: splitStreamAndFinal,
    empty: empty,
    nowMs: nowMs,
    applyEvent: applyEvent,
    fromMessage: fromMessage,
    hydrateMessage: hydrateMessage,
    replaceToolPart: replaceToolPart,
    planCardHtml: planCardHtml,
    planAtTurnEnd: planAtTurnEnd,
    runningPlanStep: runningPlanStep,
    planStepKey: planStepKey,
    planOf: planOf,
    toolShown: toolShown,
  };
})(typeof window !== 'undefined' ? window : (typeof globalThis !== 'undefined' ? globalThis : this));
