/**
 * Memory admin page — beliefs, entities, merge/link, hygiene.
 * Bidirectional bridge with the V2 graph canvas (memory_console.js).
 * APIs under /api/memory/v2/* (see memory_api.py).
 */
function memoryPage() {
  const S = window.__MEM_STRINGS || {};

  // Text this page builds: the catalog's text in the page's language, else
  // the English fallback, {name} placeholders filled from vars.
  function tx(key, fallback, vars) {
    if (window.kazmaT) return window.kazmaT(key, fallback, vars);
    let text = fallback;
    if (vars) for (const k in vars) text = text.split("{" + k + "}").join(String(vars[k]));
    return text;
  }
  // Which read of each table was asked last, and which has answered.
  const tableReads = {};
  const num = (n) => (window.KazmaFormat ? window.KazmaFormat.number(n) : Number(n).toLocaleString());

  // A server error code, worded in the page's language (Memory audit M32:
  // "not_found" and "protected entity: x" reached the Arabic page in English);
  // any other text as the server sent it, else the fallback.
  const ERR = {
    not_found: ["memory.err.not_found", "Not found: it may have been changed or removed meanwhile"],
    protected: ["memory.err.protected", "This entity is protected"],
    hygiene_partial: ["memory.page.hygiene_partial", "Some hygiene actions failed"],
    // A shared space: whose fact it is, and who writes (2026-12).
    not_theirs: ["memory.err.not_theirs", "This is another member's fact; only they or the space's owner decides on it"],
    identity_unavailable: ["memory.err.identity_unavailable", "Who may decide this could not be read right now. Nothing changed; try again"],
    no_member: ["memory.err.no_member", "Sign in as a member of this space to write to its memory. Nothing was saved"],
    member_entry: ["memory.err.member_entry", "A member's entry holds only what they say; no other entity is merged into it"],
  };
  function errText(key, fallback, d) {
    const code = d && (d.code || d.error);
    const known = code && ERR[code];
    if (!known && d && d.error) return d.error;
    const [k, english] = known ? ERR[code] : [key, fallback];
    return window.kazmaT ? window.kazmaT(k, english) : english;
  }

  function toast(msg, type) {
    if (window.showToast) window.showToast(msg, type || "info");
    else console.warn(`[memory ${type || "info"}] ${msg}`);  // fallback only (toast system not loaded)
  }

  /** Show a toast with an inline [Undo] button that POSTs /undo/{token}.
   *  Falls back to a plain toast if no container is present. Single-use:
   *  the button disables itself after the first click. */
  function undoToast(message, undoToken, { kind, duration } = {}) {
    const container = document.querySelector('.toast-container');
    if (!container || !undoToken) {
      toast(message + (undoToken ? tx('memory.page.undo_available', ' (undo available)') : ''), 'success');
      return;
    }
    const el = document.createElement('div');
    el.className = 'toast toast-success';
    el.style.cssText = 'display:flex;align-items:center;gap:10px;max-width:440px;';
    const text = document.createElement('span');
    text.textContent = message;
    text.style.cssText = 'flex:1;min-width:0;';
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.textContent = tx('memory.page.undo', 'Undo');
    btn.className = 'btn btn-sm btn-secondary';
    btn.style.cssText = 'flex:0 0 auto;font-size:0.74rem;padding:2px 10px;';
    let done = false;
    btn.addEventListener('click', async () => {
      if (done) return;
      done = true;
      btn.disabled = true;
      btn.textContent = '…';
      try {
        const r = await api('/api/memory/v2/undo/' + encodeURIComponent(undoToken), {
          method: 'POST',
        });
        if (r && r.ok) {
          toast(tx('memory.page.undone', 'Undone: {what}', { what: r.label || kind || tx('memory.page.action', 'action') }), 'success');
          // Trigger the standard post-ops refresh so lists/graph update.
          try { window.dispatchEvent(new CustomEvent('kazma:memory-ops-done', { detail: { op: 'undo', kind } })); } catch (_) { /* */ }
        } else {
          toast((r && r.error) || tx('memory.page.undo_failed', 'Undo failed'), 'error');
        }
      } catch (e) {
        toast(tx('memory.page.undo_failed_error', 'Undo failed: {error}', { error: e }), 'error');
      } finally {
        el.remove();
      }
    });
    el.appendChild(text);
    el.appendChild(btn);
    container.appendChild(el);
    // Auto-dismiss the (still-clickable) toast after the window.
    const ms = duration || 9000;
    setTimeout(() => { if (el.parentNode) el.remove(); }, ms);
  }

  async function confirm(opts) {
    if (window.kazmaConfirm) return window.kazmaConfirm(opts);
    return window.confirm(opts.message || opts.title || tx("memory.console.confirm_q", "Confirm?"));
  }

  async function api(path, opts) {
    const r = await fetch(path, {
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-Requested-With": "XMLHttpRequest" },
      ...(opts || {}),
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok && !data.error) data.error = "HTTP " + r.status;
    return data;
  }

  async function refreshGraph() {
    try {
      if (typeof window._v2gForceReload === "function") {
        await window._v2gForceReload();
      } else if (typeof window._v2gLoad === "function") {
        await window._v2gLoad();
      }
    } catch (_) {
      /* graph optional */
    }
  }

  function scrollToConsole() {
    const el = document.getElementById("console") || document.getElementById("v2g-canvas-wrap");
    if (el) {
      try {
        el.scrollIntoView({ behavior: "smooth", block: "nearest" });
      } catch (_) {
        /* ignore */
      }
    }
  }

  function scrollRowIntoView(selector) {
    const row = document.querySelector(selector);
    if (row) {
      try {
        row.scrollIntoView({ behavior: "smooth", block: "nearest" });
      } catch (_) {
        /* ignore */
      }
    }
  }

  return {
    S,
    loading: false,
    error: "",
    tab: "entities",
    summary: {},
    beliefs: [],
    beliefQ: "",
    selectedBeliefs: [],
    selectedEntityId: null,
    selectedBeliefId: null,
    entities: [],
    entityQ: "",
    emptyOnly: false,
    isolatedOnly: false,
    mergeSource: "",
    mergeTarget: "",
    linkPredicate: "related_to",
    merges: [],
    // Each table says "no rows" only after the server answered with none,
    // and says "load failed" when the read failed: never an empty table with
    // no word (tests/test_empty_states_after_load.py,
    // tests/js/test_memory_tables_failed_read.js).
    beliefsLoaded: false,
    entitiesLoaded: false,
    mergesLoaded: false,
    beliefsFailed: false,
    entitiesFailed: false,
    mergesFailed: false,
    // Pagination state per collection. pageSize is the per-fetch window;
    // offset/total are (re)set by each load. loadMore appends the next window.
    entitiesPage: { offset: 0, total: 0, pageSize: 150 },
    beliefsPage: { offset: 0, total: 0, pageSize: 100 },
    mergesPage: { offset: 0, total: 0, pageSize: 50 },
    hygienePreview: {},
    hygieneFailed: false,
    hygiene: {
      purge_empty_entities: true,
      invalidate_near_dup_noted: false,
      archive_invalidated: false,
    },
    hygieneRunning: false,
    _graphListener: null,
    _opsListener: null,
    _opsDoneListener: null,
    _syncingSlots: false,

    get tabs() {
      // Graph & health is pinned at the top of the page (not a tab).
      return [
        { id: "entities", label: S.tab_entities || "Entities" },
        { id: "beliefs", label: S.tab_beliefs || "Beliefs" },
        { id: "merges", label: S.tab_merges || "Pending merges" },
        { id: "hygiene", label: S.tab_hygiene || "Hygiene" },
      ];
    },

    get canLinkOrMerge() {
      return !!(this.mergeSource || "").trim() && !!(this.mergeTarget || "").trim();
    },

    get summaryChips() {
      const s = this.summary || {};
      return [
        { k: tx("memory.page.chip_beliefs", "Beliefs"), v: s.beliefs_live ?? "—" },
        { k: tx("memory.page.chip_invalidated", "Invalidated"), v: s.beliefs_invalidated ?? "—" },
        { k: tx("memory.page.chip_entities", "Entities"), v: s.entities ?? "—" },
        { k: tx("memory.page.chip_empty", "Empty"), v: s.entities_empty ?? "—" },
        { k: tx("memory.page.chip_isolated", "Isolated"), v: s.entities_isolated ?? "—" },
        { k: tx("memory.page.chip_episodes", "Episodes"), v: s.episodes ?? "—" },
      ];
    },

    /** "Showing 1–150 of 3,412" for a collection's pager. */
    rangeText(page, len) {
      const total = (page && page.total) || 0;
      if (!total) return "";
      const start = ((page && page.offset) || 0) + 1;
      const end = Math.min(start + len - 1, total);
      return tx("memory.page.showing", "Showing {start}–{end} of {total}", { start: num(start), end: num(end), total: num(total) });
    },

    /** Can we load another window? (offset + fetched < total) */
    hasMore(page, len) {
      if (!page) return false;
      const fetched = (page.offset || 0) + len;
      return fetched < (page.total || 0);
    },

    /** Push list source/target/predicate into the graph ops bar. */
    pushSlotsToGraph() {
      if (this._syncingSlots) return;
      const src = (this.mergeSource || "").trim() || null;
      const tgt = (this.mergeTarget || "").trim() || null;
      const pred = (this.linkPredicate || "related_to").trim() || "related_to";
      if (typeof window._v2gSetOpsSlots === "function") {
        window._v2gSetOpsSlots(src, tgt, pred);
      }
      try {
        window.dispatchEvent(
          new CustomEvent("kazma:memory-ops-slots", {
            detail: { sourceId: src, targetId: tgt, predicate: pred, fromList: true },
          })
        );
      } catch (_) {
        /* ignore */
      }
    },

    swapSlots() {
      const s = this.mergeSource;
      this.mergeSource = this.mergeTarget;
      this.mergeTarget = s;
      this.pushSlotsToGraph();
    },

    clearSlots() {
      this.mergeSource = "";
      this.mergeTarget = "";
      this.pushSlotsToGraph();
    },

    async init() {
      await this.loadAll();
      // Graph → list: highlight matching entity / belief.
      // Canvas double-click sends this event (single click stays on the graph).
      this._graphListener = (ev) => {
        const d = (ev && ev.detail) || {};
        // A double-click on the map asks for the row: the clean-up section
        // is folded away by default, so it is opened first.
        if (d.scrollOps) {
          const cleanup = document.getElementById("memory-cleanup");
          if (cleanup && !cleanup.open) cleanup.open = true;
        }
        if (d.type === "entity" && d.id) {
          this.selectedEntityId = d.id;
          this.selectedBeliefId = null;
          if (d.scrollOps && this.tab !== "entities") {
            this.tab = "entities";
            void this.onTab(); // onTab reports its own load failures
          }
          const eid = String(d.id).replace(/\\/g, "\\\\").replace(/"/g, '\\"');
          this.$nextTick(() => {
            scrollRowIntoView('[data-entity-id="' + eid + '"]');
          });
        } else if (d.type === "belief") {
          if (d.id) this.selectedBeliefId = d.id;
          if (d.subject) this.selectedEntityId = d.subject;
          if (d.scrollOps && this.tab !== "beliefs") {
            this.tab = "beliefs";
            void this.onTab(); // onTab reports its own load failures
          }
          this.$nextTick(() => {
            if (d.id) {
              const bid = String(d.id).replace(/\\/g, "\\\\").replace(/"/g, '\\"');
              scrollRowIntoView('[data-belief-id="' + bid + '"]');
            }
          });
        }
      };
      window.addEventListener("kazma:memory-graph-select", this._graphListener);

      // Graph ops bar → list slots (skip events we emitted ourselves)
      this._opsListener = (ev) => {
        const d = (ev && ev.detail) || {};
        if (d.fromList) return;
        this._syncingSlots = true;
        try {
          if (d.sourceId !== undefined) this.mergeSource = d.sourceId || "";
          if (d.targetId !== undefined) this.mergeTarget = d.targetId || "";
          if (d.predicate) this.linkPredicate = d.predicate;
        } finally {
          this._syncingSlots = false;
        }
      };
      window.addEventListener("kazma:memory-ops-slots", this._opsListener);

      // After graph link/merge/unlink/edit — refresh list tables
      this._opsDoneListener = async (ev) => {
        const d = (ev && ev.detail) || {};
        try {
          await this.loadEntities();
          await this.loadBeliefs();
          await this.loadSummary();
          if (d.op === "merge" || d.op === "delete") await this.loadHygiene();
        } catch (_) {
          /* ignore */
        }
      };
      window.addEventListener("kazma:memory-ops-done", this._opsDoneListener);
    },

    destroy() {
      if (this._graphListener) {
        window.removeEventListener("kazma:memory-graph-select", this._graphListener);
        this._graphListener = null;
      }
      if (this._opsListener) {
        window.removeEventListener("kazma:memory-ops-slots", this._opsListener);
        this._opsListener = null;
      }
      if (this._opsDoneListener) {
        window.removeEventListener("kazma:memory-ops-done", this._opsDoneListener);
        this._opsDoneListener = null;
      }
    },

    async loadAll() {
      this.loading = true;
      this.error = "";
      try {
        await Promise.all([
          this.loadSummary(),
          this.loadEntities(),
          this.loadBeliefs(),
          this.loadMerges(),
          this.loadHygiene(),
        ]);
      } catch (e) {
        this.error = String(e.message || e);
      } finally {
        this.loading = false;
      }
    },

    async onTab() {
      if (this.tab === "hygiene") this.loadHygiene();
      const tab = this.tab;
      try {
        if (tab === "beliefs" && !this.beliefs.length) await this.loadBeliefs();
        if (tab === "entities") await this.loadEntities();
        if (tab === "merges") await this.loadMerges();
      } catch {
        const key = tab === "merges" ? "memory.console.merges_load_failed" : "memory.console.load_failed";
        toast(tx(key, "Load failed"), "error");
      }
    },

    async loadSummary() {
      const d = await api("/api/memory/v2/admin/summary");
      if (d.ok) this.summary = d;
    },

    // One read of a table. A network failure marks the table failed as an
    // error answer does, and still reaches the caller (loadAll's banner).
    // null: the table was asked for anew meanwhile, and that answer is the one
    // to show (a search of a large memory answers after the next one's). More
    // rows are not added to a table that is being read anew.
    async _readTable(name, append, url) {
      const read = tableReads[name] || (tableReads[name] = { asked: 0, answered: 0 });
      if (append && read.answered !== read.asked) return null;
      if (!append) read.asked += 1;
      const asked = read.asked;
      const stale = () => asked !== read.asked;
      const done = () => { if (!append && !stale()) read.answered = asked; };
      try {
        const answer = await api(url);
        done();
        return stale() ? null : answer;
      } catch (e) {
        done();
        if (stale()) return null;
        if (!append) {
          this[name + "Loaded"] = false;
          this[name + "Failed"] = true;
        }
        throw e;
      }
    },

    async loadBeliefs(append) {
      const q = encodeURIComponent(this.beliefQ || "");
      const off = append ? this.beliefsPage.offset + this.beliefsPage.pageSize : 0;
      const d = await this._readTable("beliefs", append,
        "/api/memory/v2/beliefs?q=" + q + "&limit=" + this.beliefsPage.pageSize + "&offset=" + off
      );
      if (!d) return;
      const rows = d.beliefs || [];
      this.beliefsPage = {
        offset: Number(d.offset || off),
        total: Number(d.total || rows.length),
        pageSize: Number(d.limit || this.beliefsPage.pageSize),
      };
      this.beliefs = append ? this.beliefs.concat(rows) : rows;
      if (!append) this.beliefsLoaded = !d.error;
      if (!append) this.beliefsFailed = !!d.error;
      if (!append) this.selectedBeliefs = [];
    },

    async loadEntities(append) {
      const off = append ? this.entitiesPage.offset + this.entitiesPage.pageSize : 0;
      const params = new URLSearchParams({
        q: this.entityQ || "",
        limit: String(this.entitiesPage.pageSize),
        offset: String(off),
        empty_only: this.emptyOnly ? "true" : "false",
        isolated_only: this.isolatedOnly ? "true" : "false",
      });
      const d = await this._readTable("entities", append, "/api/memory/v2/entities?" + params.toString());
      if (!d) return;
      const rows = d.entities || [];
      this.entitiesPage = {
        offset: Number(d.offset || off),
        total: Number(d.total || rows.length),
        pageSize: Number(d.limit || this.entitiesPage.pageSize),
      };
      this.entities = append ? this.entities.concat(rows) : rows;
      if (!append) this.entitiesLoaded = !d.error;
      if (!append) this.entitiesFailed = !!d.error;
    },

    async loadMerges(append) {
      const off = append ? this.mergesPage.offset + this.mergesPage.pageSize : 0;
      const d = await this._readTable("merges", append,
        "/api/memory/v2/entity-merges?limit=" + this.mergesPage.pageSize + "&offset=" + off
      );
      if (!d) return;
      const rows = d.merges || [];
      this.mergesPage = {
        offset: Number(d.offset || off),
        total: Number(d.total || rows.length),
        pageSize: Number(d.limit || this.mergesPage.pageSize),
      };
      this.merges = append ? this.merges.concat(rows) : rows;
      if (!append) this.mergesLoaded = !d.error;
      if (!append) this.mergesFailed = !!d.error;
    },

    // One-line load-more wrappers for the pager buttons.
    loadMoreEntities() { return this.loadEntities(true); },
    loadMoreBeliefs() { return this.loadBeliefs(true); },
    loadMoreMerges() { return this.loadMerges(true); },

    // A preview that could not be read is said (memory.html), never shown as
    // "(0)" beside every action: a network failure rejected here and left the
    // last counts, an error answer set them to zero (Sonar S9383, 2026-11-16).
    async loadHygiene() {
      let d;
      try {
        d = await api("/api/memory/v2/hygiene/preview");
      } catch (_) {
        d = {};
      }
      this.hygieneFailed = !(d && d.ok);
      this.hygienePreview = this.hygieneFailed ? {} : d;
    },

    toggleAllBeliefs(on) {
      this.selectedBeliefs = on ? this.beliefs.map((b) => b.id) : [];
    },

    /** List → graph: focus entity node on canvas. */
    focusEntity(id, opts) {
      opts = opts || {};
      if (!id) return;
      this.selectedEntityId = id;
      this.selectedBeliefId = null;
      if (opts.asSource) {
        this.mergeSource = id;
        this.pushSlotsToGraph();
      }
      if (opts.asTarget) {
        this.mergeTarget = id;
        this.pushSlotsToGraph();
      }
      if (!opts.asSource && !opts.asTarget && !opts.skipPick) {
        // Soft-pick into merge slots without overwriting both
        this.pickEntity(id);
      }
      // Prefer full entity row (graph_id maps self shells → user hub)
      const ent =
        (this.entities || []).find((e) => e && e.id === id) ||
        opts.entity ||
        null;
      const graphId = (ent && (ent.graph_id || ent.graphId)) || id;
      const isSelf = !!(ent && (ent.is_self || ent.isSelf || graphId === "user"));
      const name = (ent && ent.name) || opts.name || "";
      const ok =
        typeof window._v2gSelectEntity === "function"
          ? window._v2gSelectEntity(id, {
              notify: false,
              graphId: graphId,
              isSelf: isSelf,
              name: name,
            })
          : false;
      if (!ok && !opts.quiet) {
        toast(tx("memory.page.node_not_on_graph", "Node not on graph (filtered out or no beliefs)"), "info");
      }
      if (opts.scrollGraph !== false) scrollToConsole();
    },

    /** List → graph: highlight belief edge endpoints. */
    focusBelief(b, opts) {
      opts = opts || {};
      if (!b) return;
      this.selectedBeliefId = b.id || null;
      if (b.subject) this.selectedEntityId = b.subject;
      const ok =
        typeof window._v2gSelectBelief === "function"
          ? window._v2gSelectBelief(b.subject, b.object, b.id, {
              notify: false,
            })
          : false;
      // _v2gSelectBelief notifies list — suppress double-switch by notify path already ok
      if (!ok && !opts.quiet) {
        toast(tx("memory.page.belief_not_on_graph", "Belief endpoints not on graph (try refresh)"), "info");
      }
      if (opts.scrollGraph !== false) scrollToConsole();
    },

    async invalidateOne(id) {
      const ok = await confirm({
        title: S.invalidate || "Invalidate",
        message: S.confirm_invalidate || "Soft-invalidate this belief?",
      });
      if (!ok) return;
      const d = await api("/api/memory/v2/beliefs/" + encodeURIComponent(id) + "/invalidate", {
        method: "POST",
        body: "{}",
      });
      if (d.ok) {
        toast(tx("memory.page.invalidated_one", "Invalidated {id}", { id: String(id).slice(0, 16) }), "success");
        await this.loadBeliefs();
        await this.loadSummary();
        await refreshGraph();
      } else toast(errText("memory.console.failed", "Failed", d), "error");
    },

    async invalidateSelected() {
      if (!this.selectedBeliefs.length) return;
      const ok = await confirm({
        title: S.invalidate || "Invalidate",
        message:
          (S.confirm_invalidate || "Invalidate selected?") +
          " (" +
          this.selectedBeliefs.length +
          ")",
      });
      if (!ok) return;
      const d = await api("/api/memory/v2/beliefs/invalidate-batch", {
        method: "POST",
        body: JSON.stringify({ ids: this.selectedBeliefs }),
      });
      if (d.ok) {
        undoToast(
          window.kazmaCount("memory.page.invalidated_n", d.invalidated),
          d.undo_token,
          { kind: "invalidate" }
        );
        // A fact about you that another member stated (Spaces S1-11, N33):
        // their message stays and still holds the words.
        (d.notes || []).forEach(function (note) {
          if (note && note.code === "others_message_stays") {
            toast(tx("memory.page.others_message_stays",
              "Forgotten. {author}'s message still holds these words and can still be recalled; {author} or the space's owner can forget it.",
              { author: note.author || "" }), "info");
          }
        });
        // Another member's own facts were left as they are (2026-12): said.
        if (d.refused) {
          toast(tx("memory.page.some_refused",
            "Some were kept: another member's facts, which only they or the space's owner can forget"), "warning");
        }
        await this.loadBeliefs();
        await this.loadSummary();
        await refreshGraph();
      } else toast(errText("memory.console.failed", "Failed", d), "error");
    },

    async editBelief(b) {
      if (!b || !b.id) return;
      // Single modal form (replaces the old 3-prompt wizard). One overlay,
      // three fields, one Save — the universal edit pattern. Uses the shared
      // modal store directly so the body can carry a form (kazmaPrompt only
      // does one input). Falls back to native prompts if Alpine isn't up.
      const store = window.Alpine && Alpine.store('modal');
      if (!store) {
        // Legacy fallback (pre-Alpine) — keep the 3-step native prompt.
        let object = window.prompt(tx("memory.page.prompt_object", "Object (fact text)"), b.object || "");
        if (object == null) return;
        let predicate = window.prompt(tx("memory.page.prompt_predicate", "Predicate"), b.predicate || "");
        if (predicate == null) return;
        let subject = window.prompt(tx("memory.page.prompt_subject", "Subject"), b.subject || "");
        if (subject == null) return;
        return this._submitBeliefEdit(b, subject, predicate, object);
      }
      const fid = "mem-edit-" + b.id;
      // The shared field (.form-input: transparent, hairline, both themes);
      // only its width and spacing are this dialog's.
      const fieldStyle = "width:100%;box-sizing:border-box;margin-top:3px;font-size:0.85rem;";
      const labelStyle = "font-size:0.72rem;color:var(--text-secondary);";
      const escHtml = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
      store.show({
        title: S.edit || tx("memory.page.edit_title", "Edit belief"),
        size: 'sm',
        body:
          '<div style="display:flex;flex-direction:column;gap:10px;">' +
          '<div><label style="' + labelStyle + '">' + escHtml(tx("memory.page.label_subject", "Subject (entity id)")) + '</label>' +
          '<input id="' + fid + '-subject" type="text" class="form-input" value="' + escHtml(b.subject) + '" style="' + fieldStyle + '" placeholder="user"></div>' +
          '<div><label style="' + labelStyle + '">' + escHtml(tx("memory.page.prompt_predicate", "Predicate")) + '</label>' +
          '<input id="' + fid + '-predicate" type="text" class="form-input" value="' + escHtml(b.predicate) + '" style="' + fieldStyle + '" placeholder="has_project"></div>' +
          '<div><label style="' + labelStyle + '">' + escHtml(tx("memory.page.prompt_object", "Object (fact text)")) + '</label>' +
          '<input id="' + fid + '-object" type="text" class="form-input" value="' + escHtml(b.object) + '" style="' + fieldStyle + '" placeholder="' + escHtml(tx("memory.page.label_object_ph", "e.g. what the fact says…")) + '"></div>' +
          '</div>',
        actions: [
          { label: tx('memory.page.cancel', 'Cancel'), variant: 'btn-secondary', close: true },
          {
            label: tx('memory.console.save', 'Save'), variant: 'btn-primary', close: true,
            handler: () => {
              const subject = (document.getElementById(fid + '-subject') || {}).value;
              const predicate = (document.getElementById(fid + '-predicate') || {}).value;
              const object = (document.getElementById(fid + '-object') || {}).value;
              return this._submitBeliefEdit(b, subject, predicate, object);
            },
          },
        ],
      });
    },

    async _submitBeliefEdit(b, subject, predicate, object) {
      subject = String(subject || "").trim();
      predicate = String(predicate || "").trim();
      object = String(object || "").trim();
      if (!subject || !predicate || !object) {
        toast(tx("memory.console.spo_required", "Subject, predicate, and object are required"), "error");
        return;
      }
      if (
        subject === b.subject &&
        predicate === b.predicate &&
        object === b.object
      ) {
        return;
      }
      let saved = false;
      try {
        const d = await api(
          "/api/memory/v2/beliefs/" + encodeURIComponent(b.id),
          {
            method: "PATCH",
            body: JSON.stringify({ subject, predicate, object }),
          }
        );
        if (d.ok) {
          saved = true;
          undoToast(tx("memory.page.belief_updated", "Belief updated."), d.undo_token, { kind: "edit" });
          await this.loadBeliefs();
          await this.loadEntities();
          await this.loadSummary();
          await refreshGraph();
          this.selectedBeliefId = b.id;
          this.focusBelief(
            { id: b.id, subject, predicate, object },
            { quiet: true }
          );
        } else toast(errText("memory.console.edit_failed", "Edit failed", d), "error");
      } catch {
        toast(saved ? tx("memory.console.load_failed", "Load failed")
                    : tx("memory.console.edit_failed", "Edit failed"), "error");
      }
    },

    pickEntity(id) {
      if (!this.mergeSource) this.mergeSource = id;
      else if (!this.mergeTarget) this.mergeTarget = id;
      else this.mergeSource = id;
      this.pushSlotsToGraph();
    },

    async deleteEntity(e) {
      if (e.protected) return;
      const ok = await confirm({
        title: S.delete || "Delete",
        message: tx("memory.page.delete_thing_confirm",
          "Delete {name}? The facts that mention it stay. An Undo button shows for a few seconds after.",
          { name: e.name || e.id }),
        confirmText: S.delete || "Delete",
      });
      if (!ok) return;
      const d = await api("/api/memory/v2/entities/" + encodeURIComponent(e.id), {
        method: "DELETE",
      });
      if (d.ok) {
        undoToast(tx("memory.page.deleted_entity", "Deleted entity {id}.", { id: e.id }), d.undo_token, { kind: "delete-entity" });
        if (this.selectedEntityId === e.id) this.selectedEntityId = null;
        await this.loadEntities();
        await this.loadSummary();
        await this.loadHygiene();
        await refreshGraph();
      } else toast(errText("memory.console.failed", "Failed", d), "error");
    },

    /* Protect an entity from delete and merge, or lift that. The page
       showed the flag and disabled Delete on it, and nothing could set or
       clear it (2026-09-28). Core entities are always protected. */
    async toggleProtect(e) {
      if (!e || !e.id || e.core) return;
      const want = !e.protected;
      const d = await api("/api/memory/v2/entities/" + encodeURIComponent(e.id) + "/protect", {
        method: "POST",
        body: JSON.stringify({ protected: want }),
      });
      if (d.ok) {
        toast(
          want
            ? tx("memory.page.protected_entity", "Protected {id}: it cannot be deleted or merged away.", { id: e.id })
            : tx("memory.page.unprotected_entity", "{id} is no longer protected.", { id: e.id }),
          "success",
        );
        await this.loadEntities();
      } else toast(errText("memory.console.failed", "Failed", d), "error");
    },

    async renameEntity(e) {
      if (!e || !e.id) return;
      const current = e.name || e.id;
      let name;
      if (window.kazmaPrompt) {
        name = await window.kazmaPrompt({
          title: S.rename || tx("memory.page.rename_title", "Rename entity"),
          message:
            tx("memory.page.rename_hint", "Display name only — id stays the same so beliefs keep linking.") +
            "\n" + tx("memory.page.id_line", "id: {id}", { id: e.id }),
          defaultValue: current,
          confirmText: S.rename || tx("memory.console.rename", "Rename"),
          placeholder: tx("memory.console.rename_ph", "e.g. a project name"),
        });
      } else {
        name = window.prompt(tx("memory.page.rename_native", "New display name for {id}", { id: e.id }), current);
      }
      if (name == null) return;
      name = String(name).trim();
      if (!name) {
        toast(tx("memory.console.name_empty", "Name cannot be empty"), "error");
        return;
      }
      if (name === current) return;
      const d = await api(
        "/api/memory/v2/entities/" + encodeURIComponent(e.id) + "/rename",
        {
          method: "POST",
          body: JSON.stringify({ name: name }),
        }
      );
      if (d.ok) {
        toast(tx("memory.console.renamed_to", "Renamed to “{name}”", { name: name }), "success");
        this.selectedEntityId = e.id;
        await this.loadEntities();
        // Force graph reload so hub label (You→Mubder) re-fetches from server
        await refreshGraph();
        const graphId = d.graph_id || e.graph_id || e.id;
        if (typeof window._v2gSelectEntity === "function") {
          window._v2gSelectEntity(e.id, {
            notify: false,
            graphId: graphId,
            isSelf: !!d.hub_synced || graphId === "user" || !!e.is_self,
            name: name,
          });
        }
      } else toast(errText("memory.console.rename_failed", "Rename failed", d), "error");
    },

    async doMerge() {
      const src = (this.mergeSource || "").trim();
      const tgt = (this.mergeTarget || "").trim();
      if (!src || !tgt) {
        toast(tx("memory.page.merge_need_slots", "Set source and target entity ids (or pick on the graph)"), "error");
        scrollToConsole();
        return;
      }
      // Prefer graph helper when available so canvas + list stay in sync
      if (typeof window._v2gDoMerge === "function") {
        const ok = await window._v2gDoMerge(src, tgt);
        if (ok) {
          this.mergeSource = "";
          this.mergeTarget = tgt;
          this.selectedEntityId = tgt;
          this.pushSlotsToGraph();
          await this.loadEntities();
          await this.loadBeliefs();
          await this.loadSummary();
        }
        return;
      }
      const ok = await confirm({
        title: S.merge || "Merge",
        message:
          (S.confirm_merge || "Merge source into target? Beliefs rewired.") +
          "\n" +
          src +
          " → " +
          tgt,
      });
      if (!ok) return;
      const d = await api("/api/memory/v2/entities/merge", {
        method: "POST",
        body: JSON.stringify({ source_id: src, target_id: tgt }),
      });
      if (d.ok) {
        // Merge is not undoable (identity rewrite) — show a detailed receipt
        // instead so the operator sees exactly what moved.
        const rewired = (d.receipt && d.receipt.beliefs_rewired) || 0;
        toast(
          window.kazmaCount("memory.page.merged_n", rewired, { source: src, target: tgt }),
          "success"
        );
        this.mergeSource = "";
        this.mergeTarget = tgt;
        this.selectedEntityId = tgt;
        this.pushSlotsToGraph();
        await this.loadEntities();
        await this.loadBeliefs();
        await this.loadSummary();
        await refreshGraph();
        if (typeof window._v2gSelectEntity === "function") {
          window._v2gSelectEntity(tgt, { notify: false });
        }
      } else toast(errText("memory.console.merge_failed", "Merge failed", d), "error");
    },

    async doLink() {
      const src = (this.mergeSource || "").trim();
      const tgt = (this.mergeTarget || "").trim();
      const pred = (this.linkPredicate || "related_to").trim() || "related_to";
      if (!src || !tgt) {
        toast(tx("memory.page.link_need_slots", "Set source and target for link (or pick on the graph)"), "error");
        scrollToConsole();
        return;
      }
      if (typeof window._v2gDoLink === "function") {
        const ok = await window._v2gDoLink(src, tgt, pred);
        if (ok) {
          await this.loadEntities();
          await this.loadBeliefs();
          await this.loadSummary();
        }
        return;
      }
      const d = await api("/api/memory/v2/entities/link", {
        method: "POST",
        body: JSON.stringify({ subject: src, predicate: pred, object: tgt }),
      });
      if (d.ok) {
        undoToast(
          tx(d.already ? "memory.page.linked_already" : "memory.page.linked",
            d.already ? "Linked {source} —{predicate}→ {target} (already linked)." : "Linked {source} —{predicate}→ {target}.",
            { source: src, predicate: pred, target: tgt }),
          d.undo_token,
          { kind: "link" }
        );
        await this.loadEntities();
        await this.loadBeliefs();
        await this.loadSummary();
        await refreshGraph();
        if (typeof window._v2gSelectEntity === "function") {
          window._v2gSelectEntity(tgt, { notify: false });
        }
      } else toast(errText("memory.console.link_failed", "Link failed", d), "error");
    },

    async decideMerge(id, approve, m) {
      // A join moves every fact and cannot be undone: asked first. Keeping
      // them apart only records the answer, so it is not.
      if (approve) {
        const from = (m && (m.source_entity_id || m.source_id)) || "";
        const to = (m && (m.target_entity_id || m.target_id)) || "";
        const ok = await confirm({
          title: tx("memory.page.join_confirm_title", "Join them? This cannot be undone"),
          message: tx("memory.page.join_confirm", "Every fact about {from} moves to {to}, and {from} goes.", { from: from, to: to }),
          confirmText: tx("memory.page.join_yes", "Join them"),
        });
        if (!ok) return;
      }
      const d = await api("/api/memory/v2/entity-merges/" + encodeURIComponent(id), {
        method: "POST",
        body: JSON.stringify({ action: approve ? "approve" : "reject" }),
      });
      if (d.ok) {
        toast(approve ? tx("memory.page.merge_approved", "Merge approved") : tx("memory.page.merge_rejected", "Merge rejected"), "success");
        await this.loadMerges();
        await this.loadEntities();
        await refreshGraph();
      } else toast(errText("memory.console.failed", "Failed", d), "error");
    },

    async runHygiene() {
      // The question lists the clean-ups that will run, one a line.
      const chosen = [];
      if (this.hygiene.purge_empty_entities) chosen.push(tx("memory.page.tidy_empty", "Delete names that hold no facts"));
      if (this.hygiene.invalidate_near_dup_noted) chosen.push(tx("memory.page.tidy_dupes", "Remove notes that repeat another"));
      if (this.hygiene.archive_invalidated) chosen.push(tx("memory.page.tidy_archive", "Move ended facts to the archive"));
      if (!chosen.length) return;
      const ok = await confirm({
        title: S.confirm_hygiene || "Run these clean-ups?",
        message: chosen.map((c) => "• " + c).join("\n"),
        confirmText: S.run_hygiene || "Run the selected clean-ups",
      });
      if (!ok) return;
      this.hygieneRunning = true;
      try {
        const d = await api("/api/memory/v2/hygiene/run", {
          method: "POST",
          body: JSON.stringify(this.hygiene),
        });
        if (d.ok) {
          const archived = (d.actions || {}).archive_invalidated || {};
          // The archive takes at most its cap a run: said, never silent.
          toast(archived.remaining
            ? tx("memory.page.hygiene_more_left", "Hygiene complete; more ended facts are left for the next run")
            : tx("memory.page.hygiene_complete", "Hygiene complete"), "success");
          await this.loadAll();
          await refreshGraph();
        } else toast(errText("memory.page.hygiene_failed", "Hygiene failed", d), "error");
      } finally {
        this.hygieneRunning = false;
      }
    },
  };
}
if (typeof window !== "undefined") window.memoryPage = memoryPage;
