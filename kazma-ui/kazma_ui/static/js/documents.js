/**
 * Documents page logic.
 *
 * Backed by /api/documents/* (see kazma_ui/documents_api.py). Every operation
 * delegates to the shared DocumentIngestionService; this file adds no parsing
 * or business logic. Uses the unified toast helper (window.showToast) and the
 * unified confirm helper (window.kazmaConfirm) — never native dialogs.
 */

function documentsPage() {
  return {
    documents: [],
    // Documents taken out of this shared space by their makers (Spaces
    // S2-12): the line the space keeps. And the person's spaces, to move
    // their own documents between their own space and a shared one.
    takenOut: [],
    spacesHere: (window.kazmaSpace && window.kazmaSpace.spaces) || [],
    // The files of this space's own folder (Spaces S2-12): a page of them,
    // "none" only once the server answered; only a plain space has them.
    files: [],
    filesAvailable: false,
    filesLoading: false,
    filesLoaded: false,
    filesError: false,
    filesTotal: 0,
    filesOffset: 0,
    filesLimit: 50,
    filesCut: false,
    filesTakenOut: [],
    // The library and the audit history say "none" only after the server
    // answered: an empty list before that is "not loaded yet", and the page
    // said "No documents yet." for seconds over a library of five
    // (2026-10-15, tests/test_empty_states_after_load.py).
    documentsLoading: false,
    documentsLoaded: false,
    // The last failed read's reason (the server's words), "" when the last
    // read succeeded (audit 2026-10-26 AUD-058).
    documentsError: "",
    auditLoaded: false,
    auditFailed: false,
    selected: null,
    versions: [],
    jobs: [],
    artifacts: [],
    preview: "",
    pageCount: 0,
    currentState: "",
    health: null,
    dragover: false,
    uploading: false,
    forceOcr: false,
    libraryId: "",
    libraries: [],
    _librariesLoaded: false,
    // The libraries the selected document answers from ([{id, name}]);
    // null while unknown (the server could not say), never a guessed [].
    inLibraries: null,
    events: [],
    eventsFor: null,
    convertFormat: "pdf",
    splitStart: 1,
    splitEnd: 0,
    acting: false,
    _poll: null,
    // Phase 9 operations panel
    capacity: null,
    ops: null,
    readiness: null,
    auditEvents: [],
    gcReport: null,
    maintenanceRunning: false,

    toast(msg, type = "info") {
      if (window.showToast) window.showToast(msg, type);
      else console.log(`[documents:${type}]`, msg);
    },

    async init() {
      document.addEventListener("kazma:spaces", (event) => {
        this.spacesHere = Array.isArray(event.detail) ? event.detail : [];
      });
      await this.loadDocuments();
      await this.loadFiles();
      await this.loadHealth();
      await this.loadOps();
      await this.openJobFromAddress();
    },

    /** `/documents?job=<id>` opens that job's document, its Jobs list
     *  showing the job (and its Retry, when it was dead-lettered): the
     *  Dashboard's open problem and a run incident link here. */
    async openJobFromAddress() {
      // From the page (data-job, from the request): a soft navigation runs
      // this before it pushes the new address.
      const root = document.getElementById("documents-root");
      let jobId = root ? root.getAttribute("data-job") || "" : "";
      if (!jobId) {
        try {
          jobId = new URLSearchParams(window.location.search).get("job") || "";
        } catch (e) {
          jobId = "";
        }
      }
      if (!/^[0-9a-f-]{8,64}$/i.test(jobId)) return false;
      const j = await window.kazmaGetJson(`/api/documents/jobs/${encodeURIComponent(jobId)}`);
      const documentId = j && j.ok && j.job ? String(j.job.document_id || "") : "";
      if (!documentId) {
        this.toast(kazmaT("documents.js.job_not_found", "That document job was not found."), "warning");
        return false;
      }
      await this.openDocument(documentId);
      return true;
    },

    /** A page of this space's own files (Spaces S2-12). */
    async loadFiles() {
      this.filesLoading = true;
      let read = false;
      try {
        const query = `?offset=${this.filesOffset}&limit=${this.filesLimit}`;
        const j = await window.kazmaGetJson("/api/space-files" + query);
        if (!j || !j.ok) {
          this.filesError = true;
          return false;
        }
        this.filesError = false;
        this.filesAvailable = !!j.available;
        this.files = Array.isArray(j.files) ? j.files : [];
        this.filesTotal = Number(j.total) || 0;
        this.filesCut = !!j.cut;
        this.filesTakenOut = Array.isArray(j.taken_out) ? j.taken_out : [];
        read = true;
        this.filesLoaded = true;
      } finally {
        this.filesLoading = false;
      }
      if (read && this.files.length === 0 && this.filesOffset > 0 && this.filesTotal > 0) {
        // The last page emptied (its file moved): the one before it.
        this.filesOffset = Math.max(0, Math.floor((this.filesTotal - 1) / this.filesLimit) * this.filesLimit);
        return this.loadFiles();
      }
      return read;
    },

    /** The panel shows in a plain space, also when its first read failed. */
    filesShown() {
      const here = this._spaceHere();
      return this.filesAvailable || (this.filesError && !!here && here.kind !== "host");
    },

    async pageFiles(step) {
      const next = this.filesOffset + step * this.filesLimit;
      if (next < 0 || next >= this.filesTotal) return;
      this.filesOffset = next;
      await this.loadFiles();
    },

    filesPageText() {
      const start = this.filesTotal ? this.filesOffset + 1 : 0;
      const end = Math.min(this.filesOffset + this.filesLimit, this.filesTotal);
      const n = (v) => (window.KazmaFormat ? window.KazmaFormat.number(v) : String(v));
      return kazmaT("documents.files.page", "{start}–{end} of {total}",
        { start: n(start), end: n(end), total: n(this.filesTotal) });
    },

    fileMeta(f) {
      const kb = Math.max(1, Math.round((Number(f.size) || 0) / 102.4) / 10);
      const size = window.KazmaFormat
        ? window.KazmaFormat.number(kb, { style: "unit", unit: "kilobyte", maximumFractionDigits: 1 })
        : String(kb);
      const when = window.KazmaFormat ? window.KazmaFormat.dateTime(f.modified) : String(f.modified || "");
      return size + " · " + when;
    },

    // The shared .badge tones. Cancelled is neutral, as on every page:
    // someone stopped it, nothing failed.
    stateClass(state) {
      if (!state) return "badge-neutral";
      if (state === "ready") return "badge-success";
      if (state === "cancelled") return "badge-neutral";
      if (["dead_letter", "rejected"].includes(state)) return "badge-danger";
      // Ready but never published: Retry rebuilds it (recheck 5).
      if (state === "needs_reprocessing") return "badge-warning";
      return "badge-accent";
    },

    capClass(readiness) {
      if (readiness === "ready") return "badge-success";
      if (readiness === "degraded") return "badge-warning";
      return "badge-neutral";
    },

    // Where untrusted documents run (health.worker_isolation): the profile,
    // the broker the guard runs, and the one step that fixes what is not
    // right. Words from the catalog; the command is shown as it is.
    isolation() {
      return this.health && this.health.worker_isolation ? this.health.worker_isolation : null;
    },

    isolationLabel() {
      const w = this.isolation();
      return w ? kazmaT("documents.isolation_mode_" + w.mode, w.mode) : "";
    },

    brokerLabel() {
      const w = this.isolation();
      const broker = w && w.supervisor ? w.supervisor.broker : null;
      if (!broker || !broker.state || w.mode !== "container") return "";
      return kazmaT("documents.broker_state_" + broker.state, broker.state);
    },

    isolationAction() {
      const w = this.isolation();
      return w && w.action ? w.action : null;
    },

    isolationActionText() {
      const action = this.isolationAction();
      return action ? kazmaT("documents.isolation_action." + action.code, action.message) : "";
    },

    isolationNeedsSettings() {
      const action = this.isolationAction();
      return !!action && (action.code === "use_container" || action.code === "remove_environment_override");
    },

    async loadDocuments() {
      this.documentsLoading = true;
      try {
        const r = await fetch("/api/documents");
        const j = await r.json();
        if (j.ok) {
          this.documents = j.documents || [];
          this.takenOut = Array.isArray(j.taken_out) ? j.taken_out : [];
          this.documentsLoaded = true;
          this.documentsError = "";
        } else {
          // An `ok: false` answer (the platform unavailable, a 500) left the
          // list blank with no loading, empty or error state (audit
          // 2026-10-26 AUD-058). Say the read failed, and keep what an
          // earlier read gave.
          this.documentsError = String((j && j.error) || r.status || "");
        }
      } catch (e) {
        this.documentsError = String((e && e.message) || e || "");
        this.toast(kazmaT('documents.js.failed_to_load_documents', "Failed to load documents"), "error");
      } finally {
        this.documentsLoading = false;
      }
    },

    async loadHealth() {
      try {
        const r = await fetch("/api/documents/health");
        const j = await r.json();
        if (j.ok) this.health = j.health;
      } catch (e) {
        /* non-fatal */
      }
    },

    async loadOps() {
      // Capacity/queue snapshot, storage metrics, readiness, and audit page.
      // The audit trail names every document and actor of the space: the
      // admin's (its handler asks). A member's page has no audit section and
      // asks nothing of it (2026-12-05).
      const adminHere = typeof kazmaInstallSettings !== "function" || kazmaInstallSettings();
      try {
        const [cap, met, rdy, aud] = await Promise.all([
          window.kazmaGetJson("/api/documents/ops/capacity"),
          window.kazmaGetJson("/api/documents/ops/metrics"),
          window.kazmaGetJson("/api/documents/ops/readiness"),
          adminHere ? window.kazmaGetJson("/api/documents/ops/audit?limit=25") : Promise.resolve(null),
        ]);
        this.capacity = cap?.ok && cap.capacity ? cap.capacity : {
          status: "unavailable", degraded_reasons: [cap?.code || "capacity_unavailable"],
        };
        this.ops = met?.ok ? met.metrics || null : null;
        this.readiness = rdy?.ok && rdy.readiness ? rdy.readiness : {
          status: "unavailable", accepting_durable_writes: false,
          degraded_reasons: [rdy?.code || "readiness_unavailable"],
        };
        if (!adminHere) {
          this.auditLoaded = false;
          this.auditFailed = false;
        } else if (aud?.ok) {
          this.auditEvents = aud.events || [];
          this.auditLoaded = true;
          this.auditFailed = false;
        } else {
          // Same rule as the library (audit 2026-10-26 AUD-058): a failed
          // read is said, never a blank history.
          this.auditFailed = true;
        }
      } catch (e) {
        this.auditFailed = true;
      }
    },

    fmtBytes(n) {
      if (n === null || n === undefined) return "—";
      const u = ["B", "KB", "MB", "GB", "TB"];
      let i = 0;
      let v = Number(n);
      while (v >= 1024 && i < u.length - 1) {
        v /= 1024;
        i++;
      }
      return `${v.toFixed(v < 10 && i > 0 ? 1 : 0)} ${u[i]}`;
    },

    capStatusClass(status) {
      // Capacity says "ok", storage readiness says "ready": both are green.
      // Readiness used to fall through to the "unavailable" colour.
      if (status === "ok" || status === "ready") return "badge-success";
      if (status === "degraded") return "badge-warning";
      return "badge-neutral";
    },

    async runGc() {
      // Always dry-run first, then confirm with kazmaConfirm before deleting.
      if (this.maintenanceRunning) return;
      this.maintenanceRunning = true;
      try {
        if (typeof kazmaInstallSettings === 'function' && !kazmaInstallSettings()) return;
        const dr = await fetch("/api/documents/ops/maintenance/dry-run", {
          method: "POST",
        });
        if (dr.status === 401 || dr.status === 403) {
          this.toast(kazmaT('documents.js.admin_privileges_required_to_run', "Admin privileges required to run garbage collection"), "error");
          return;
        }
        const dj = await dr.json();
        if (!dj.ok) {
          this.toast(kazmaT('documents.js.garbage_collection_dry_run_failed', "Garbage-collection dry-run failed"), "error");
          return;
        }
        this.gcReport = dj.report;
        const rep = dj.report || {};
        const wouldDelete =
          (rep.deleted_blobs || 0) +
          (rep.deleted_manifests || 0) +
          (rep.deleted_blob_rows || 0) +
          (rep.deleted_staging || 0);
        if (wouldDelete === 0) {
          this.toast(kazmaT('documents.js.nothing_to_reclaim_the_store', "Nothing to reclaim — the store is already clean"), "info");
          await this.loadOps();
          return;
        }
        const proceed = await window.kazmaConfirm({
          title: kazmaT('documents.js.run_garbage_collection', "Run garbage collection?"),
          message: window.kazmaCount('documents.js.gc_confirm', wouldDelete, { size: this.fmtBytes(rep.reclaimed_bytes) }),
          confirmText: kazmaT('documents.js.run_gc', "Run GC"),
          cancelText: kazmaT('common.cancel', "Cancel"),
          danger: true,
        });
        if (!proceed) return;
        if (typeof kazmaInstallSettings === 'function' && !kazmaInstallSettings()) return;
        const rr = await fetch("/api/documents/ops/maintenance/run", { method: "POST" });
        const rj = await rr.json();
        if (rj.ok) {
          this.gcReport = rj.report;
          this.toast(
            window.kazmaCount('documents.js.gc_done', rj.report.deleted_blobs || 0, { size: this.fmtBytes(rj.report.reclaimed_bytes) }),
            "success",
          );
          await this.loadOps();
        } else {
          this.toast(kazmaT('documents.js.garbage_collection_failed', "Garbage collection failed"), "error");
        }
      } catch (e) {
        this.toast(kazmaT('documents.js.garbage_collection_error', "Garbage collection error"), "error");
      } finally {
        this.maintenanceRunning = false;
      }
    },

    onPick(ev) {
      const file = ev.target.files && ev.target.files[0];
      if (file) this.upload(file);
      ev.target.value = "";
    },

    onDrop(ev) {
      this.dragover = false;
      const file = ev.dataTransfer.files && ev.dataTransfer.files[0];
      if (file) this.upload(file);
    },

    async upload(file) {
      this.uploading = true;
      try {
        // Encode filename: HTTP headers are Latin-1 only. Arabic/emoji/smart
        // quotes in PDF names used to throw in fetch → bare "Upload failed".
        const encodedName = encodeURIComponent(file.name || "upload.bin");
        const qs = new URLSearchParams();
        if (this.forceOcr) qs.set("force_ocr", "1");
        qs.set("filename", encodedName);
        const url = "/api/documents?" + qs.toString();
        const r = await fetch(url, {
          method: "POST",
          headers: {
            "X-Document-Filename": encodedName,
            "Content-Type": "application/octet-stream",
            Accept: "application/json",
          },
          body: file,
        });
        let j = {};
        try {
          j = await r.json();
        } catch (_) {
          this.toast(
            r.status === 401
              ? kazmaT('documents.js.upload_not_authed', 'Upload failed: not authenticated (re-login / set secret)')
              : kazmaT('documents.js.upload_http', 'Upload failed (HTTP {status})', { status: r.status || 'network' }),
            "error",
          );
          return;
        }
        if (!r.ok || !j.ok) {
          const msg =
            j.error ||
            (r.status === 401
              ? kazmaT('documents.js.not_authed', 'Not authenticated — re-login or check KAZMA_SECRET')
              : kazmaT('documents.js.upload_http', 'Upload failed (HTTP {status})', { status: r.status }));
          this.toast(msg, "error");
          return;
        }
        this.toast(kazmaT('documents.js.uploaded_processing_started', "Uploaded — processing started"), "success");
        await this.loadDocuments();
        await this.openDocument(j.document_id);
      } catch (e) {
        console.warn("[documents] upload error", e);
        this.toast(
          e && e.message
            ? kazmaT('documents.js.upload_failed_msg', 'Upload failed: {error}', { error: e.message })
            : kazmaT('documents.js.upload_failed_network', 'Upload failed (network)'),
          "error",
        );
      } finally {
        this.uploading = false;
      }
    },

    async openDocument(documentId) {
      this.selected = this.documents.find((d) => d.document_id === documentId) || {
        document_id: documentId,
        title: documentId,
      };
      this.eventsFor = null;
      // Nothing of the previous document stays on screen while this one
      // loads: its libraries' remove buttons and its actions would act on
      // the document just opened.
      this.versions = [];
      this.jobs = [];
      this.artifacts = [];
      this.inLibraries = null;
      this.preview = "";
      this.pageCount = 0;
      this.currentState = "";
      await this.refreshDetail();
      this._startPoll();
    },

    async refreshDetail() {
      if (!this.selected) return;
      try {
        const r = await fetch(`/api/documents/${this.selected.document_id}`);
        const j = await r.json();
        if (!j.ok) {
          this.toast(j.error || kazmaT('documents.js.failed_to_load_document', "Failed to load document"), "error");
          return;
        }
        const doc = j.document;
        this.versions = doc.versions || [];
        this.jobs = doc.jobs || [];
        this.artifacts = doc.artifacts || [];
        this.inLibraries = Array.isArray(doc.libraries) ? doc.libraries : null;
        const head = this.jobs.length ? this.jobs[0] : null;
        this.currentState = head ? (head.needs_reprocessing ? "needs_reprocessing" : head.state) : "";
        if (this.currentState === "ready") {
          await this.loadContent();
        } else {
          this.preview = "";
          this.pageCount = 0;
        }
      } catch (e) {
        this.toast(kazmaT('documents.js.failed_to_load_document', "Failed to load document"), "error");
      }
    },

    async loadContent() {
      try {
        const r = await fetch(`/api/documents/${this.selected.document_id}/content?max_chars=8000`);
        const j = await r.json();
        if (j.ok) {
          this.preview = j.content.text || "";
          this.pageCount = j.content.page_count || 0;
        }
      } catch (e) {
        /* non-fatal */
      }
    },

    _startPoll() {
      this._stopPoll();
      this._poll = setInterval(async () => {
        if (!this.selected) return this._stopPoll();
        const terminal = ["ready", "cancelled", "dead_letter", "rejected", "needs_reprocessing"];
        if (this.currentState && terminal.includes(this.currentState)) {
          return this._stopPoll();
        }
        await this.refreshDetail();
        await this.loadDocuments();
      }, 1500);
    },

    _stopPoll() {
      if (this._poll) {
        clearInterval(this._poll);
        this._poll = null;
      }
    },

    // Alpine runs this when soft navigation leaves the page. There was none:
    // a job's 1.5 s poll kept fetching from every later page until the job
    // finished (audit 2026-10-26 AUD-030).
    destroy() {
      this._stopPoll();
    },

    async showEvents(jobId) {
      if (this.eventsFor === jobId) {
        this.eventsFor = null;
        return;
      }
      try {
        const r = await fetch(`/api/documents/jobs/${jobId}/events`);
        const j = await r.json();
        if (j.ok) {
          this.events = j.events || [];
          this.eventsFor = jobId;
        }
      } catch (e) {
        this.toast(kazmaT('documents.js.failed_to_load_events', "Failed to load events"), "error");
      }
    },

    async cancelJob(jobId) {
      try {
        const r = await fetch(`/api/documents/jobs/${jobId}/cancel`, { method: "POST" });
        const j = await r.json();
        if (j.ok) {
          this.toast(kazmaT('documents.js.cancellation_requested', "Cancellation requested"), "info");
          await this.refreshDetail();
        } else {
          this.toast(j.error || kazmaT('documents.js.cancel_failed', "Cancel failed"), "error");
        }
      } catch (e) {
        this.toast(kazmaT('documents.js.cancel_failed', "Cancel failed"), "error");
      }
    },

    async retryJob(jobId) {
      try {
        const r = await fetch(`/api/documents/jobs/${jobId}/retry`, { method: "POST" });
        const j = await r.json();
        if (j.ok) {
          this.toast(kazmaT('documents.js.retry_enqueued', "Retry enqueued"), "success");
          await this.refreshDetail();
          this._startPoll();
        } else {
          this.toast(j.error || kazmaT('documents.js.retry_failed', "Retry failed"), "error");
        }
      } catch (e) {
        this.toast(kazmaT('documents.js.retry_failed', "Retry failed"), "error");
      }
    },

    rendererReady() {
      const rs = (this.health && this.health.renderers) || [];
      return rs.some((r) => r.readiness === "ready");
    },

    mutatorReady() {
      const ms = (this.health && this.health.mutators) || [];
      return ms.some((m) => m.readiness === "ready");
    },

    // A download link the browser follows itself: the address names the
    // tab's space, which no header can (space_scope.js); unchanged where the
    // page names none.
    artifactUrl(artifactId) {
      const url = `/api/documents/artifacts/${encodeURIComponent(artifactId)}/download`;
      return typeof window.kazmaSpaceUrl === "function" ? window.kazmaSpaceUrl(url) : url;
    },

    _artifactToast(label, data) {
      const id = data && data.artifact_id;
      if (id) {
        this.toast(kazmaT('documents.js.artifact_ready', '{label} — artifact ready', { label: label }), "success");
      } else {
        this.toast(kazmaT('documents.js.op_complete', '{label} complete', { label: label }), "success");
      }
    },

    async convertDoc() {
      if (!this.selected || this.acting) return;
      const fmt = (this.convertFormat || "").trim();
      if (!fmt) {
        this.toast(kazmaT('documents.js.choose_a_target_format', "Choose a target format"), "error");
        return;
      }
      this.acting = true;
      try {
        const r = await fetch(`/api/documents/${this.selected.document_id}/convert`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ target_format: fmt }),
        });
        const j = await r.json();
        if (!r.ok || !j.ok) {
          this.toast(j.error || kazmaT('documents.js.convert_failed', "Convert failed"), "error");
          return;
        }
        this._artifactToast(kazmaT('documents.js.converted_to', 'Converted to {format}', { format: fmt }), j.artifact);
        await this.refreshDetail();
      } catch (e) {
        this.toast(kazmaT('documents.js.convert_failed', "Convert failed"), "error");
      } finally {
        this.acting = false;
      }
    },

    async pdfInfo() {
      if (!this.selected || this.acting) return;
      this.acting = true;
      try {
        const r = await fetch(`/api/documents/${this.selected.document_id}/pdf-info`);
        const j = await r.json();
        if (!r.ok || !j.ok) {
          this.toast(j.error || kazmaT('documents.js.pdf_info_failed', "PDF info failed"), "error");
          return;
        }
        const rep = j.report || {};
        this.preview = JSON.stringify(rep, null, 2);
        this.toast(kazmaT('documents.js.pdf_info_loaded', "PDF info loaded"), "success");
      } catch (e) {
        this.toast(kazmaT('documents.js.pdf_info_failed', "PDF info failed"), "error");
      } finally {
        this.acting = false;
      }
    },

    async splitDoc() {
      if (!this.selected || this.acting) return;
      this.acting = true;
      try {
        const r = await fetch(`/api/documents/${this.selected.document_id}/split`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            start_page: Number(this.splitStart) || 1,
            end_page: Number(this.splitEnd) || 0,
          }),
        });
        const j = await r.json();
        if (!r.ok || !j.ok) {
          this.toast(j.error || kazmaT('documents.js.split_failed', "Split failed"), "error");
          return;
        }
        this._artifactToast(kazmaT('documents.js.split_label', 'Split'), j.artifact);
        await this.refreshDetail();
      } catch (e) {
        this.toast(kazmaT('documents.js.split_failed', "Split failed"), "error");
      } finally {
        this.acting = false;
      }
    },

    async redactDoc() {
      if (!this.selected || this.acting) return;
      const raw = await window.kazmaPrompt({
        title: kazmaT('documents.js.redact_document', "Redact document"),
        message: kazmaT('documents.js.redact_prompt', 'Enter terms to redact (comma-separated). Redaction creates a new immutable artifact. Mixed image/vector PDFs fail closed and are refused.'),
        placeholder: kazmaT('documents.js.redact_ph', 'e.g. account number, SSN'),
      });
      if (raw === null) return;
      const terms = raw
        .split(",")
        .map((t) => t.trim())
        .filter((t) => t.length > 0);
      if (terms.length === 0) {
        this.toast(kazmaT('documents.js.enter_at_least_one_term', "Enter at least one term"), "error");
        return;
      }
      const ok = await window.kazmaConfirm({
        title: kazmaT('documents.js.confirm_redaction', "Confirm redaction"),
        message: window.kazmaCount('documents.js.redact_confirm', terms.length),
        confirmText: kazmaT('documents.redact', "Redact"),
      });
      if (!ok) return;
      this.acting = true;
      try {
        const r = await fetch(`/api/documents/${this.selected.document_id}/redact`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ terms }),
        });
        const j = await r.json();
        if (!r.ok || !j.ok) {
          this.toast(j.error || kazmaT('documents.js.redaction_failed', "Redaction failed"), "error");
          return;
        }
        this._artifactToast(kazmaT('documents.js.redaction_label', 'Redaction'), j.artifact);
        await this.refreshDetail();
      } catch (e) {
        this.toast(kazmaT('documents.js.redaction_failed', "Redaction failed"), "error");
      } finally {
        this.acting = false;
      }
    },

    /* The Knowledge libraries a document can be added to, loaded once. */
    async loadLibraries(force = false) {
      if (this._librariesLoaded && !force) return;
      const data = await window.kazmaGetJson("/api/kb/libraries");
      if (!data || !data.ok) return;
      this.libraries = (data.libraries || []).map((lib) => ({ id: lib.id, name: lib.name || lib.id }));
      this._librariesLoaded = true;
    },

    _tr(key, fallback, vars) {
      let text = typeof window.t === "function" ? window.t(key) : key;
      if (!text || text === key) text = fallback;
      for (const [k, v] of Object.entries(vars || {})) text = text.split("{" + k + "}").join(String(v));
      return text;
    },

    /* Add the selected document to a Knowledge library -- an existing one,
       or a new one named here (the library must exist before a document
       can be indexed into it). */
    async addToLibrary() {
      if (!this.selected || this.acting) return;
      let lib = (this.libraryId || "").trim();
      if (!lib) return;
      this.acting = true;
      try {
        if (lib === "__new__") {
          const name = await window.kazmaPrompt({
            title: this._tr("documents.library_new_title", "New library"),
            message: this._tr("documents.library_new_prompt", "Name of the library to add this document to:"),
            defaultValue: this.selected.title || "",
          });
          if (!name || !name.trim()) return;
          const created = await fetch("/api/kb/libraries", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ id: name.trim(), name: name.trim() }),
          }).then((r) => r.json()).catch(() => ({ ok: false, error: kazmaT('common.request_failed', 'Request failed') }));
          if (!created.ok) {
            this.toast(this._tr("documents.library_failed", "Could not add it to the library: {error}", { error: created.error || "" }), "error");
            return;
          }
          lib = created.library.id;
          await this.loadLibraries(true);
          this.libraryId = lib;
        }
        const r = await fetch(`/api/documents/${this.selected.document_id}/index`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ library_id: lib }),
        });
        const j = await r.json().catch(() => ({ ok: false, error: kazmaT('common.request_failed', 'Request failed') }));
        const shown = (this.libraries.find((l) => l.id === lib) || { name: lib }).name;
        if (j.ok) {
          const n = (j.index && (j.index.chunk_count ?? j.index.chunks)) || 0;
          this.toast(window.kazmaCount("documents.library_added", n, { library: shown }), "success");
          await this.refreshDetail();
        } else {
          this.toast(this._tr("documents.library_failed", "Could not add it to the library: {error}", { error: j.error || "" }), "error");
        }
      } finally {
        this.acting = false;
      }
    },

    /* Take the selected document out of one Knowledge library: its passages
       stop answering from there; the document itself stays. The page could
       add a document to a library and never take it out (2026-09-28). */
    async removeFromLibrary(lib) {
      if (!this.selected || this.acting || !lib || !lib.id) return;
      const title = (this.selected.title || this.selected.document_id || "").toString().slice(0, 80);
      const ok = await window.kazmaConfirm({
        title: this._tr("documents.library_remove_title", "Remove from library?"),
        message: this._tr(
          "documents.library_remove_confirm",
          "Remove “{title}” from “{library}”? Its passages stop answering from that library; the document itself stays here.",
          { title, library: lib.name || lib.id },
        ),
        confirmText: this._tr("documents.library_remove", "Remove"),
        danger: true,
      });
      if (!ok) return;
      this.acting = true;
      try {
        const r = await fetch(`/api/documents/${encodeURIComponent(this.selected.document_id)}/unindex`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ library_id: lib.id }),
        });
        const j = await r.json().catch(() => ({ ok: false, error: kazmaT('common.request_failed', 'Request failed') }));
        if (r.ok && j.ok) {
          this.toast(this._tr("documents.library_removed", "Removed from “{library}”.", { library: lib.name || lib.id }), "success");
        } else {
          this.toast(this._tr("documents.library_remove_failed", "Could not remove it from the library: {error}", { error: j.error || "" }), "error");
        }
      } finally {
        this.acting = false;
      }
      await this.refreshDetail();
    },

    _spaceHere() {
      const id = window.kazmaSpace ? window.kazmaSpace.id : "";
      return (this.spacesHere || []).find((s) => s.id === id) || null;
    },

    /** In the person's own space: the shared spaces their document can go to. */
    shareTargets() {
      const here = this._spaceHere();
      return here && here.personal ? (this.spacesHere || []).filter((s) => !s.personal) : [];
    },

    /** In a shared space: the person's own space, where their document can go back. */
    takeOutTarget() {
      const here = this._spaceHere();
      return here && !here.personal ? (this.spacesHere || []).find((s) => s.personal) || null : null;
    },

    /** The plain shared spaces a file of the person's own space can go to:
     * never one with a project folder (its folder is a repository). */
    fileShareTargets() {
      return this.shareTargets().filter((s) => s.kind !== "host");
    },

    /** In a plain shared space: the person's own space, where a file they
     * shared can go back. */
    fileTakeOutTarget() {
      const here = this._spaceHere();
      const own = here && here.kind !== "host" ? this.takeOutTarget() : null;
      return own && own.kind !== "host" ? own : null;
    },

    /** What is known of a file whose move's answer did not arrive: the list
     * is read again, and says whether the file is still here. */
    async _afterLostAnswer(path) {
      const read = await this.loadFiles();
      if (read && this.files.some((f) => f.path === path)) {
        return kazmaT("documents.files.lost_here", "The answer did not arrive. The file is still in this space; check again in a moment before you try again.");
      }
      if (read && !this.filesCut && this.filesTotal <= this.files.length) {
        return kazmaT("documents.files.lost_gone", "The answer did not arrive. The file is no longer in this space: look for it in the other one.");
      }
      return kazmaT("documents.files.lost_unknown", "The answer did not arrive, and it is not known whether the file moved. Look in both spaces.");
    },

    /** What a space is called to this person: their own space is "My
     * Space", whatever name it was made with (space_scope.js `label`). */
    _spaceLabel(space) {
      if (window.kazmaSpace && typeof window.kazmaSpace.label === "function") {
        return String(window.kazmaSpace.label(space));
      }
      return String((space && space.personal ? kazmaT("spaces.personal", "My Space") : (space && (space.name || space.id))) || "");
    },

    /**
     * Move the person's own file to another of their spaces (Spaces S2-12):
     * into a plain shared space, or a file they shared back out. What it
     * means is said first. The list is read again whatever came back.
     */
    async moveFile(f, toSpace) {
      if (!f || !toSpace || this.acting) return;
      const target = (this.spacesHere || []).find((s) => s.id === toSpace);
      if (!target) return;
      const here = this._spaceHere();
      const takingOut = !!(here && !here.personal);
      const name = this._spaceLabel(target);
      const proceed = await window.kazmaConfirm({
        title: takingOut
          ? kazmaT("documents.files.take_out_title", "Take this file out of {space}?", { space: (here && here.name) || "" })
          : kazmaT("documents.files.share_title", "Share this file with {space}?", { space: name }),
        message: takingOut
          ? kazmaT("documents.files.take_out_confirm", "It goes back to your own space and leaves this one. The shared space keeps a line saying you took it out.")
          : kazmaT("documents.files.share_confirm", "Everyone in that space will see it and can change it, and it leaves your own space. Only you can take it back out, and only while nobody has changed it."),
        confirmText: takingOut ? kazmaT("documents.take_out", "Take out") : kazmaT("documents.share", "Share"),
      });
      if (!proceed || this.acting) return;
      this.acting = true;
      try {
        let r = null;
        let j = null;
        try {
          r = await fetch("/api/space-files/move", {
            method: "POST",
            headers: { "Content-Type": "application/json", Accept: "application/json" },
            body: JSON.stringify({ path: f.path, to_space: toSpace }),
          });
          j = await r.json();
        } catch (e) {
          j = null; // no answer, or one that is none: the list says what is known
        }
        if (!j || typeof j !== "object") {
          this.toast(await this._afterLostAnswer(f.path), "warning");
          return;
        }
        if (r.ok && j.ok) {
          this.toast(takingOut ? kazmaT("documents.files.taken_out_done", "Taken out to your own space.")
            : kazmaT("documents.files.shared_done", "Shared with {space}.", { space: name }), "success");
        } else {
          const code = r.status === 429 ? "busy" : j.code || "failed";
          this.toast(kazmaT("documents.files.err." + code,
            kazmaT("documents.files.err.failed", "The file could not be moved.")), "error");
        }
        await this.loadFiles();
      } finally {
        this.acting = false;
      }
    },

    takenOutText(line) {
      const when = window.KazmaFormat ? window.KazmaFormat.dateTime(line.at) : line.at;
      return kazmaT("documents.taken_out_line", "taken out by {name} on {when}",
        { name: line.by_name || "", when: when });
    },

    /**
     * Move the person's own document to another of their spaces (Spaces
     * S2-12): into a shared space, or out of one back to their own space.
     * What it means is said first.
     */
    async moveDocument(d, toSpace) {
      if (!d || !toSpace || this.acting) return;
      const target = (this.spacesHere || []).find((s) => s.id === toSpace);
      if (!target) return;
      const here = this._spaceHere();
      const takingOut = !!(here && !here.personal);
      const name = this._spaceLabel(target);
      const proceed = await window.kazmaConfirm({
        title: takingOut
          ? kazmaT("documents.take_out_title", "Take this document out of {space}?", { space: (here && here.name) || "" })
          : kazmaT("documents.share_title", "Share this document with {space}?", { space: name }),
        message: takingOut
          ? kazmaT("documents.take_out_confirm", "It goes back to your own space. The shared space keeps a line saying you took it out.")
          : kazmaT("documents.share_confirm", "Everyone in that space will see it and can use it. It leaves your own space."),
        confirmText: takingOut ? kazmaT("documents.take_out", "Take out") : kazmaT("documents.share", "Share"),
      });
      if (!proceed) return;
      this.acting = true;
      try {
        const r = await fetch(`/api/documents/${encodeURIComponent(d.document_id)}/move`, {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify({ to_space: toSpace }),
        });
        const j = await r.json().catch(() => ({}));
        if (!r.ok || !j.ok) {
          this.toast(kazmaT("documents.move_err." + (j.code || "failed"),
            kazmaT("documents.move_err.failed", "The document could not be moved.")), "error");
          return;
        }
        this.toast(takingOut ? kazmaT("documents.taken_out_done", "Taken out to your own space.")
          : kazmaT("documents.shared_done", "Shared with {space}.", { space: name }), "success");
        if (this.selected && this.selected.document_id === d.document_id) this.selected = null;
      } finally {
        this.acting = false;
      }
      await this.loadDocuments();
    },

    /**
     * Soft-delete (archive) a document. Unindexes + tombstones metadata;
     * physical content is reclaimed later by garbage collection.
     */
    async deleteDocument(documentId, title) {
      if (!documentId || this.acting) return;
      const label = (title || documentId).toString().slice(0, 80);
      const question = kazmaT('documents.js.archive_confirm', 'Archive "{label}"?\n\nThe document leaves your library (soft-delete). Any search index entries are removed. Original bytes stay until garbage collection reclaims unreferenced storage — this cannot be undone from the UI.', { label: label });
      let proceed = false;
      try {
        if (typeof window.kazmaConfirm === "function") {
          proceed = !!(await window.kazmaConfirm({
            title: kazmaT('documents.js.delete_archive_document', "Delete / archive document?"),
            message: question,
            confirmText: kazmaT('documents.delete_archive', "Delete / Archive"),
            cancelText: kazmaT('common.cancel', "Cancel"),
            danger: true,
          }));
        } else {
          proceed = await window.confirm(question);
        }
      } catch (e) {
        proceed = await window.confirm(question);
      }
      if (!proceed) return;
      this.acting = true;
      try {
        const r = await fetch(`/api/documents/${encodeURIComponent(documentId)}/delete`, {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify({ reason: "user_requested" }),
        });
        const j = await r.json().catch(() => ({}));
        if (!r.ok || !j.ok) {
          const msg = j.error || j.message || kazmaT('documents.js.delete_failed_http', 'Delete failed (HTTP {status})', { status: r.status });
          this.toast(msg, "error");
          console.warn("[documents] delete failed", r.status, j);
          return;
        }
        this.toast(kazmaT('documents.js.document_archived_soft_deleted', "Document archived (soft-deleted)"), "success");
        // Optimistically drop from the local list so the UI updates even if
        // a follow-up list call races.
        this.documents = (this.documents || []).filter(
          (d) => d.document_id !== documentId,
        );
        if (this.selected && this.selected.document_id === documentId) {
          this.selected = null;
          this.versions = [];
          this.jobs = [];
          this.artifacts = [];
          this.inLibraries = null;
          this.preview = "";
          this.pageCount = 0;
          this.currentState = "";
          this._stopPoll();
        }
        await this.loadDocuments();
        await this.loadOps();
      } catch (e) {
        this.toast(kazmaT('documents.js.delete_failed_network', "Delete failed (network)"), "error");
        console.warn("[documents] delete error", e);
      } finally {
        this.acting = false;
      }
    },
  };
}

if (typeof window !== "undefined") {
  window.documentsPage = documentsPage;
}
