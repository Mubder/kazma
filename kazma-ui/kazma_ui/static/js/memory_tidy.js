/**
 * The memory tidy-up on the Memory page (components/memory_tidy.html).
 *
 * Kazma's model reviews the space's memory and proposes clean-ups; the
 * person accepts or rejects each one (or a whole group) and applies the
 * accepted ones. Nothing changes the memory before Apply, and Apply asks
 * first, naming the joins and forgets that cannot be undone.
 * Routes: /api/memory/v2/tidy (memory_tidy_api.py).
 */
function memoryTidy() {
  "use strict";
  const KINDS = ["type", "major", "link", "merge", "retire", "forget"];
  const NUMBERS = ["entities", "typed", "majors", "single_link", "hub_only", "text_facts"];
  const POLL_MS = 3000;

  function tx(key, fallback, vars) {
    if (window.kazmaT) return window.kazmaT(key, fallback, vars);
    let text = fallback;
    if (vars) for (const k in vars) text = text.split("{" + k + "}").join(String(vars[k]));
    return text;
  }
  function num(n) {
    return window.KazmaFormat ? window.KazmaFormat.number(n) : String(n);
  }
  function toast(msg, type) {
    if (window.showToast) window.showToast(msg, type || "info");
  }
  async function getJson(path) {
    if (typeof window.kazmaGetJson === "function") return window.kazmaGetJson(path);
    try {
      const r = await fetch(path, { credentials: "same-origin" });
      return r.ok ? await r.json() : null;
    } catch (_) {
      return null;
    }
  }
  async function post(path, body) {
    try {
      const r = await fetch(path, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-Requested-With": "XMLHttpRequest" },
        body: JSON.stringify(body || {}),
      });
      return await r.json().catch(() => ({ ok: false }));
    } catch (_) {
      return { ok: false };
    }
  }
  function errText(d) {
    const code = d && (d.code || d.error);
    const known = ["no_model", "run_already_running", "not_owner", "identity_unavailable", "nothing_accepted"];
    if (code && known.indexOf(code) >= 0) return tx("memory.tidy.err_" + code, "That did not work. Try again.");
    return tx("memory.tidy.err_generic", "That did not work. Try again.");
  }

  return {
    loaded: false,
    failed: false,
    busy: false,
    run: null,
    groups: [],
    counts: {},
    numbers: null,
    partial: false,
    maxCost: 1,
    cleared: 0,
    _timer: null,
    _seen: null,

    init() {
      const self = this;
      // Read the review only once the section is on screen: an ordinary
      // visit of the Memory page does not read the whole graph for it.
      if (typeof IntersectionObserver === "function" && this.$el) {
        const seen = new IntersectionObserver((entries) => {
          if (entries.some((e) => e.isIntersecting)) {
            seen.disconnect();
            void self.reload();
          }
        });
        seen.observe(this.$el);
        this._seen = seen;
      } else {
        void this.reload();
      }
      if (typeof window.kazmaAddLeaveHook === "function") {
        window.kazmaAddLeaveHook(() => {
          self.stopPolling();
          if (self._seen) self._seen.disconnect();
        });
      }
    },

    // Every read of the review goes through here: a read that throws (the
    // network, a page left mid-read) shows the failed state and stops the
    // polling, as a refused answer does, instead of rejecting unseen.
    reload() {
      return this.load().catch(() => {
        this.failed = true;
        this.loaded = false;
        this.stopPolling();
      });
    },

    async load() {
      const d = await getJson("/api/memory/v2/tidy");
      if (!d || d.ok === false) {
        this.failed = true;
        this.loaded = false;
        this.stopPolling();
        return;
      }
      this.failed = false;
      const first = !this.loaded;
      this.run = d.run || null;
      this.groups = Array.isArray(d.groups) ? d.groups : [];
      this.counts = d.counts || {};
      this.numbers = d.numbers || null;
      this.partial = d.partial === true;
      this.cleared = Number(d.cleared || 0);
      if (first && d.caps && d.caps.max_cost_usd) this.maxCost = d.caps.max_cost_usd;
      this.loaded = true;
      if (this.isRunning()) this.startPolling();
      else this.stopPolling();
    },

    startPolling() {
      if (this._timer) return;
      const self = this;
      this._timer = setInterval(() => { void self.reload(); }, POLL_MS);
    },
    stopPolling() {
      if (this._timer) clearInterval(this._timer);
      this._timer = null;
    },

    isRunning() {
      return !!(this.run && this.run.status === "running");
    },

    async start() {
      if (this.busy) return;
      this.busy = true;
      try {
        const d = await post("/api/memory/v2/tidy/runs", { max_cost_usd: Number(this.maxCost) || undefined });
        if (!d.ok) toast(errText(d), "error");
        await this.load();
      } finally {
        this.busy = false;
      }
    },

    async stop() {
      if (this.busy) return;
      // Pressed before the section has read its run (it reads once it is on
      // screen): read it now, so Stop never does nothing in silence.
      if (!this.run) await this.reload();
      if (!this.run) return;
      this.busy = true;
      try {
        const d = await post("/api/memory/v2/tidy/runs/" + encodeURIComponent(this.run.id) + "/cancel", {});
        if (!d.ok) toast(errText(d), "error");
        await this.load();
      } finally {
        this.busy = false;
      }
    },

    async decide(ids, accept) {
      if (!ids.length || this.busy) return;
      this.busy = true;
      try {
        const d = await post("/api/memory/v2/tidy/decide", { ids: ids, accept: accept === true });
        if (!d.ok) toast(errText(d), "error");
        await this.load();
      } finally {
        this.busy = false;
      }
    },

    decideGroup(group, accept) {
      const ids = (group.items || []).filter((i) => !i.gone && (accept ? i.state === "open" : true)).map((i) => i.id);
      return this.decide(ids, accept);
    },

    acceptedItems() {
      const out = [];
      this.groups.forEach((g) => (g.items || []).forEach((i) => { if (i.state === "accepted") out.push(i); }));
      return out;
    },

    acceptedCount() {
      return this.acceptedItems().length;
    },

    applyLabel() {
      return window.kazmaCount("memory.tidy.apply_n", this.acceptedCount());
    },

    async apply() {
      const items = this.acceptedItems();
      if (!items.length || this.busy) return;
      const merges = items.filter((i) => i.kind === "merge").length;
      const forgets = items.filter((i) => i.kind === "forget").length;
      const lines = [this.applyLabel()];
      if (merges || forgets) {
        const what = [];
        if (merges) what.push(window.kazmaCount("memory.tidy.joins_n", merges));
        if (forgets) what.push(window.kazmaCount("memory.tidy.forgets_n", forgets));
        lines.push(tx("memory.tidy.apply_irreversible",
          "These cannot be undone: {what}. Forgetting also clears the proposals you have not decided yet; review again for them.",
          { what: what.join(", ") }));
      }
      lines.push(tx("memory.tidy.apply_reversible", "Kinds, main things and links can be changed back on this page."));
      const ok = window.kazmaConfirm ? await window.kazmaConfirm({
        title: tx("memory.tidy.apply_title", "Apply the accepted changes?"),
        message: lines.join("\n\n"),
        confirmText: tx("memory.tidy.apply_go", "Apply"),
        danger: merges + forgets > 0,
      }) : false;
      if (!ok) return;
      this.busy = true;
      try {
        const d = await post("/api/memory/v2/tidy/apply", {
          ids: items.map((i) => i.id),
          irreversible_ok: merges + forgets > 0,
        });
        if (d.ok) {
          toast(tx("memory.tidy.applied", "Applied {applied}. Out of date and left alone: {stale}. Could not be done: {failed}.",
            { applied: num(d.applied || 0), stale: num((d.stale || 0) + (d.dropped || 0)), failed: num(d.failed || 0) }),
            d.failed ? "warning" : "success");
          try { window.dispatchEvent(new CustomEvent("kazma:memory-ops-done", { detail: { op: "tidy" } })); } catch (_) { /* */ }
          try {
            if (typeof window._v2gForceReload === "function") await window._v2gForceReload();
          } catch (_) { /* the map is optional */ }
        } else {
          toast(errText(d), "error");
        }
        await this.load();
      } finally {
        this.busy = false;
      }
    },

    // ── words ──
    kindTitle(kind) {
      return tx("memory.tidy.kind_" + kind, kind);
    },
    kindHint(kind) {
      return tx("memory.tidy.kind_" + kind + "_hint", "");
    },
    groupCount(group) {
      return window.kazmaCount("memory.tidy.proposals_n", (group.items || []).length);
    },
    connector(item) {
      if (item.kind === "type") return tx("memory.tidy.becomes", "becomes");
      if (item.kind === "merge") return tx("memory.tidy.into", "into");
      if (item.kind === "link") return tx("memory.tidy.pred_" + item.predicate, item.predicate || "");
      return "";
    },
    subject(item) {
      return item.name || item.entity_id || "";
    },
    targetText(item) {
      if (item.kind === "type") return tx("memory.console.etype_" + item.target, item.target || "");
      if (item.kind === "merge" || item.kind === "link") return item.target_name || item.target || "";
      return "";
    },
    targetIsData(item) {
      return item.kind === "merge" || item.kind === "link";
    },
    reasonText(item) {
      const r = item.reason || "";
      if (r.indexOf("rule:") === 0) return tx("memory.tidy.rule_" + r.slice(5), "");
      return r;
    },
    reasonIsData(item) {
      return (item.reason || "").indexOf("rule:") !== 0;
    },
    factText(f) {
      return [f.subject, (f.predicate || "").replace(/_/g, " "), f.object].join(" · ");
    },
    moreFacts(item) {
      const more = (item.facts_total || 0) - (item.facts || []).length;
      return more > 0 ? window.kazmaCount("memory.tidy.more_facts_n", more) : "";
    },
    acceptLabel(item) {
      return tx("memory.tidy.accept_label", "Accept: {what}", { what: this.subject(item) });
    },
    rejectLabel(item) {
      return tx("memory.tidy.reject_label", "Reject: {what}", { what: this.subject(item) });
    },

    statusText() {
      const r = this.run;
      if (!r) return "";
      if (r.status === "running") {
        if (!r.batches_total) return tx("memory.tidy.starting", "Starting the review…");
        return tx("memory.tidy.running", "Reviewing: part {done} of {total}…",
          { done: num(r.batches_done || 0), total: num(r.batches_total || 0) });
      }
      const said = tx("memory.tidy." + r.status, "");
      const why = r.stop_reason ? tx("memory.tidy.why_" + r.stop_reason, "") : "";
      return [said, why].filter(Boolean).join(" ");
    },
    spendText() {
      const r = this.run;
      if (!r || !r.calls) return "";
      const parts = [window.kazmaCount("memory.tidy.calls_n", r.calls || 0),
        window.kazmaCount("memory.tidy.tokens_n", r.tokens || 0)];
      parts.push(r.cost_known
        ? tx("memory.tidy.cost", "cost US$ {cost}", { cost: Number(r.cost_usd || 0).toFixed(4) })
        : tx("memory.tidy.price_unknown", "this model's price is not known"));
      return parts.join(", ");
    },
    modelName() {
      return (this.run && this.run.model) || "";
    },

    numberRows() {
      const n = this.numbers;
      if (!n) return [];
      return NUMBERS.map((k) => ({
        key: k,
        label: tx("memory.tidy.num_" + k, k),
        now: num((n.now || {})[k] || 0),
        accepted: num((n.accepted || {})[k] || 0),
        all: num((n.all || {})[k] || 0),
      }));
    },

    startLabel() {
      return this.run
        ? tx("memory.tidy.again", "Review again")
        : tx("memory.tidy.start", "Review my memory");
    },
    clearedText() {
      return this.cleared > 0 ? window.kazmaCount("memory.tidy.cleared_n", this.cleared) : "";
    },
    emptyText() {
      if (this.cleared > 0) return "";  // the notice above says why it emptied
      return this.run && this.run.status !== "running"
        ? tx("memory.tidy.none_found", "Nothing to tidy: the review proposed nothing.")
        : tx("memory.tidy.empty", "No proposals yet. Review your memory to get some.");
    },

    hasProposals() {
      return this.groups.some((g) => (g.items || []).length > 0);
    },
    orderedGroups() {
      return KINDS.map((k) => this.groups.find((g) => g.kind === k)).filter(Boolean);
    },
  };
}
window.memoryTidy = memoryTidy;
