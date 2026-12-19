/**
 * Knowledge Library page logic.
 *
 * Backed by /api/kb/* (see kazma_ui/kb_api.py). Uses the unified toast +
 * modal helpers (window.showToast / window.kazmaConfirm) per AGENTS.md —
 * never native browser dialogs.
 *
 * Translations come from window.__KB_STRINGS, injected by the server in
 * knowledge_base.html so the JS-driven per-row strings stay in sync with
 * the Jinja-driven static strings (same i18n source).
 */

// ── In-flight work registry ─────────────────────────────────────────────
// Language switch / page reload can silently orphan a running crawl's UI
// handle.  Components register a predicate here; toggleLanguage() consults
// window.kazmaHasInflightWork() before reloading.
(function () {
  if (typeof window === "undefined") return;
  if (!window.__kazma_inflight_checkers) window.__kazma_inflight_checkers = [];
  // kazmaHasInflightWork is the public read API; do not redefine if another
  // module already installed it.
  if (typeof window.kazmaHasInflightWork !== "function") {
    window.kazmaHasInflightWork = function () {
      return window.__kazma_inflight_checkers.some(function (fn) {
        try { return !!fn(); } catch (e) { return false; }
      });
    };
  }
})();

function knowledgePage() {
  const S = window.__KB_STRINGS || {};

  // How much of a library meaning search reaches (keyword search reaches
  // all of it); empty when the server did not say.
  // The repair sweep's last record: "unknown" until it ran, "rebuilding"
  // while fewer than all chunks carry a vector of the model in use.
  function meaningLabel(m) {
    if (!m) return "";
    if (m.state === "unknown") return S.meaning_unknown || "Meaning search: not checked yet";
    if (!m.available) return S.keyword_only || "Keyword search only";
    const template = m.state === "rebuilding"
      ? (S.meaning_rebuilding || "Meaning search: rebuilding, {v} of {n}")
      : (S.meaning_search || "Meaning search: {v} of {n}");
    return template.replace("{v}", String(m.vectors)).replace("{n}", String(m.chunks));
  }

  // Decorate a library row with the per-row UI strings (so Alpine x-text
  // binds can read them without re-fetching translations per row).
  // "4539 مقطعاً" / "4539 chunks": the catalog's plural forms for the count.
  function chunkCountLabel(n) {
    const f = window.KazmaFormat;
    const forms = S.chunks_count || {};
    return f && f.count ? f.count(forms, n, "{n} chunks") : String(n) + " " + (S.chunks || "chunks");
  }

  function withStrings(lib) {
    return {
      ...lib,
      _t_meaning: meaningLabel(lib.meaning_search),
      _t_chunks: S.chunks || "chunks",
      _t_chunk_count: chunkCountLabel(lib.chunk_count),
      _t_auto_inject: S.auto_inject || "auto-inject",
      _t_ai_on: S.auto_inject_on || "Auto-inject ON",
      _t_ai_off: S.auto_inject_off || "Auto-inject OFF",
      _t_test: S.test || "Test",
      _t_refresh: S.refresh || "Refresh",
      _t_browse: S.browse || "Browse",
      _t_archive: S.archive_label || "Archive",
      _t_unarchive: S.unarchive_label || "Restore",
      _t_delete: S.delete || "Delete",
      _t_search_placeholder: S.search_placeholder || "Ask something…",
      _t_search_btn: S.search_btn || "Search",
      _t_searching: S.searching || "searching…",
      // UI-only panel state
      _search_open: false,
      _query: "",
      _searching: false,
      _hits: null,
      _browse_open: false,
      _chunks: null,
      _chunk_total: 0,
    };
  }

  function toast(msg, type) {
    if (window.showToast) window.showToast(msg, type);
    else console.log(`[${type}] ${msg}`);
  }
  // Text built here: the catalog's text in the page's language, else the
  // English given; {name} placeholders filled from vars.
  function _k(key, en, vars) {
    if (typeof window.kazmaT === "function") return window.kazmaT(key, en, vars);
    let s = en;
    if (vars) for (const v in vars) s = s.split("{" + v + "}").join(String(vars[v]));
    return s;
  }
  // A refusal in the page's language: the route's stable code names a
  // knowledge.err.<code> entry (Knowledge audit KB-S05); its English text is
  // the fallback, with the {reason} and the {limit} it reached where the
  // entry has them (a space at its limit of libraries, the soak S4-09).
  function errorText(data, fallbackKey, fallbackEn) {
    const reason = (data && data.error) || "";
    const limit = data && data.limit != null ? String(data.limit) : "";
    if (data && data.code) {
      return _k("knowledge.err." + data.code, reason || fallbackEn, { reason: reason, limit: limit });
    }
    return reason || _k(fallbackKey, fallbackEn);
  }
  // A copy of a deleted library that is still owed its removal, in words.
  function copyWords(copy) {
    if (copy === "vectors") return _k("knowledge.ui.copy_vectors", "its meaning-search vectors");
    if (copy === "crawl_jobs") return _k("knowledge.ui.copy_crawl_jobs", "its saved crawls");
    if (copy === "fetched_pages") return _k("knowledge.ui.copy_fetched_pages", "the fetched pages kept with it");
    return String(copy);
  }
  // A link only for an http(s) address (KB-S09): a stored javascript: or
  // data: URL is shown as text and never becomes a link.
  function safeHref(url) {
    const value = String(url || "").trim();
    return /^https?:\/\/[^\s]+$/i.test(value) ? value : null;
  }

  return {
    // The page's own strings, for the template's `S.tab_active` and friends.
    // `S` was a closure constant only, so those bindings threw "S is not
    // defined" on every load and the tab labels fell to nothing (2026-09-26,
    // tests/e2e/test_pages_load_clean.py).
    S,
    safeHref,
    // A chunk count with its noun in the page's language (the browse view's
    // "100 of 4539 chunks").
    chunkCount(n) {
      return chunkCountLabel(n);
    },
    loading: false,
    creating: false,
    libraries: [],
    // The tab's list as the server last gave it; "no libraries" only then
    // (tests/test_empty_states_after_load.py).
    librariesLoaded: false,
    viewArchived: false,   // Active (false) / Archived (true) tab state
    // scope: "" = the library's own choice, else Kazma's default.
    form: { id: "", name: "", seed_url: "", scope: "" },
    // What a crawl would fetch, before it starts (POST /api/kb/preview).
    pageLimit: "",
    pageCap: 0,
    invalidPageLimit: false,
    canLiftLimit: false,
    delayMs: 0,
    previewing: false,
    previewResult: null,
    activeJob: null,    // latest ProgressUpdate from /api/kb/jobs/{id}
    _pollTimer: null,
    _pollBusy: false,
    _pollEpoch: 0,
    _activeJobId: null,
    _restoreTimer: null,
    _pollAbort: null,
    _restoreAbort: null,
    _resumeAbort: null,
    _creditsAbort: null,
    _destroyed: false,

    init() {
      // Register an in-flight-work predicate so the language switch warns
      // before reloading (which would orphan this crawl's polling timer).
      // Done in init() so the registry always points at *this* instance.
      if (window.__kazma_inflight_checkers) {
        this._inflightChecker = () => !!this.activeJob && !this.jobDone();
        window.__kazma_inflight_checkers.push(this._inflightChecker);
      }
      this.load();
      this.restoreCrawl();
    },

    destroy() {
      this._destroyed = true;
      ++this._pollEpoch;
      if (this._pollTimer) clearInterval(this._pollTimer);
      if (this._restoreTimer) clearTimeout(this._restoreTimer);
      if (this._pollAbort) this._pollAbort.abort();
      if (this._restoreAbort) this._restoreAbort.abort();
      if (this._resumeAbort) this._resumeAbort.abort();
      if (this._creditsAbort) this._creditsAbort.abort();
      if (this._inflightChecker && window.__kazma_inflight_checkers) {
        const index = window.__kazma_inflight_checkers.indexOf(this._inflightChecker);
        if (index !== -1) window.__kazma_inflight_checkers.splice(index, 1);
      }
    },

    async load() {
      this.loading = true;
      // A tab switch loads another list: until it answers, the old one's
      // emptiness says nothing about it.
      this.librariesLoaded = false;
      try {
        // Fetch active or archived depending on the current tab.
        const url = this.viewArchived
          ? "/api/kb/libraries/archived/list"
          : "/api/kb/libraries";
        const r = await fetch(url);
        const data = await r.json();
        if (!data.ok) throw new Error(errorText(data, "knowledge.ui.load_failed", "failed"));
        if ("page_cap" in data) {
          this.invalidPageLimit = data.page_cap === null;
          this.pageCap = data.page_cap;
          this.canLiftLimit = !!data.can_lift_limit;
          this.delayMs = data.delay_ms;
        }
        this.libraries = (data.libraries || []).map(withStrings);
        this.librariesLoaded = true;
      } catch (e) {
        toast(_k("knowledge.ui.load_failed", "Failed to load libraries: {error}", { error: e.message }), "error");
      } finally {
        this.loading = false;
      }
    },

    async ingest(mode) {
      if (!this.form.id || !this.form.seed_url) return;
      const lib_id = this.form.id.trim();
      const name = (this.form.name || lib_id).trim();
      const url = this.form.seed_url.trim();

      const limit = this.chosenLimit();
      if (mode === "site" && limit === 0) {
        if (!this.canLiftLimit || !window.kazmaConfirm || !await window.kazmaConfirm({
          title: _k("knowledge.unlimited_title", ""),
          message: _k("knowledge.unlimited_message", ""),
          confirmText: _k("knowledge.unlimited_confirm", ""),
          cancelText: _k("knowledge.ui.cancel", "Cancel"),
        })) return;
      }
      // The library is created by its first ingest, once the page was
      // fetched or the crawl admitted (KB-S09): a refused address leaves
      // no empty library behind.
      this.creating = true;
      try {
        const r = await fetch("/api/kb/ingest", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ library_id: lib_id, name: name, url: url, mode: mode,
                                 max_pages: mode === "site" && this.pageLimit !== "" ? limit : null,
                                 scope: mode === "site" ? (this.form.scope || null) : null }),
        });
        const data = await r.json();
        if (!data.ok) throw new Error(errorText(data, "knowledge.ui.ingest_failed", "Ingest failed"));

        if (mode === "page") {
          // Page ingest: show clean toast from structured fields, not raw internal message.
          if (data.chunks_new > 0) {
            toast(window.kazmaCount("knowledge.page_ingested", data.chunks_new), "success");
          } else if (data.errors && data.errors.length) {
            toast((S.page_ingested_failed || "Ingest failed: {error}").replace("{error}", data.errors[0]), "error");
          } else {
            toast(window.kazmaCount("knowledge.page_ingested", 0), "info");
          }
          this.resetForm();
          await this.load();
        } else {
          // Site crawl: start polling the job.
          this.activeJob = { phase: "starting", message: "starting…", library_id: lib_id };
          this._pollJob(data.job_id);
          toast(S.crawl_started || "Crawl started.", "info");
          this.resetForm();
        }
      } catch (e) {
        toast(e.message, "error");
      } finally {
        this.creating = false;
      }
    },

    async restoreCrawl() {
      if (this._destroyed || this._restoreAbort) return;
      const controller = new AbortController();
      this._restoreAbort = controller;
      const deadline = setTimeout(() => controller.abort(), 10000);
      try {
        const response = await fetch('/api/kb/jobs', { signal: controller.signal });
        const data = await response.json();
        if (this._destroyed) return;
        if (!data.ok) throw new Error(errorText(data, 'knowledge.status_unavailable', 'Crawl status unavailable; retrying'));
        const rows = data.jobs || [];
        const root = typeof document !== 'undefined' && document.getElementById ? document.getElementById('knowledge-root') : null;
        const requested = root && typeof root.getAttribute === 'function' ? root.getAttribute('data-job') :
          ((typeof URLSearchParams !== 'undefined' && window.location) ? new URLSearchParams(window.location.search).get('job') : null);
        const pending = rows.find(row => row.status === 'running' || row.status === 'interrupted');
        const job = requested ? rows.find(row => row.job_id === requested) : (pending || rows[0]);
        if (requested && !job) throw new Error(_k('knowledge.status_unavailable', 'Crawl status unavailable; retrying'));  // API sorts retained outcomes newest first.
        if (job && !this._activeJobId) this._pollJob(job.job_id, !!pending);
        else if (!this._activeJobId && this.activeJob?.poll_error) this.activeJob = null;
      } catch (error) {
        if (!this._destroyed && !this._activeJobId) {
          this.activeJob = { phase: 'error', poll_error: error.message || _k('knowledge.status_unavailable', 'Crawl status unavailable; retrying') };
          this._restoreTimer = setTimeout(() => this.restoreCrawl(), 5000);
        }
      } finally {
        clearTimeout(deadline);
        this._restoreAbort = null;
      }
    },

    async resumeCrawl(more = false) {
      if (this._destroyed || this._resumeAbort || !this.activeJob) return;
      if (more ? !this.activeJob.next_pages : !this.activeJob.resume_available) return;
      const query = more ? "?after=" + this.activeJob.after : "";
      const jobId = this.activeJob.job_id;
      this.activeJob.resume_available = false;
      const controller = new AbortController();
      this._resumeAbort = controller;
      const deadline = setTimeout(() => controller.abort(), 10000);
      try {
        const response = await fetch(`/api/kb/jobs/${encodeURIComponent(jobId)}/resume` + query, { method: 'POST', signal: controller.signal });
        const data = await response.json();
        if (this._destroyed) return;
        if (!data.ok) throw new Error(errorText(data, 'knowledge.resume_failed', 'Could not resume crawl'));
        this.activeJob = { ...this.activeJob, next_pages: 0, phase: 'starting', poll_error: '' };
        this._pollJob(data.job_id);
      } catch (error) {
        if (this._destroyed) return;
        this.activeJob.resume_available = !more;
        this.activeJob.poll_error = error.message;
      } finally {
        clearTimeout(deadline);
        this._resumeAbort = null;
      }
    },

    async refreshCredits() {
      // Asked with the install's Firecrawl key: the admin's (a member's page
      // draws no button).
      if (typeof kazmaInstallSettings === 'function' && !kazmaInstallSettings()) return;
      if (this._destroyed || this._creditsAbort) return;
      const controller = new AbortController();
      this._creditsAbort = controller;
      const deadline = setTimeout(() => controller.abort(), 20000);
      try {
        const response = await fetch('/api/kb/services/firecrawl/credits/refresh', { method: 'POST', signal: controller.signal });
        const data = await response.json();
        if (this._destroyed) return;
        if (!data.ok) throw new Error(errorText(data, 'knowledge.credits_unavailable', 'Credit balance unavailable'));
        if (this.activeJob?.acquisition) this.activeJob.acquisition.provider_balances = data.balances;
      } catch (error) {
        if (!this._destroyed && this.activeJob) this.activeJob.poll_error = error.message;
      } finally {
        clearTimeout(deadline);
        this._creditsAbort = null;
      }
    },

    _pollJob(jobId, notify = true) {
      if (this._destroyed) return;
      this._activeJobId = jobId;
      if (this._restoreTimer) clearTimeout(this._restoreTimer);
      const epoch = ++this._pollEpoch;
      if (this._pollTimer) clearInterval(this._pollTimer);
      this._pollTimer = setInterval(async () => {
        if (this._pollBusy || epoch !== this._pollEpoch) return;
        this._pollBusy = true;
        const controller = new AbortController();
        this._pollAbort = controller;
        const deadline = setTimeout(() => controller.abort(), 10000);
        try {
          const r = await fetch(`/api/kb/jobs/${encodeURIComponent(jobId)}`, { signal: controller.signal });
          const data = await r.json();
          if (epoch !== this._pollEpoch) return;
          if (!data.ok) throw new Error(errorText(data, 'knowledge.status_unavailable', 'Crawl status unavailable; retrying'));
          this.activeJob = { ...data.job, poll_error: '' };
          if (this.jobDone()) {
            clearInterval(this._pollTimer);
            this._pollTimer = null;
            await this.load();
            // Clean toast from STRUCTURED fields, not the raw internal job
            // message (which used to dump "done: 8/200 pages, 210 chunks
            // (+0 deduped), 113 failed — first failure: ..." into the toast).
            const j = data.job || {};
            if (!notify) return;  // Reopening a retained receipt is not a new completion.
            if (j.phase === 'interrupted') return;
            if (j.phase === 'error') {
              toast(j.message || _k('knowledge.phase_error', 'Error'), 'error');
              return;
            }
            const fetched = j.fetched || 0;
            const discovered = j.discovered || 0;
            const ingested = j.ingested || 0;
            const failed = j.failed || 0;
            const unchanged = j.pages_unchanged || 0;
            const extra =
              (unchanged ? " · " + _k("knowledge.crawl_unchanged", "{n} unchanged", { n: unchanged }) : "");
            // Each count in its plural form: "200 pages", "210 مقاطع".
            const pages = window.kazmaCount("knowledge.pages_count", discovered);
            const chunks = chunkCountLabel(ingested);
            if (ingested === 0 && fetched === 0) {
              toast(S.crawl_finished_empty || "Crawl finished but no pages were ingested.", "warning");
            } else if (j.acquisition && j.acquisition.status === 'partial' && failed === 0) {
              toast(_k('knowledge.discovery_incomplete', 'Crawl finished with incomplete discovery; review the retained outcomes.'), 'warning');
            } else if (failed > 0) {
              toast(
                (S.crawl_finished_partial || "Crawl finished: {fetched}/{pages} · {chunks} · {failed} failed")
                  .replace("{fetched}", fetched).replace("{pages}", pages)
                  .replace("{chunks}", chunks).replace("{failed}", failed) + extra,
                "warning",
              );
            } else {
              toast(
                (S.crawl_finished_ok || "Crawl finished: {fetched}/{pages} · {chunks}")
                  .replace("{fetched}", fetched).replace("{pages}", pages)
                  .replace("{chunks}", chunks) + extra,
                "success",
              );
            }
          }
        } catch (error) {
          if (epoch === this._pollEpoch) {
            this.activeJob = { ...(this.activeJob || {}), poll_error: error.message || _k('knowledge.status_unavailable', 'Crawl status unavailable; retrying') };
          }
        } finally {
          clearTimeout(deadline);
          this._pollAbort = null;
          this._pollBusy = false;
        }
      }, 2000);
    },

    // A crawl that finished with failed or uncertain pages is never shown as
    // plainly "Done" (KB-S15). A limit (the page cap, a sitemap read in part)
    // is a note on a completed crawl, not a failure (2026-10-31).
    jobPartial() {
      const a = this.activeJob && this.activeJob.acquisition;
      return !!(this.activeJob && this.activeJob.phase === "done"
        && ((a && a.status === "partial") || (this.activeJob.failed || 0) > 0));
    },
    // Done, but every page was kept out by a rule: nothing reached the library.
    jobEmpty() {
      return !!(this.activeJob && (this.activeJob.notes || []).includes("nothing_stored"));
    },
    // The card's accent: green done, yellow partial or empty, red failed.
    jobColor() {
      if (!this.activeJob || !this.jobDone()) return "var(--accent)";
      if (this.activeJob.phase === "error") return "var(--danger)";
      if (this.activeJob.phase === "interrupted" || this.jobPartial() || this.jobEmpty()) return "var(--warning)";
      return "var(--success)";
    },
    // How many pages ended each way, in report order; zero counts left out.
    reportCounts() {
      const pages = (this.activeJob && this.activeJob.pages) || [];
      return ["ingested", "unchanged", "excluded", "removed", "failed", "uncertain", "pending"]
        .map((outcome) => ({ outcome: outcome, count: pages.filter((p) => p.outcome === outcome).length }))
        .filter((entry) => entry.count > 0);
    },
    // The pages that did not reach the library, failures first; then the
    // pages the site removed, which left it.
    reportPages() {
      const pages = (this.activeJob && this.activeJob.pages) || [];
      const rank = { failed: 0, uncertain: 1, pending: 2, excluded: 3, removed: 4 };
      return pages.filter((p) => p.outcome in rank).sort((a, b) => rank[a.outcome] - rank[b.outcome]);
    },
    outcomeLabel(outcome) {
      return _k("knowledge.outcome." + outcome, outcome);
    },
    outcomeColor(outcome) {
      if (outcome === "failed") return "var(--danger)";
      if (outcome === "uncertain" || outcome === "pending") return "var(--warning)";
      if (outcome === "excluded" || outcome === "removed") return "var(--text-secondary)";
      return "var(--success)";
    },
    // A page (or its reason code) worded from the catalog: why it was not
    // stored, and what the owner can do.
    reasonText(page) {
      const reason = (page && page.reason !== undefined ? page.reason : page) || "other";
      return _k("knowledge.reason." + reason, reason);
    },
    reasonHint(page) {
      const reason = (page && page.reason !== undefined ? page.reason : page) || "other";
      return _k("knowledge.hint." + reason, "");
    },
    noteText(note) {
      return _k("knowledge.note." + note, note);
    },
    jobTitle() {
      if (!this.activeJob) return "";
      const p = this.activeJob.phase;
      if (p === "done" && this.jobPartial()) return _k("knowledge.phase_partial", "Finished with failures");
      if (p === "done" && this.jobEmpty()) return _k("knowledge.verdict.empty", "Stored nothing");
      if (p === "done") return _k("knowledge.phase_done", "Done");
      if (p === "error") return _k("knowledge.phase_error", "Error");
      if (p === "interrupted") return _k("knowledge.phase_interrupted", "Interrupted");
      return _k("knowledge.phase_running", "Crawling…");
    },
    jobIcon() {
      if (!this.activeJob) return "info";
      if (this.activeJob.phase === "done") return this.jobPartial() || this.jobEmpty() ? "alert" : "check-circle";
      if (["error", "interrupted"].includes(this.activeJob.phase)) return "alert";
      return "spider";
    },
    jobDone() {
      return this.activeJob && ["done", "error", "interrupted"].includes(this.activeJob.phase);
    },

    resetForm() {
      this.pageLimit = "";
      this.form = { id: "", name: "", seed_url: "", scope: "" };
      this.previewResult = null;
    },

    // The crawl's own discovery, nothing stored: where the list came from
    // and how many pages each scope holds.
    async preview() {
      const url = (this.form.seed_url || "").trim();
      if (!url || this.previewing) return;
      this.previewing = true;
      this.previewResult = null;
      try {
        const r = await fetch("/api/kb/preview", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ url: url, scope: this.form.scope || null }),
        });
        const data = await r.json();
        if (!data.ok) throw new Error(errorText(data, "knowledge.preview_failed", "Preview failed"));
        if (url !== this.form.seed_url.trim()) return;
        this.previewResult = data.preview;
        this.pageCap = data.preview.page_cap;
        this.delayMs = data.preview.delay_ms;
        // The scope the preview was made for is now the owner's choice.
        if (!this.form.scope) this.form.scope = this.scopeWord(data.preview.scope);
      } catch (e) {
        toast(_k("knowledge.preview_failed", "Preview failed: {error}", { error: e.message }), "error");
      } finally {
        this.previewing = false;
      }
    },

    // A crawl scope in the owner's words (the server's PREVIEW_SCOPES).
    scopeWord(mode) {
      return { tree: "section", prefix: "section", domain: "site", exact: "page" }[mode] || "section";
    },

    scopeLabel(word) {
      if (word === "site") return _k("knowledge.scope_site", "Whole site");
      if (word === "page") return _k("knowledge.scope_page", "Just this page");
      return _k("knowledge.scope_section", "This section");
    },

    previewSource() {
      const source = this.previewResult ? this.previewResult.source : "";
      if (source === "sitemap") return _k("knowledge.preview_source.sitemap", "Listed by the site's sitemap.");
      if (source === "llms_txt") return _k("knowledge.preview_source.llms_txt", "Listed by the site's llms.txt.");
      if (source === "link_walk") return _k("knowledge.preview_source.link_walk", "Found by following the page's links.");
      if (source === "single_page") return _k("knowledge.preview_source.single_page", "Just this page.");
      return _k("knowledge.preview_source.seed_only", "Only this page could be read; its links could not be followed.");
    },

    previewCount(word) {
      const scope = this.previewResult && this.previewResult.scopes[word];
      if (!scope) return _k("knowledge.preview_unknown", "known once crawled");
      return window.kazmaCount("knowledge.pages_count", scope.pages);
    },

    previewSample() {
      const scope = this.previewResult && this.previewResult.scopes[this.form.scope || "section"];
      return scope ? scope.sample : [];
    },

    knownPages() {
      const scope = this.previewResult?.scopes[this.form.scope || "section"];
      return scope?.pages || 0;
    },

    chosenLimit() {
      if (this.pageLimit === "0") return 0;
      if (this.pageLimit) return Math.min(Number(this.pageLimit), this.pageCap);
      return Math.min(this.knownPages() || this.pageCap, this.pageCap) || null;
    },

    limitChoices() {
      return [...new Set([200, 500, 1000, this.pageCap])].filter(n => n > 0 && n <= this.pageCap);
    },

    limitLabel() {
      const n = this.knownPages();
      return n && n <= this.pageCap
        ? window.kazmaCount("knowledge.all_pages", n, { n: window.KazmaFormat.number(n) })
        : _k("knowledge.use_maximum", "", { n: window.KazmaFormat.number(this.pageCap) });
    },

    limitWarning() {
      const left = Math.max(0, this.knownPages() - this.pageCap);
      return window.kazmaCount("knowledge.limit_left", this.pageCap, {
        n: window.KazmaFormat.number(this.pageCap),
        left: window.kazmaCount("knowledge.pages_count", left, { n: window.KazmaFormat.number(left) }),
      });
    },

    delayEstimate() {
      const n = Math.min(this.knownPages(), this.chosenLimit() || this.knownPages());
      const seconds = Math.ceil(n * this.delayMs / 1000);
      return window.kazmaCount("knowledge.delay_estimate", n, {
        n: window.KazmaFormat.number(n),
        seconds: window.kazmaCount("knowledge.wait_seconds", seconds, { n: window.KazmaFormat.number(seconds) }),
      });
    },

    previewOverCap() {
      const scope = this.previewResult && this.previewResult.scopes[this.form.scope || "section"];
      return !!scope && scope.pages > this.previewResult.page_cap;
    },

    switchTab(toArchived) {
      if (this.viewArchived === toArchived) return;
      this.viewArchived = toArchived;
      this.load();
    },

    async archive(lib) {
      // Archive hides the library from the Active list without deleting
      // its chunks (they stay searchable). Useful for failed/abandoned
      // crawls. Mirrors the Research panel's archive pattern.
      try {
        const r = await fetch(`/api/kb/libraries/${lib.id}/archive`, { method: "POST" });
        const data = await r.json();
        if (!data.ok) throw new Error(errorText(data, "knowledge.ui.archive_failed", "Archive failed"));
        toast(S.archived_msg || "Library archived.", "info");
        await this.load();
      } catch (e) {
        toast(e.message, "error");
      }
    },

    async unarchive(lib) {
      try {
        const r = await fetch(`/api/kb/libraries/${lib.id}/unarchive`, { method: "POST" });
        const data = await r.json();
        if (!data.ok) throw new Error(errorText(data, "knowledge.ui.unarchive_failed", "Unarchive failed"));
        toast(S.restored_msg || "Library restored.", "success");
        await this.load();
      } catch (e) {
        toast(e.message, "error");
      }
    },

    testSearch(lib) {
      lib._search_open = !lib._search_open;
      lib._browse_open = false;
    },
    async runSearch(lib) {
      if (!lib._query || !lib._query.trim()) return;
      lib._searching = true;
      lib._hits = null;
      try {
        const r = await fetch("/api/kb/search", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ library_id: lib.id, query: lib._query, top_k: 5 }),
        });
        const data = await r.json();
        if (!data.ok) throw new Error(errorText(data, "knowledge.ui.search_failed", "Search failed"));
        lib._hits = data.hits;
        // A layer of the search failed: the hits may miss some matches.
        if (data.partial) {
          toast(_k("knowledge.ui.search_partial",
            "Part of the search could not run, so these results may be missing some matches."), "warning");
        }
      } catch (e) {
        toast(e.message, "error");
      } finally {
        lib._searching = false;
      }
    },

    async browse(lib) {
      lib._browse_open = !lib._browse_open;
      lib._search_open = false;
      if (lib._browse_open && !lib._chunks) {
        try {
          const r = await fetch(`/api/kb/libraries/${lib.id}/chunks?limit=100`);
          const data = await r.json();
          if (!data.ok) throw new Error(errorText(data, "knowledge.ui.browse_failed", "Browse failed"));
          lib._chunks = data.chunks;
          lib._chunk_total = data.total;
        } catch (e) {
          toast(e.message, "error");
        }
      }
    },

    async refresh(lib) {
      if (!lib.seed_url) return;
      let ok = true;
      if (window.kazmaConfirm) {
        ok = await window.kazmaConfirm({
          title: (S.refresh_confirm_title || "Re-ingest library?"),
          message: (S.refresh_confirm_msg || "Re-crawl seed."),
          confirmText: lib._t_refresh,
          cancelText: _k("knowledge.ui.cancel", "Cancel"),
        });
      }
      if (!ok) return;
      try {
        const r = await fetch(`/api/kb/libraries/${lib.id}/refresh`, { method: "POST" });
        const data = await r.json();
        if (!data.ok) throw new Error(errorText(data, "knowledge.ui.refresh_failed", "Refresh failed"));
        this.activeJob = { phase: "starting", message: "refreshing…", library_id: lib.id };
        this._pollJob(data.job_id);
        toast(S.refresh_started || "Refresh started.", "info");
      } catch (e) {
        toast(e.message, "error");
      }
    },

    async toggleAutoInject(lib, value) {
      // Optimistic toggle; revert on failure.
      const prev = lib.auto_inject;
      lib.auto_inject = value;
      try {
        const r = await fetch(`/api/kb/libraries/${lib.id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ auto_inject: value }),
        });
        const data = await r.json();
        if (!data.ok) throw new Error(errorText(data, "knowledge.ui.update_failed", "Update failed"));
        toast(
          value ? (S.auto_on_msg || "Auto-inject ON.") : (S.auto_off_msg || "Auto-inject OFF."),
          value ? "success" : "info",
        );
      } catch (e) {
        lib.auto_inject = prev;
        toast(e.message, "error");
      }
    },

    async del(lib) {
      let ok = true;
      if (window.kazmaConfirm) {
        const title = (S.delete_confirm_title || "Delete \"{name}\"?").replace("{name}", lib.name);
        const msg = (S.delete_confirm_msg || "Delete {n} chunks.").replace("{n}", lib.chunk_count);
        ok = await window.kazmaConfirm({
          title: title,
          message: msg,
          confirmText: _k("knowledge.ui.delete", "Delete"),
          cancelText: _k("knowledge.ui.cancel", "Cancel"),
          danger: true,
        });
      }
      if (!ok) return;
      try {
        const r = await fetch(`/api/kb/libraries/${lib.id}`, { method: "DELETE" });
        const data = await r.json();
        if (!data.ok) throw new Error(errorText(data, "knowledge.ui.delete_failed", "Delete failed"));
        if (data.complete === false) {
          // A copy could not be removed yet: said, never "deleted" alone.
          toast(_k("knowledge.ui.delete_incomplete",
            "The library is deleted, but Kazma could not remove some of its copies yet ({pending}). "
            + "Kazma keeps trying until they are gone.",
            { pending: (data.pending || []).map(copyWords)
              .join(document.documentElement.dir === "rtl" ? "، " : ", ") }), "warning");
        } else {
          toast(S.library_deleted || "Library deleted.", "success");
        }
        await this.load();
      } catch (e) {
        toast(e.message, "error");
      }
    },
  };
}
if (typeof window !== "undefined") window.knowledgePage = knowledgePage;
