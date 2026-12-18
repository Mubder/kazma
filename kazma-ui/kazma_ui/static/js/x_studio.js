/* X Studio — compose / schedule / drafts. Mutating calls send X-Requested-With. */

function xStudioPage() {
  return {
    status: { can_post: false, handle: '', caps: {} },
    controls: null,
    savedSubjectPauses: [],
    controlsBusy: false,
    controlsError: '',
    text: '',
    when: '',
    replyToId: '',
    composeMode: 'reply',
    quoteOf: '',
    mediaIds: '',
    uploadImage: '',
    uploadAlt: '',
    uploadBusy: false,
    uploadMessage: '',
    _uploadVersion: 0,
    lastPostId: '',
    proposalId: '',
    _draftText: '',
    _intentKey: '',
    _intentSignature: '',
    preview: { chars: 0, max_chars: 280, allow: true, mentions: [], hashtags: [], cashtags: [], reason: '' },
    queue: [],
    queueCount: 0,
    queueNext: '',
    queueBusy: '',
    includeFinished: false,
    drafts: [],
    draftsNext: '',
    draftQuery: '',
    showDismissed: false,
    draftBusy: '',
    audit: [],
    week: [],
    busy: false,
    draftBrief: '',
    draftCount: 1,
    generateBusy: false,
    generateError: '',
    generatedModels: [],
    generatedReferences: [],
    draftSubject: '',
    defaultLibrary: '',
    sourceLibrary: '',
    sourcePage: null,
    sourceBusy: false,
    sourceError: '',
    sourceSequence: 0,
    selectedPassages: [],
    editorialNotes: [],
    chosenNotes: [],
    qualification: null,
    postCounts: null,
    postCountsBusy: false,
    postCountsError: '',
    qualificationBusy: false,
    qualificationError: '',
    operations: [],
    operationsNext: '',
    operationQuery: '',
    selectedOperation: null,
    operationError: '',
    checkBusy: '',
    deleteBusy: '',
    threadSegments: ['', ''],
    numbering: document.documentElement.lang === 'ar' ? 'arabic' : 'latin',
    splitBusy: false,
    splitError: '',
    threads: [],
    threadsNext: '',
    threadBusy: false,
    threadError: '',
    _threadIntent: '',
    _threadSignature: '',
    health: null,
    healthBusy: false,
    healthError: '',

    _previewTimer: null,
    _composerTimer: null,
    _composerLoaded: false,
    _composerSaving: false,
    _composerSaved: '',
    _composerRevision: 0,
    _composerConflict: false,
    _composerRun: null,
    // Date fields the browser shows half filled: their value reads as empty.
    _unreadable: {},
    composerError: '',
    composerSavedAt: null,
    _unloadHandler: null,
    _destroyed: false,
    _previewSequence: 0,
    _loadSequence: {},
    loadStates: {},

    tab: 'today',
    tabs: ['today', 'conversations', 'studio', 'calendar', 'datasets', 'insights', 'activity'],
    calendarZone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    campaign: null,
    campaignReport: {},
    campaignBusy: false,
    campaignError: '',
    briefing: null,
    conversations: [],
    conversationsNext: '',
    reading: '',
    conversationQuery: '',
    conversationState: '',
    conversationSide: '',
    conversationMood: '',
    convLoading: false,
    convBusy: '',
    subjectCards: [],
    subjectsError: '',
    // Set by a read that succeeded: an empty list before it says nothing.
    subjectsLoaded: false,
    // The poller now makes two read calls every cycle, so reads drown the
    // posts in a card titled "Posted". Default to the writes.
    auditWritesOnly: true,

    get auditRows() {
      if (!this.auditWritesOnly) return this.audit;
      const writes = ['post', 'reply', 'delete', 'policy_hold', 'owner_override'];
      return (this.audit || []).filter(function (e) {
        return writes.indexOf((e && e.action) || '') !== -1;
      });
    },

    t(key) { return (window.t && window.t(key)) || key; },

    get activeTab() { return this.tab === 'threads' ? 'studio' : this.tab; },

    requestedPanel(name) {
      if (name === 'agent') return 'datasets';
      if (name === 'inbox') return 'conversations';
      return name === 'threads' || this.tabs.includes(name) ? name : '';
    },

    selectTab(name) {
      name = this.requestedPanel(name);
      if (!name) return;
      this.tab = name;
      const url = new URL(window.location.href); url.searchParams.set('tab', name);
      window.history.replaceState(window.history.state, '', url);
      // Not awaited: each loader catches its own failure and shows it on its panel.
      if (name === 'today' || name === 'insights') void this.loadBriefing();
      if (name === 'insights') { void this.loadHealth(); void this.loadQualification(); }
      if (name === 'calendar') void this.loadQueue();
      if (name === 'activity') { void this.loadOperations(); void this.loadAudit(); }
      if (name === 'threads') void this.loadThreads();
      if (name === 'conversations') {
        void this.loadConversations();
        void this.loadSubjects();
      }
    },

    tabsKeydown(event) {
      const names = this.tabs;
      const index = names.indexOf(this.activeTab);
      const direction = document.documentElement.dir === 'rtl' ? -1 : 1;
      const step = event.key === 'ArrowRight' ? direction : (event.key === 'ArrowLeft' ? -direction : 0);
      const next = event.key === 'Home' ? 0 : (event.key === 'End' ? names.length - 1 : (index + step + names.length) % names.length);
      if (!step && event.key !== 'Home' && event.key !== 'End') return;
      event.preventDefault();
      this.selectTab(names[next]);
      document.getElementById('xs-tab-' + names[next]).focus();
    },

    async readPostCounts() {
      const account = this.status.verified_account_id;
      if (!account || this.postCountsBusy) return;
      this.postCountsBusy = true;
      this.postCountsError = '';
      try {
        const message = [this.accountLabel(),account,this.t('x_studio.counts_hint')].join('\n');
        if (!await window.kazmaConfirm({title:this.t('x_studio.counts_fetch'),message})) return;
        this.postCounts = null;
        const current = () => !this._destroyed && account === this.status.verified_account_id;
        if (!current()) throw Error(this.t('x_studio.verify_account'));
        const resp = await this._mutating('POST', '/api/x/post-metrics', {expected_account_id:account});
        const data = await resp.json();
        if (!current() || data.code === 'account_changed') throw Error(this.t('x_studio.verify_account'));
        if (data.code === 'denied') throw Error(this.t('x_studio.counts_denied'));
        if (!resp.ok || data.ok !== true || data.account !== account || !Array.isArray(data.rows)) {
          throw Error(this.t('x_studio.counts_unavailable'));
        }
        this.postCounts = data;
      } catch (error) {
        this.postCountsError = ['verify_account','counts_denied'].map(key => this.t('x_studio.' + key))
          .includes(error.message) ? error.message : this.t('x_studio.counts_unavailable');
      } finally { this.postCountsBusy = false; }
    },

    loadBriefing() {
      return this._readSection('briefing', '/api/x/briefing', '', data => {
        if (!data.briefing || !Array.isArray(data.briefing.gaps) || !Array.isArray(data.briefing.next_due)) {
          throw new Error(this.t('common.request_failed'));
        }
        return data.briefing;
      });
    },

    reviewInbox() {
      this.conversationState = 'awaiting_approval';
      this.conversationQuery = this.conversationSide = this.conversationMood = '';
      this.selectTab('conversations');
    },

    openActivity() {
      this.operationQuery = '';
      this.selectTab('activity');
      this.$nextTick(() => document.getElementById('xs-operation-search')?.focus());
    },

    openCalendar() {
      this.selectTab('calendar');
      this.$nextTick(() => document.getElementById('xs-show-finished')?.focus());
    },

    async loadHealth() {
      if (this.healthBusy) return;
      this.healthBusy = true;
      try {
        const response = await fetch('/api/x/health', { credentials: 'same-origin' });
        const data = await response.json();
        if (!response.ok || !data.ok) throw new Error(data.error || this.t('x_studio.load_failed'));
        this.health = data;
        this.healthError = '';
      } catch (error) { this.healthError = String(error.message || error); }
      finally { this.healthBusy = false; }
    },

    entitlementWord(status) {
      if (status === 'allowed') return this.t('x_studio.health_allowed');
      if (status === '403') return this.t('x_studio.health_forbidden');
      if (status === '429') return this.t('x_studio.health_rate_limited');
      if (status === 'error') return this.t('x_studio.health_probe_error');
      return this.t('x_studio.health_not_run');
    },

    streamWord(status) {
      if (status === 'connected') return this.t('x_studio.health_stream_connected');
      if (status === 'not_entitled') return this.t('x_studio.health_stream_not_entitled');
      return this.t('x_studio.health_stream_off');
    },

    usageWord(usage) {
      if (!usage || usage.entitled == null) return this.t('x_studio.health_absent');
      if (usage.entitled === false) return this.t('x_studio.health_usage_not_entitled');
      const used = usage.project_usage;
      const cap = usage.project_cap;
      if (used == null && cap == null) return this.t('x_studio.health_allowed');
      if (cap == null) return String(used);
      if (used == null) return String(cap);
      return String(used) + ' / ' + String(cap);
    },

    async probeEntitlements() {
      if (this.healthBusy) return;
      this.healthBusy = true;
      let posted = false;
      try {
        const response = await fetch('/api/x/entitlements', {
          method: 'POST', credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
          body: '{}',
        });
        const data = await response.json();
        if (!response.ok || !data.ok) throw new Error(window.kazmaErrorText(data, this.t('x_studio.load_failed')));
        this.healthError = '';
        posted = true;
      } catch (error) { this.healthError = String(error.message || error); }
      finally { this.healthBusy = false; }
      if (posted) await this.loadHealth();
    },

    async loadThreads(more) {
      const url = '/api/x/threads' + (more && this.threadsNext ? '?cursor=' + encodeURIComponent(this.threadsNext) : '');
      const data = await this._readSection('threads', url, 'threads', null, !!more);
      if (data) this.threadsNext = data.next_cursor || '';
    },

    moveThreadSegment(index, direction) {
      const destination = index + direction;
      if (this.threadBusy || destination < 0 || destination >= this.threadSegments.length) return;
      const copy = this.threadSegments.slice();
      [copy[index], copy[destination]] = [copy[destination], copy[index]];
      this.threadSegments = copy;
      this.queueComposerSave();
    },

    async splitThread() {
      if (this.threadBusy || this.splitBusy || !this.text.trim()) return;
      this.splitBusy = true;
      this.splitError = '';
      const signature = this._composerSignature();
      const numbering = this.numbering;
      try {
        if (this.threadSegments.some(segment => segment.trim())) {
          const replace = await window.kazmaConfirm({
            title: this.t('x_studio.split'), message: this.t('x_studio.replace_segments'),
            confirmText: this.t('x_studio.split')
          });
          if (!replace) return;
        }
        const resp = await this._mutating('POST', '/api/x/preview', {text: this.text, split_numbering: numbering});
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok || !data.ok || !Array.isArray(data.segments)) {
          const keys = {too_short: 'x_studio.split_short', too_many: 'x_studio.split_many',
            unbreakable: 'x_studio.split_long', invalid_text: 'x_studio.split_long'};
          this.splitError = this.t(keys[data.code] || 'common.request_failed');
          return;
        }
        if (this._destroyed || signature !== this._composerSignature() || numbering !== this.numbering) {
          this.splitError = this.t('x_studio.review_changed');
          return;
        }
        this.threadSegments = data.segments;
        this.queueComposerSave();
        this.selectTab('threads');
      } catch (error) {
        this.splitError = String(error.message || this.t('common.request_failed'));
      } finally { this.splitBusy = false; }
    },

    async stageThread() {
      if (this.threadBusy) return;
      this.threadBusy = true;
      const segments = this.threadSegments.slice();
      const signature = JSON.stringify(segments);
      if (signature !== this._threadSignature) {
        this._threadSignature = signature;
        this._threadIntent = window.kazmaRandomId ? window.kazmaRandomId() : crypto.randomUUID();
      }
      try {
        const response = await fetch('/api/x/threads', {
          method: 'POST', credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
          body: JSON.stringify({ segments, intent_key: this._threadIntent }),
        });
        const data = await response.json();
        if (!response.ok || !data.ok) throw new Error(data.error || this.t('x_studio.load_failed'));
        if (signature === JSON.stringify(this.threadSegments)) this.threadSegments = ['', ''];
        this.queueComposerSave();
        this._threadIntent = ''; this._threadSignature = '';
        await this.loadThreads();
      } catch (error) { this.threadError = String(error.message || error); }
      finally { this.threadBusy = false; }
    },

    async threadAction(thread, action) {
      if (this.threadBusy) return;
      this.threadBusy = true;
      const frozen = JSON.parse(JSON.stringify(thread));
      try {
        if (action !== 'review' && !await window.kazmaConfirm({
          title: this.t(action === 'publish' ? 'x_studio.thread_publish' : 'x_studio.thread_cancel'),
          message: [this.t('x_studio.posting_as') + ' ' + frozen.account_id, this.audienceNotice(),
            ...frozen.segments.map(segment => (segment.index + 1) + '. ' + segment.text + '\n' +
              this.t('x_studio.status_' + segment.state))].join('\n\n'),
          confirmText: this.t(action === 'publish' ? 'x_studio.thread_publish' : 'x_studio.thread_cancel'),
        })) return;
        const response = await fetch('/api/x/threads/' + encodeURIComponent(frozen.id) + '/' + action, {
          method: 'POST', credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
          body: JSON.stringify({ expected_revision: frozen.revision, approval_token: frozen.approval_token }),
        });
        const data = await response.json();
        if (!response.ok || !data.ok) throw new Error(data.error || this.t('x_studio.load_failed'));
        await this.loadThreads();
      } catch (error) { this.threadError = String(error.message || error); }
      finally { this.threadBusy = false; }
    },

    reloadSection(section) {
      if (section === 'briefing') return this.loadBriefing();
      const actions = { status: 'loadStatus', queue: 'loadQueue', drafts: 'loadDrafts', audit: 'loadAudit', conversations: 'loadConversations', preview: 'refreshPreview', operations: 'loadOperations', threads: 'loadThreads' };
      if (actions[section]) return this[actions[section]]();
    },

    async loadConversations(opts) {
      const poll = !!(opts && opts.poll);
      this.convLoading = true;
      try {
        if (poll) {
          const resp = await this._mutating('POST', '/api/x/reply/poll', {});
          const pdata = await resp.json().catch(function () { return {}; });
          if (!resp.ok || pdata.ok === false) {
            window.showToast(pdata.error || this.t('x_studio.poll_failed'), 'error');
          } else if (pdata.message) {
            window.showToast(pdata.message, 'success');
          }
        }
        const more = !!(opts && opts.more);
        const url = '/api/x/reply/conversations?limit=30&query=' + encodeURIComponent(this.conversationQuery) + '&state=' + encodeURIComponent(this.conversationState) + '&side=' + encodeURIComponent(this.conversationSide) + '&mood=' + encodeURIComponent(this.conversationMood) + (more && this.conversationsNext ? '&cursor=' + encodeURIComponent(this.conversationsNext) : '');
        const data = await this._readSection('conversations', url, 'rows', null, more);
        if (data) {
          this.conversationsNext = data.next_cursor || '';
          this.reading = data.reading || '';
        }
      } catch (e) {
        if (poll) window.showToast(String(e.message || e), 'error');
        this.conversations = this.conversations || [];
      } finally {
        this.convLoading = false;
      }
    },

    async loadSubjects() {
      try {
        const response = await fetch('/api/x/reply', { credentials: 'same-origin' });
        const data = await response.json();
        if (!response.ok || !data.ok || !Array.isArray(data.subjects)) {
          throw new Error(data.error || this.t('common.request_failed'));
        }
        this.subjectCards = data.subjects;
        this.editorialNotes = data.editorial?.notes || [];
        this.defaultLibrary = data.use_knowledge ? data.knowledge_library || '' : '';
        this.subjectsError = '';
        this.subjectsLoaded = true;
      } catch (error) {
        this.editorialNotes = [];
        this.subjectsLoaded = false;
        this.subjectsError = String(error.message || error);
      }
    },

    async handleCase(row, resolve) {
      if (this.convBusy) return;
      this.convBusy = row.summon_id;
      const body = { summon_id: row.summon_id, approval_token: row.approval_token, resolve, note: '' };
      try {
        if (resolve) {
          const note = await window.kazmaPrompt({
            title: this.t('x_studio.resolve'), message: this.t('x_studio.private_note'),
            confirmText: this.t('x_studio.resolve')
          });
          if (!note || !note.trim()) return;
          body.note = note.trim();
        }
        const resp = await this._mutating('POST', '/api/x/reply/handoff', body);
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok || data.ok !== true) {
          window.showToast(this.t(resp.status === 409 ? 'x_studio.case_changed' : 'common.request_failed'), 'error');
        }
        await this.loadConversations();
      } catch (error) {
        window.showToast(String(error.message || this.t('common.request_failed')), 'error');
      } finally { this.convBusy = ''; }
    },

    // Older mentions were left unread, so approvals wait: read them now.
    async readTheRest() {
      if (this.convLoading) return;
      this.convLoading = true;
      try {
        const resp = await this._mutating('POST', '/api/x/reply/read-rest', {});
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok || data.ok !== true) window.showToast(data.error || this.t('x_studio.poll_failed'), 'error');
        else if (!data.done) window.showToast(this.t('x_studio.read_rest_left'), 'warning');
      } catch (error) {
        window.showToast(String(error.message || this.t('x_studio.poll_failed')), 'error');
      }
      await this.loadConversations();
    },

    optOutLifted(row) {
      const found = row.opt_out || {};
      return found.state !== 'lifted' ? '' : this.t('x_studio.opt_out_lifted').replace('{who}', found.actor || '?')
        .replace('{when}', this.convWhen(found.at)).replace('{why}', this.t('x_studio.opt_out_why_' + found.why));
    },

    // A person asked for replies to stop. Only someone who looked at their
    // words lets them be answered again; nothing is sent by this.
    async liftOptOut(row) {
      const found = row.opt_out || {};
      const why = row.liftWhy || '';
      if (this.convBusy || !why || found.state !== 'asked') return;
      this.convBusy = row.summon_id;
      try {
        const words = found.words || this.t('x_studio.opt_out_words_gone');
        const ok = await window.kazmaConfirm({
          title: this.t('x_studio.opt_out_confirm').replace('{who}', found.person || '?'),
          message: [this.convWhen(found.said_at) + '\n' + (window.KazmaBidi ? window.KazmaBidi.markHidden(words)[0] : words),
            this.t('x_studio.opt_out_warning'), this.t('x_studio.opt_out_why_' + why)].join('\n\n'),
          confirmText: this.t('x_studio.opt_out_lift'), danger: true,
        });
        if (!ok || !window.kazmaInstallSettings()) return;  // an administrator's call
        const resp = await this._mutating('POST', '/api/x/reply/opt-out/lift',
          { summon_id: row.summon_id, seen_at: found.at, why });
        const data = await resp.json().catch(() => ({}));
        const done = resp.ok && data.ok === true;
        window.showToast(this.t(done ? 'x_studio.opt_out_done'
          : (resp.status === 409 ? 'x_studio.opt_out_changed' : 'common.request_failed')), done ? 'success' : 'error');
        await this.loadConversations();
      } catch (error) {
        window.showToast(String(error.message || this.t('common.request_failed')), 'error');
      } finally { this.convBusy = ''; }
    },

    async convAction(kind, row) {
      const id = row && row.summon_id;
      if (!id || this.convBusy) return;
      this.convBusy = id;
      const revision = row.approval_token || '';
      const remoteDelete = kind === 'delete' && !!row.tweet_id;
      const issue = kind === 'deny' ? row.issue || '' : '';
      try {
      if (kind === 'approve' || kind === 'deny' || kind === 'delete') {
        if (kind === 'delete' && !row.can_archive) return;
        const ok = await window.kazmaConfirm({
          title: kind === 'approve' ? this.t('x_studio.confirm_post_reply')
            : (kind === 'delete'
              ? (remoteDelete ? this.t('x_studio.confirm_delete_on_x') : this.t('x_studio.confirm_remove_log'))
              : this.t('x_studio.confirm_discard')),
          message: kind === 'approve' ? [this._reviewMessage({text: row.reply || '', reply_to_id: row.reply_to_id || id,
            expected_account_id: this.status.verified_account_id || '—'}), this._notice(row)].filter(Boolean).join('\n') : kind === 'delete'
            ? [row.reply || row.reason || id, remoteDelete ? this.t('x_studio.removes_tweet') + ' ' + row.tweet_id : '',
               this.t('x_studio.archive_hint')].filter(Boolean).join('\n\n')
            : [row.reply || row.reason || id, issue ? this.t('x_studio.issue_' + issue) : ''].filter(Boolean).join('\n\n'),
          confirmText: kind === 'approve' ? this.t('common.approve') : (kind === 'delete'
            ? this.t(remoteDelete ? 'x_studio.delete_archive' : 'x_studio.archive') : this.t('common.deny')),
          danger: kind !== 'approve',
        });
        if (!ok) return;
      }
        const resp = await this._mutating('POST', '/api/x/reply/' + kind,
          { summon_id: id, approval_token: revision, ...(issue ? {issue} : {}) });
        const data = await resp.json().catch(function () { return {}; });
        if (resp.ok && data.ok === true) {
          const msg = kind === 'approve' && data.url
            ? this.t('x_studio.posted_url').replace('{url}', data.url)
            : (kind === 'delete' ? this.t(remoteDelete ? 'x_studio.reply_deleted' : 'x_studio.archived')
              : (kind === 'deny' ? this.t('x_studio.denied') : (data.action === 'awaiting_approval' ? this.t('x_studio.redrafted') : (data.reason || this.t('x_studio.done')))));
          window.showToast(msg, data.action === 'failed' ? 'error' : 'success');
          if (kind === 'approve') this._sayNotice(data);
        } else {
          window.showToast(data.error || data.reason || this.t('common.request_failed'), 'error');
        }
        await this.loadConversations();
      } catch (e) {
        window.showToast(String(e.message || e), 'error');
      } finally {
        this.convBusy = '';
      }
    },

    async loadHistory(row) {
      row.historyOpen = !row.historyOpen;
      if (!row.historyOpen || row.historyLoading) return;
      row.historyLoading = true;
      row.historyError = '';
      try {
        const response = await fetch('/api/x/reply/history/' + encodeURIComponent(row.summon_id), { credentials: 'same-origin' });
        const data = await response.json();
        if (!response.ok || data.ok !== true || !Array.isArray(data.rows)) throw new Error(data.error || this.t('common.request_failed'));
        row.history = data.rows;
      } catch (error) {
        row.historyError = String(error.message || error);
      } finally {
        row.historyLoading = false;
      }
    },

    convWhen(epoch) {
      if (!epoch) return '';
      try {
        return window.KazmaFormat ? window.KazmaFormat.dateTime(Number(epoch)) : new Date(Number(epoch) * 1000).toISOString();
      } catch (e) {
        return '';
      }
    },

    displayBody(raw) {
      const bidi = window.KazmaBidi;
      if (bidi && bidi.extractPostBody) return bidi.extractPostBody(raw) || '';
      return String(raw || '').replace(/\s+/g, ' ').trim();
    },
    displayKicker(raw) {
      const bidi = window.KazmaBidi;
      if (bidi && bidi.displayKicker) return bidi.displayKicker(raw) || '';
      return '';
    },
    textDir(raw) {
      const bidi = window.KazmaBidi;
      if (bidi && bidi.textDir) return bidi.textDir(raw);
      const s = String(raw || '');
      if (/[\u0600-\u06FF]/.test(s)) return 'rtl';
      if (!s.trim()) {
        return (document.documentElement.getAttribute('dir') || 'ltr').toLowerCase();
      }
      return 'ltr';
    },

    stampAr(el, raw) {
      if (!el) return;
      const dir = this.textDir(raw);
      const rtl = dir === 'rtl';
      el.setAttribute('dir', dir);
      el.classList.toggle('is-ar', rtl);
      if (rtl) {
        el.style.direction = 'rtl';
        el.style.textAlign = 'right';
        el.style.unicodeBidi = 'isolate';
        el.style.fontFamily = 'var(--font-arabic)';
      } else {
        el.style.direction = '';
        el.style.textAlign = '';
        el.style.unicodeBidi = '';
        el.style.fontFamily = '';
      }
    },

    async init() {
      const requestedTab = this.$el?.dataset?.tab ?? new URL(window.location.href).searchParams.get('tab');
      this.tab = this.requestedPanel(requestedTab) || 'today';
      // Not awaited: the briefing shows its own failure on its panel.
      if (this.tab === 'today' || this.tab === 'insights') void this.loadBriefing();
      this.when = this._defaultWhen();
      this._unloadHandler = (event) => {
        if (this._composerLoaded && !this.composerIsSaved()) {
          event.preventDefault(); event.returnValue = '';
        }
      };
      window.addEventListener('beforeunload', this._unloadHandler);
      await Promise.all([this.loadStatus(), this.loadQueue(), this.loadDrafts(), this.loadAudit(), this.loadComposer(), this.loadQualification(), this.loadOperations(), this.loadHealth()]);
      // Soft navigation may already have removed this Alpine scope.
      if (this._destroyed) return;
      if (this.$watch) {
        this.$watch('when', () => this.queueComposerSave());
        this.$watch('replyToId', () => { this.queueComposerSave(); this.onInput(); });
        this.$watch('composeMode', () => this.onInput());
        this.$watch('quoteOf', () => this.queueComposerSave());
        this.$watch('mediaIds', () => this.queueComposerSave());
        this.$watch('threadSegments', () => this.queueComposerSave());
        this.$watch('campaign', () => this.queueComposerSave());
      }
      this.onInput();
      if (this.tab === 'threads') await this.loadThreads();
      if (this.tab === 'conversations') {
        await this.loadConversations();
        await this.loadSubjects();
      }
    },

    destroy() {
      this._destroyed = true;
      clearTimeout(this._composerTimer);
      clearTimeout(this._previewTimer);
      // Leaving by a sidebar link cancels the waiting autosave, so save now: the
      // document stays and the request completes. The next visit waits for it.
      window.kazmaXComposerLeaving = Promise.all([window.kazmaXComposerLeaving, this.saveComposer()]);
      if (this._unloadHandler) window.removeEventListener('beforeunload', this._unloadHandler);
    },

    _composerPayload() {
        return { text: this.text || '', reply_to_id: this.replyToId || '', when: this.when || '',
          proposal_id: this.proposalId || '', draft_text: this._draftText || '', thread_segments: this.threadSegments.slice(),
          compose_mode: this.composeMode === 'quote' ? 'quote' : 'reply', quote_of: this.quoteOf || '',
          media_ids: this._mediaList(), campaign: this.campaign };
    },
    _composerSignature() { return JSON.stringify(this._composerPayload()); },

    // An emptied date and a half-filled one both read as ''. Only the first is
    // the person's choice, so the second is remembered and left out of the save.
    noteUnreadable(el) {
      const field = el.dataset?.draftField;
      if (!field || !!this._unreadable[field] === el.validity.badInput) return;
      this._unreadable[field] = el.validity.badInput;
      this.queueComposerSave();
    },

    campaignDateRefused(field, value) {
      return !!this._unreadable[field] || !/^(\d{4}-\d\d-\d\d(T\d\d:\d\d)?)?$/.test(value || '');
    },

    // The draft as the account can keep it. A field it would refuse stays at its
    // last saved value and is named in `left`, and everything else is saved.
    _composerKept() {
      const content = this._composerPayload();
      const saved = this._composerSaved ? JSON.parse(this._composerSaved) : {};
      const left = [];
      const leave = (box, field, value, name) => { box[field] = value; left.push(name); };
      for (const [field, name] of [['reply_to_id', 'reply_to'], ['quote_of', 'quote_of']]) {
        if (content[field].length > 200) leave(content, field, saved[field] || '', this.t('x_studio.' + name));
      }
      if (content.media_ids.length > 4) leave(content, 'media_ids', saved.media_ids || [], this.t('x_studio.media_ids'));
      if (this._unreadable.when) leave(content, 'when', saved.when || '', this.t('x_studio.when'));
      if (!content.campaign) return { content, left };
      const plan = content.campaign = { ...content.campaign };
      const last = saved.campaign?.id === plan.id ? saved.campaign : { slots: [] };
      const name = (...parts) => [this.t('x_studio.campaign_title'), ...parts].join(' · ');
      if (this.campaignRateRefused()) leave(plan, 'unit_cents', last.unit_cents ?? null, name(this.t('x_studio.campaign_unit')));
      if (this.campaignDateRefused(plan.id, plan.day)) leave(plan, 'day', last.day || '', name(this.t('x_studio.campaign_day')));
      plan.slots = plan.slots.map((slot, index) => {
        if (!this.campaignDateRefused(slot.id, slot.when)) return slot;
        const kept = { ...slot };
        leave(kept, 'when', last.slots.find(old => old.id === slot.id)?.when || '',
          name(this.t('x_studio.new_post') + ' ' + (index + 1), this.t('x_studio.when')));
        return kept;
      });
      return { content, left };
    },

    composerIsSaved() {
      return this._composerSignature() === this._composerSaved && !this._composerKept().left.length;
    },

    // Studio's one line about the draft. It says saved only when all of it is.
    composerNotice() {
      if (!this._composerLoaded) return { says: '' };
      const { content, left } = this._composerKept();
      if (this.composerError) return this.composerIsSaved() ? { says: '' } : { says: this.t('x_studio.composer_not_saved'), problem: true };
      if (JSON.stringify(content) !== this._composerSaved) return { says: this.t('common.saving') };
      if (left.length) {
        const fields = left.join(document.documentElement.lang === 'ar' ? '، ' : ', ');
        return { says: this.t('x_studio.composer_left_out').replace('{fields}', fields), problem: true };
      }
      return { says: this.composerSavedAt ? this.t('x_studio.composer_saved') : '' };
    },

    async loadComposer() {
      const before = this._composerSignature();
      clearTimeout(this._composerTimer);
      try {
        // Never read the draft back while this visit, or the one just left, is
        // still saving it: the answer would be the older text.
        await (this._composerSaving ? this._composerRun : window.kazmaXComposerLeaving);
        const response = await fetch('/api/x/composer', { credentials: 'same-origin' });
        const data = await response.json();
        if (!response.ok || !data.ok) throw new Error(data.error || this.t('common.request_failed'));
        if (before !== this._composerSignature()) throw new Error(this.t('x_studio.composer_load_changed'));
        const saved = data.content || {};
        this.text = saved.text || '';
        this.replyToId = saved.reply_to_id || '';
        this.composeMode = saved.compose_mode === 'quote' ? 'quote' : 'reply';
        this.quoteOf = saved.quote_of || '';
        this.mediaIds = Array.isArray(saved.media_ids) ? saved.media_ids.join(', ') : '';
        this.when = saved.when || this._defaultWhen();
        this.proposalId = saved.proposal_id || '';
        this._draftText = saved.draft_text || '';
        this.threadSegments = saved.thread_segments || ['', ''];
        this.campaign = saved.campaign || null;
        this.campaignReport = data.campaign_report || {};
        this._composerRevision = data.revision;
        this._composerSaved = this._composerSignature();
        this._composerLoaded = true;
        this._composerConflict = false;
        this.composerError = '';
        this.composerSavedAt = data.updated_at;
        this._unreadable = {};
        this.$nextTick?.(() => this.$root.querySelectorAll('[data-draft-field]').forEach(el => this.noteUnreadable(el)));
      } catch (error) { this.composerError = String(error.message || error); }
    },

    // After a refused save the next edit tries again. A draft changed in
    // another tab waits for the person to reload it.
    queueComposerSave() {
      if (!this._composerLoaded || this._composerConflict) return;
      clearTimeout(this._composerTimer);
      this._composerTimer = setTimeout(() => this.saveComposer(), 600);
    },

    // One save at a time: a call during a save gets the save under way.
    saveComposer() {
      clearTimeout(this._composerTimer);
      if (!this._composerSaving) this._composerRun = this._saveComposer();
      return this._composerRun;
    },

    async _saveComposer() {
      if (!this._composerLoaded || this._composerConflict) return;
      const { content } = this._composerKept();
      const signature = JSON.stringify(content);
      if (signature === this._composerSaved) { this.composerError = ''; return; }
      this._composerSaving = true;
      try {
        const payload = Object.assign({ expected_revision: this._composerRevision }, content);
        const response = await this._mutating('PUT', '/api/x/composer', payload);
        const data = await response.json().catch(() => ({}));
        this._composerConflict = response.status === 409;
        if (!response.ok || !data.ok) throw new Error(data.error || this.t('common.request_failed'));
        this._composerRevision = data.revision;
        this._composerSaved = signature;
        this.composerSavedAt = data.updated_at;
        this.composerError = '';
      } catch (error) {
        this.composerError = String(error.message || error);
        // The page that would have shown it is gone.
        if (this._destroyed) window.showToast(this.t('x_studio.composer_not_saved'), 'error');
        return;
      } finally { this._composerSaving = false; }
      // Typed while this save was under way.
      if (JSON.stringify(this._composerKept().content) === this._composerSaved) return;
      if (this._destroyed) return this._saveComposer();
      this.queueComposerSave();
    },

    _defaultWhen() {
      const d = new Date(Date.now() + 60 * 60 * 1000);
      d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
      return d.toISOString().slice(0, 16);
    },

    _mutating(method, url, body) {
      return fetch(url, {
        method: method,
        credentials: 'same-origin',
        headers: {
          'Content-Type': 'application/json',
          'X-Requested-With': 'XMLHttpRequest',
        },
        body: body ? JSON.stringify(body) : undefined,
      });
    },

    async loadOperations(more) {
      const url = '/api/x/operations?query=' + encodeURIComponent(this.operationQuery) + (more && this.operationsNext ? '&cursor=' + encodeURIComponent(this.operationsNext) : '');
      const data = await this._readSection('operations', url, 'operations', null, !!more);
      if (data) this.operationsNext = data.next_cursor || '';
    },

    // Checking a timeline only offers a candidate. Linking it rechecks X.
    async checkOnX(operation, candidate = '') {
      if (this.checkBusy) return;
      this.checkBusy = operation.id;
      this.operationError = '';
      const body = { expected_version: operation.version };
      try {
        if (candidate) {
          if (candidate !== operation.candidateId) return;
          const title = this.t('x_studio.link_match');
          const message = [operation.text, operation.account_id, 'https://x.com/i/web/status/' + candidate,
            this.t('x_studio.link_explain')].join('\n\n');
          if (!await window.kazmaConfirm({ title, message, confirmText: title }) || this._destroyed) return;
          body.candidate_id = candidate;
        }
        operation.candidateId = '';
        const resp = await this._mutating('POST', '/api/x/operations/' + encodeURIComponent(operation.id) + '/check',
                                          body);
        const data = await resp.json().catch(() => ({}));
        if (resp.ok && data.ok && data.code === 'review_match') {
          operation.candidateId = data.candidate_id;
        } else if (resp.ok && data.ok) {
          window.showToast(this.t('x_studio.check_done'), 'success');
          await this.loadOperations();
        } else if (data.code === 'inconclusive') {
          this.operationError = this.t('x_studio.no_match');
        } else {
          this.operationError = data.error || this.t('common.request_failed');
        }
      } catch (e) {
        this.operationError = String(e.message || e);
      } finally { this.checkBusy = ''; }
    },

    async inspectOperation(operation) {
      this.selectedOperation = null;
      this.operationError = '';
      try {
        const response = await fetch('/api/x/operations/' + encodeURIComponent(operation.id), { credentials: 'same-origin' });
        const data = await response.json();
        if (!response.ok || !data.ok) throw new Error(data.error || this.t('common.request_failed'));
        this.selectedOperation = data;
      } catch (error) { this.operationError = String(error.message || error); }
    },

    async loadQualification() {
      try {
        const response = await fetch('/api/x/reply/qualification', { credentials: 'same-origin' });
        const data = await response.json();
        if (!response.ok || !data.ok) throw new Error(data.error || this.t('common.request_failed'));
        this.qualification = data;
        this.qualificationError = '';
      } catch (error) { this.qualification = null; this.qualificationError = String(error.message || error); }
    },

    async uploadQualification(event) {
      const file = event.target.files && event.target.files[0];
      if (!file || this.qualificationBusy) return;
      this.qualificationBusy = true;
      try {
        if (file.size > 2000000) throw new Error(this.t('x_studio.qualification_too_large'));
        const report = JSON.parse(await file.text());
        const response = await this._mutating('PUT', '/api/x/reply/qualification', { report: report });
        const data = await response.json();
        if (!response.ok || !data.ok) throw new Error(data.error || this.t('common.request_failed'));
        await this.loadQualification();
      } catch (error) { this.qualificationError = String(error.message || error); }
      finally { this.qualificationBusy = false; event.target.value = ''; }
    },

    async resumePublishing() {
      if (this.busy) return;
      this.busy = true;
      try {
        const accepted = await window.kazmaConfirm({ title: this.t('x_studio.resume_publishing'),
          message: this.t('x_studio.restore_pause'), confirmText: this.t('common.confirm') });
        if (!accepted) return;
        if (typeof kazmaInstallSettings === 'function' && !kazmaInstallSettings()) return;
        const response = await this._mutating('POST', '/api/x/resume', {});
        const data = await response.json();
        if (!response.ok || !data.ok) throw new Error(data.error || this.t('common.request_failed'));
        await this.loadStatus();
      } catch (error) { window.showToast(String(error.message || error), 'error'); }
      finally { this.busy = false; }
    },

    get draftLibraries() {
      if (!this.draftSubject) return this.defaultLibrary ? [this.defaultLibrary] : [];
      const card = this.subjectCards.find(s => s.id === this.draftSubject && s.allow_draft);
      return card?.libraries || [];
    },

    async readSourcePage(library, offset = 0) {
      const seq = ++this.sourceSequence;
      this.sourceLibrary = library;
      this.sourcePage = null;
      this.sourceError = '';
      this.sourceBusy = false;
      if (!library || !this.draftLibraries.includes(library)) return;
      this.sourceBusy = true;
      try {
        const params = new URLSearchParams({library, offset, subject_id:this.draftSubject});
        const response = await fetch('/api/x/source-passages?' + params, {credentials:'same-origin',cache:'no-store'});
        const data = await response.json();
        if (seq !== this.sourceSequence || this._destroyed) return;
        if (!response.ok || !data.ok || !Array.isArray(data.passages)) throw new Error();
        this.sourcePage = data;
      } catch (_) {
        if (seq === this.sourceSequence) this.sourceError = this.t('x_studio.source_error');
      } finally {
        if (seq === this.sourceSequence) this.sourceBusy = false;
      }
    },

    passagePayload() {
      return this.selectedPassages.map(({library, chunk, digest, publication_date}) =>
        ({library, chunk, digest, publication_date: publication_date || ''}));
    },

    selectedNotes() {
      // A chosen note no longer offered is left out (generateDrafts compares the counts).
      return this.chosenNotes.flatMap(digest => {
        const note = this.editorialNotes.find(n => n.digest === digest);
        return note ? [note] : [];
      });
    },

    async generateDrafts() {
      const brief = (this.draftBrief || '').trim();
      if (!brief || this.generateBusy) return;
      this.generateBusy = true;
      this.generateError = '';
      try {
        const request = {brief, count:Number(this.draftCount) || 1, subject_id:this.draftSubject, passages:this.passagePayload()};
        if (request.passages.length || this.chosenNotes.length) {
          const notes = this.selectedNotes();
          if (notes.length !== this.chosenNotes.length) {
            throw new Error(this.subjectsLoaded ? this.t('x_studio.editorial_changed') : this.subjectsError);
          }
          const chosen = JSON.stringify(this.chosenNotes);
          if (notes.length) request.editorial = notes.map(({id,digest}) => ({id,digest}));
          if (this.selectedPassages.some(p => !this.draftLibraries.includes(p.library) || (!p.published_at && !p.publication_date))) {
            throw new Error(this.t('x_studio.source_error'));
          }
          const message = [this.t('x_studio.share_passages'), ...this.selectedPassages.map(p =>
            [p.title, p.library, p.publication_date || this.fmtWhen(p.published_at * 1000)].join(' · ')),
            ...(notes.length ? [this.t('x_studio.note_review'), ...notes.map(n =>
              [this.t('x_studio.note_' + n.kind),n.title,n.day,n.through,n.text].join(' · '))] : [])].join('\n');
          if (!await window.kazmaConfirm({title:this.t('x_studio.generate'), message, confirmText:this.t('x_studio.generate')})) return;
          if (this._destroyed || brief !== this.draftBrief.trim() || this.draftSubject !== request.subject_id ||
              chosen !== JSON.stringify(this.chosenNotes) || notes.length !== this.selectedNotes().length ||
              Number(this.draftCount) !== request.count || JSON.stringify(request.passages) !== JSON.stringify(this.passagePayload())) {
            throw new Error(this.t('x_studio.review_changed'));
          }
        }
        const response = await this._mutating('POST', '/api/x/generate', request);
        const data = await response.json();
        if (!response.ok || !data || data.ok !== true) throw new Error((data && data.error) || this.t('common.request_failed'));
        this.generatedModels = data.models || [];
        this.generatedReferences = data.references || [];
        await this.loadDrafts();
        window.showToast(this.t('x_studio.generated_review'), 'success');
      } catch (error) {
        this.generateError = String(error.message || error);
      } finally {
        this.generateBusy = false;
      }
    },

    parseTweetId(raw) {
      const s = String(raw || '').trim();
      const match = s.match(/^https?:\/\/(?:(?:www|mobile)\.)?(?:x|twitter)\.com\/(?:[\w]{1,15}|i\/web)\/status(?:es)?\/(\d{1,20})(?:[/?#].*)?$/i);
      return match ? match[1] : s;
    },

    mediaAllowed() {
      return !!(this.health && this.health.capabilities && this.health.capabilities.media === 'allowed');
    },

    chooseImage(file) {
      const version = ++this._uploadVersion;
      this.uploadImage = this.uploadAlt = this.uploadMessage = '';
      if (!file) return;
      if (!['image/png', 'image/jpeg'].includes(file.type) || !file.size || file.size > 4194304) {
        this.uploadMessage = this.t('x_studio.image_format');
        return;
      }
      const reader = new FileReader();
      reader.onload = () => {
        if (version === this._uploadVersion && !this._destroyed) this.uploadImage = reader.result;
      };
      reader.onerror = () => {
        if (version === this._uploadVersion) this.uploadMessage = this.t('x_studio.image_format');
      };
      reader.readAsDataURL(file);
    },

    attachReceipt(row) {
      const ids = this._mediaList();
      if (row.state !== 'ready' || !/^\d{1,20}$/.test(row.media_id) ||
          row.expires_at * 1000 <= Date.now() + 60000 || ids.length >= 4 || ids.includes(row.media_id)) return;
      this.mediaIds = [...ids, row.media_id].join(', ');
    },

    async sendImage() {
      const account = this.status.verified_account_id;
      const image = this.uploadImage;
      const alt = this.uploadAlt.trim();
      if (this.busy || this.uploadBusy || !this.status.can_post || !account || !image || !alt ||
          alt.length > 1000 || this._mediaList().length >= 4) return;
      this.uploadBusy = true;
      this.uploadMessage = '';
      const before = this._composerSignature();
      const unchanged = () => !this._destroyed && this.status.verified_account_id === account &&
        this.uploadImage === image && this.uploadAlt.trim() === alt && before === this._composerSignature();
      try {
        const title = this.t('x_studio.upload_image');
        const confirmed = await window.kazmaConfirm({ title, confirmText: title,
          message: [this.t('x_studio.transfer_note'), this.accountLabel() + ' (' + account + ')', alt].join('\n') });
        if (!confirmed) return;
        if (!unchanged()) { this.uploadMessage = this.t('x_studio.review_changed'); return; }
        const response = await this._mutating('POST', '/api/x/media', {
          expected_account_id: account, encoded: image.split(',')[1], alt_text: alt
        });
        const data = await response.json();
        if (!response.ok || !data.ok) {
          const messages = {account_changed: 'review_changed', invalid_image: 'image_format', not_sent: 'upload_refused',
            rejected: 'upload_refused', not_uploaded: 'upload_not_sent', description_unknown: 'description_unknown'};
          this.uploadMessage = this.t('x_studio.' + (messages[data.code] || 'upload_unknown'));
          return;
        }
        await this.loadHealth();
        if (!unchanged()) { this.uploadMessage = this.t('x_studio.upload_unattached'); return; }
        this.attachReceipt({...data, state:'ready'});
        this.uploadImage = this.uploadAlt = '';
        this.$refs.imageFile.value = '';
        this.uploadMessage = this.t('x_studio.upload_done');
      } catch (error) {
        this.uploadMessage = this.t('x_studio.upload_unknown');
      } finally { this.uploadBusy = false; }
    },

    _mediaList() {
      return String(this.mediaIds || '').split(/[\s,]+/).filter(Boolean);
    },

    accountLabel() {
      if (this.status.verified_username) return '@' + this.status.verified_username;
      return this.status.verified_account_id ? 'X' : (this.status.handle || 'X');
    },

    // What the server says of a draft's sources, in the page's language.
    _notice(data) {
      const words = (data && data.notice) || {};
      return words[document.documentElement.lang === 'ar' ? 'ar' : 'en'] || '';
    },

    _sayNotice(data) {
      const said = this._notice(data);
      if (said) window.showToast(said, 'warning', 8000);
    },

    audienceNotice() {
      const scope = ['protected', 'public'].includes(this.status.audience) ? this.status.audience : 'unknown';
      return this.t('x_studio.audience_' + scope);
    },

    _reviewMessage(payload) {
      const label = payload.kind === 'repost' ? 'x_studio.repost_target' : payload.quote_tweet_id ? 'x_studio.compose_quote'
        : payload.reply_to_id ? 'x_studio.compose_reply' : 'x_studio.new_post';
      const target = payload.quote_tweet_id || payload.reply_to_id;
      const lines = [this.t(label) + (target ? ' · ' + target : ''),
        this.t('x_studio.posting_as') + ' ' + this.accountLabel() + ' (' + payload.expected_account_id + ')'];
      lines.push(this.audienceNotice());
      if (payload.media_ids) lines.push(this.t('x_studio.media_ids') + ' · ' + payload.media_ids.join(', '));
      if (payload.when) lines.push(this.fmtWhen(payload.when), payload.when);
      if (payload.proposal_id && this._notice(this.preview)) lines.push(this._notice(this.preview));
      const [body, marks] = window.KazmaBidi ? window.KazmaBidi.markHidden(payload.text) : [payload.text, 0];
      if (marks) lines.push(this.t('x_studio.hidden_marks'));
      return body + '\n\n' + lines.join('\n');
    },

    _reviewProblem() {
      if (!this.status.can_post || !this.status.verified_account_id) return 'x_studio.verify_account';
      const quote = this.composeMode === 'quote';
      const target = this.parseTweetId(quote ? this.quoteOf : this.replyToId);
      if ((quote || target) && !/^\d{1,20}$/.test(target)) return 'x_studio.invalid_target';
      const media = this._mediaList();
      if (media.length && (!this.mediaAllowed() || media.length > 4 || media.some(id => !/^\d{1,20}$/.test(id)))) {
        return 'x_studio.invalid_media';
      }
      return '';
    },

    async _confirmPublication(payload) {
      const issue = this._reviewProblem();
      if (issue) {
        window.showToast(this.t(issue), 'error');
        return false;
      }
      const verb = this.t(payload.when ? 'x_studio.schedule' : 'x_studio.post_now');
      const accepted = await window.kazmaConfirm({
        title: verb, message: this._reviewMessage(payload), confirmText: verb
      });
      if (!accepted) return false;
      if (this._samePost(payload)) return true;
      window.showToast(this.t('x_studio.review_changed'), 'error');
      return false;
    },

    _samePost(payload) {
      if (this._reviewProblem() || this._destroyed) return false;
      if (payload.when && this.when !== this.toLocalInput(payload.when)) return false;
      const now = this._payload();
      return payload.text === now.text
        && payload.expected_account_id === now.expected_account_id
        && payload.expected_audience === now.expected_audience
        && payload.reply_to_id === now.reply_to_id
        && (payload.quote_tweet_id || '') === (now.quote_tweet_id || '')
        && JSON.stringify(payload.media_ids || []) === JSON.stringify(now.media_ids || [])
        && (payload.proposal_id || '') === (now.proposal_id || '');
    },

    onInput() {
      this.queueComposerSave();
      if (this.proposalId && this._draftText && (this.text || '') !== this._draftText) {
        this.proposalId = '';
        this._draftText = '';
      }
      this._previewSequence += 1;
      this.preview = Object.assign({}, this.preview, { allow: false, notice: null });
      clearTimeout(this._previewTimer);
      this._previewTimer = setTimeout(() => this.refreshPreview(), 250);
    },

    async refreshPreview() {
      const sequence = this._previewSequence;
      this.loadStates.preview = { loading: true, error: '', at: (this.loadStates.preview || {}).at || '' };
      try {
        const resp = await fetch('/api/x/preview', {
          method: 'POST',
          credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            text: this.text || '',
            reply_to_id: this.composeMode === 'quote' ? '' : this.parseTweetId(this.replyToId),
            proposal_id: this.proposalId || '',
          }),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok || !data || data.ok !== true) throw new Error(data.error || this.t('common.request_failed'));
        if (sequence !== this._previewSequence) return;
        this.preview = data;
        this.loadStates.preview = { loading: false, error: '', at: Date.now() };
      } catch (error) {
        if (sequence === this._previewSequence) this.loadStates.preview = { loading: false, error: String(error.message || error), at: (this.loadStates.preview || {}).at || '' };
      }
    },

    async _readSection(name, url, field, transform, append) {
      const sequence = (this._loadSequence[name] || 0) + 1;
      this._loadSequence[name] = sequence;
      this.loadStates[name] = { loading: true, error: '', at: (this.loadStates[name] || {}).at || '' };
      try {
        const response = await fetch(url, { credentials: 'same-origin' });
        const data = await response.json();
        if (!response.ok || !data || data.ok !== true || (field && !Array.isArray(data[field]))) throw new Error(data.error || this.t('common.request_failed'));
        if (sequence !== this._loadSequence[name]) return null;
        const value = transform ? transform(data) : data[field];
        this[name] = append ? this[name].concat(value) : value;
        this.loadStates[name] = { loading: false, error: '', at: Date.now() };
        return data;
      } catch (error) {
        if (sequence === this._loadSequence[name]) this.loadStates[name] = { loading: false, error: String(error.message || error), at: (this.loadStates[name] || {}).at || '' };
        return null;
      }
    },

    // The status the page renders always has its shape: an error answer (a
    // store behind the route failing) kept the last one -- it used to become
    // the status, and the quota pill threw on every render (2026-09-27).
    async stageStatement() {
      const policy = this.status.governance;
      if (!policy?.statement || policy.statement_account !== this.status.verified_account_id ||
          !this._composerLoaded || this.composerError || this.busy || this.uploadBusy) return;
      const revision = policy.revision;
      const text = policy.statement;
      const before = this._composerSignature();
      const accepted = await window.kazmaConfirm({
        title: this.t('x_studio.stage_statement'),
        message: this.t('x_studio.statement_replace') + '\n\n' + text,
        confirmText: this.t('x_studio.stage_statement')
      });
      if (!accepted || this._destroyed) return;
      if (this.status.governance?.revision !== revision || this.status.verified_account_id !== policy.statement_account ||
          before !== this._composerSignature() || this.busy || this.uploadBusy) {
        window.showToast(this.t('x_studio.review_changed'), 'error');
        return;
      }
      this.selectTab('studio');
      this.useDraft({ text });
      this.$nextTick(() => document.getElementById('xs-text')?.focus());
    },

    editControls() {
      const policy = this.status.governance;
      if (!policy) return;
      void this.loadSubjects();  // it shows its own failure (subjectsError)
      this.savedSubjectPauses = [...(policy.paused_subjects || [])];
      this.controls = { ...policy,
        history_days: policy.history_days || 0,
        statement: policy.statement_account === this.status.verified_account_id ? policy.statement || '' : '',
        daily_at: policy.daily_account === this.status.verified_account_id ? policy.daily_at || '' : '',
        paused_subjects: [...(policy.paused_subjects || [])],
        permission: !!policy.permission_account && policy.permission_account === this.status.verified_account_id,
        disclosure: !!policy.disclosure_confirmed && policy.permission_account === this.status.verified_account_id,
        account: this.status.verified_account_id || '',
        start: policy.blackout_start ? this.toLocalInput(policy.blackout_start * 1000) : '',
        end: policy.blackout_end ? this.toLocalInput(policy.blackout_end * 1000) : '' };
      this.controlsError = '';
    },

    async saveControls(emergency = false) {
      if (this.controlsBusy || !this.status.governance) return;
      if (typeof kazmaInstallSettings === 'function' && !kazmaInstallSettings()) return;
      const source = emergency ? { ...this.status.governance, pause_all: true } : this.controls;
      if (!source) return;
      const { revision, review_before, start, end, permission_account, permission_at,
        disclosure_confirmed, permission, disclosure, account, ...controls } = source;
      const body = { expected_revision: revision, controls };
      this.controlsBusy = true;
      this.controlsError = '';
      try {
        if (!emergency) {
          if (permission && (!disclosure || !account || this.status.verified_account_id !== account)) {
            this.controlsError = this.t('x_studio.permission_incomplete');
            return;
          }
          body.permission_account = permission ? account : '';
          body.disclosure_confirmed = !!disclosure;
          controls.statement = controls.statement.trim();
          controls.statement_account = controls.statement ? account : '';
          controls.daily_account = controls.daily_at ? account : '';
          controls.blackout_start = start ? Date.parse(this._scheduleInstant(start)) / 1000 : 0;
          controls.blackout_end = end ? Date.parse(this._scheduleInstant(end)) / 1000 : 0;
          if (controls.history_days !== (this.status.governance.history_days || 0)) {
            const days = controls.history_days;
            if (days && !await window.kazmaConfirm({
              title:this.t('x_studio.history_confirm'), danger:true,
              message:[this.t('x_studio.history_days'),String(days),this.t('x_studio.history_notice')].join('\n')
            })) return;
            if (this._destroyed || this.controls?.history_days !== days) return;
            body.confirm_history_days = days;
          }
          const ok = await window.kazmaConfirm({
            title: this.t('x_studio.controls'), message: [this.t('x_studio.controls_confirm'),
              this.t('x_studio.history_days') + ' · ' + (controls.history_days || this.t('x_studio.history_keep')),
              this.t('x_studio.' + controls.level), this.t('x_studio.subject_pauses') + ' · ' +
              (controls.paused_subjects.join(', ') || '—'), controls.statement_account, controls.statement,
              controls.daily_at ? [this.t('x_studio.daily_hint'), account, controls.zone, controls.daily_at].join(' · ') : ''].join('\n'),
            confirmText: this.t('x_studio.apply_controls')
          });
          if (!ok || this._destroyed || this.controls?.history_days !== controls.history_days) return;
        }
        const response = await this._mutating('PUT', '/api/x/governance', body);
        const data = await response.json().catch(() => ({}));
        if (!response.ok || data.ok !== true) {
          const key = response.status === 409 ? 'x_studio.controls_conflict'
            : response.status === 422 ? 'x_studio.controls_invalid' : 'common.request_failed';
          this.controlsError = this.t(key);
          if (response.status === 409) await this.loadStatus();
          return;
        }
        this.status.governance = data.governance;
        this.status.can_post = false;
        this.controls = null;
        window.showToast(this.t('x_studio.controls_saved'), 'success');
        await this.loadStatus();
      } catch (e) {
        this.controlsError = String(e.message || this.t('common.request_failed'));
      } finally { this.controlsBusy = false; }
    },

    async loadStatus() {
      await this._readSection('status', '/api/x/status', '', function (data) {
        const caps = (data.caps && typeof data.caps === 'object') ? data.caps : {};
        return Object.assign({ can_post: false, handle: '' }, data, { caps: caps });
      });
    },

    campaignSlot() {
      return {id: window.kazmaRandomId(), text: '', when: ''};
    },

    startCampaign() {
      if (this.campaign || !this.status.verified_account_id || !this._composerLoaded || this.composerError) return;
      this.campaignError = '';
      this.campaignReport = {};
      this.campaign = {id: window.kazmaRandomId(), account: this.status.verified_account_id,
        zone: this.calendarZone, objective: '', occasion: '', day: '', unit_cents: null, slots: [this.campaignSlot()]};
    },

    async closeCampaign() {
      const signature = this._composerSignature();
      if (!this.campaign || this.campaignBusy || !await window.kazmaConfirm({
        title: this.t('x_studio.campaign_close'), message: this.t('x_studio.campaign_close_hint'),
        confirmText: this.t('x_studio.campaign_close')})) return;
      if (signature !== this._composerSignature() || this.campaignBusy || this._destroyed) return;
      this.campaign = null;
      this.campaignReport = {};
      this.campaignError = '';
      await this.saveComposer();
    },

    validCampaignRate() {
      const cents = this.campaign?.unit_cents;
      return Number.isSafeInteger(cents) && cents >= 0 && cents <= 100000000;
    },

    // No rate (null) is a choice. '' is text the browser cannot read as a number.
    campaignRateRefused() { return !!this.campaign && this.campaign.unit_cents !== null && !this.validCampaignRate(); },

    readCampaignRate(el) {
      this.campaign.unit_cents = el.validity.badInput ? '' : (el.value === '' ? null : Number(el.value));
    },

    campaignCost() {
      if (!this.validCampaignRate()) return this.t('x_studio.campaign_unpriced');
      const cents = this.campaign.unit_cents;
      return 'USD ' + (cents * this.campaign.slots.length / 100).toFixed(2);
    },

    async refreshCampaign() {
      if (!this.campaign || !this._composerLoaded) return;
      const revision = this._composerRevision;
      const id = this.campaign.id;
      try {
        const response = await fetch('/api/x/composer', {credentials:'same-origin', cache:'no-store'});
        const data = await response.json();
        if (!this.campaign || id !== this.campaign.id || revision !== this._composerRevision) return;
        if (!response.ok || !data.ok || data.revision !== revision || data.content?.campaign?.id !== id) {
          throw new Error(this.t('x_studio.campaign_reload'));
        }
        this.campaignReport = data.campaign_report || {};
        this.campaignError = '';
      } catch (error) { this.campaignError = this.t('x_studio.campaign_reload'); }
    },

    async bookCampaignSlot(slot) {
      const plan = this.campaign;
      if (!plan || this.campaignBusy || this.campaignReport[slot.id] || this._composerSaving || this.composerError) return;
      this.campaignBusy = true;
      this.campaignError = '';
      try {
        const ready = () => this.status.can_post && this.status.verified_account_id === plan.account &&
          this.calendarZone === plan.zone && !this._destroyed && !this.composerError && !this._composerSaving;
        if (!ready() || !plan.day || !plan.objective.trim() || !plan.occasion.trim() || !slot.text.trim() || !slot.when) {
          throw new Error(this.t('x_studio.campaign_required'));
        }
        await this.saveComposer();
        const signature = this._composerSignature();
        if (!ready() || !this.composerIsSaved() || this.campaign !== plan) throw new Error(this.t('x_studio.review_changed'));
        const review = {id:plan.id, slot:slot.id, revision:this._composerRevision, confirmed:true};
        const payload = {campaign:review, text:slot.text.trim(), expected_account_id:plan.account,
          expected_audience:this.status.audience || 'unknown', when:this._scheduleInstant(slot.when),
          idempotency_key:'campaign:' + plan.id + ':' + slot.id};
        const detail = [this.t('x_studio.campaign_confirm'), plan.occasion, plan.day, plan.zone,
          plan.objective, this.campaignCost(), this._reviewMessage(payload)].join('\n');
        if (!await window.kazmaConfirm({title:this.t('x_studio.schedule'), message:detail,
              confirmText:this.t('x_studio.campaign_book')})) return;
        if (!ready() || this._composerSignature() !== signature || this._composerRevision !== review.revision ||
            this.campaignReport[slot.id] || payload.expected_audience !== (this.status.audience || 'unknown')) {
          throw new Error(this.t('x_studio.review_changed'));
        }
        const response = await this._mutating('POST', '/api/scheduled/x', payload);
        const data = await response.json();
        if (!response.ok || !data.ok || !data.scheduled) throw new Error(data.error || this.t('x_studio.campaign_reload'));
        await this.loadQueue();
        if (!this.campaignReport[slot.id]) this.campaignError = this.t('x_studio.campaign_reload');
      } catch (error) {
        await this.refreshCampaign();
        this.campaignError = error.message || this.t('x_studio.campaign_reload');
      } finally { this.campaignBusy = false; }
    },

    async loadQueue(more) {
      const url = '/api/x/queue?include_finished=' + this.includeFinished + (more && this.queueNext ? '&cursor=' + encodeURIComponent(this.queueNext) : '');
      const data = await this._readSection('queue', url, 'items', (data) => data.items.map((item) => {
        const when = new Date(item.due_at * 1000).toISOString();
        return Object.assign({}, item, { summary: item.text, when: when, editWhen: this.toLocalInput(when) });
      }), !!more);
      if (data) {
        this.queueCount = data.count;
        this.queueNext = data.next_cursor || '';
        this._buildWeek();
        if (!more && this.campaign && !this._composerSaving && this._composerSaved === this._composerSignature()) {
          await this.refreshCampaign();
        }
      }
    },

    async loadDrafts(more) {
      const url = '/api/x/drafts?dismissed=' + this.showDismissed + '&query=' + encodeURIComponent(this.draftQuery) + (more && this.draftsNext ? '&cursor=' + encodeURIComponent(this.draftsNext) : '');
      const data = await this._readSection('drafts', url, 'drafts', null, !!more);
      if (data) this.draftsNext = data.next_cursor || '';
    },

    // Dismiss retires an unused draft (it stops being offered here and to
    // the agent's list_proposals); Restore brings a dismissed one back. The
    // server never touches a posted or scheduled draft, so "changed: 0" is
    // reported as-is rather than as success.
    async setDraftDismissed(d, dismissed) {
      const id = d && d.id;
      if (!id || this.draftBusy) return;
      this.draftBusy = id;
      try {
        const resp = await this._mutating('POST', '/api/x/drafts/discard', { id: id, restore: !dismissed });
        const data = await resp.json().catch(function () { return {}; });
        if (resp.ok && data.ok !== false && data.changed) {
          window.showToast(this.t(dismissed ? 'x_studio.draft_dismissed' : 'x_studio.draft_restored'), 'success');
          if (dismissed && this.proposalId === id) {
            // The composer must not stay bound to a draft that can no longer be published.
            this.proposalId = '';
            this._draftText = '';
            this.queueComposerSave();
          }
        } else {
          window.showToast(data.error || this.t('x_studio.draft_unchanged'), 'error');
        }
      } catch (e) {
        window.showToast(String(e.message || e), 'error');
      } finally {
        this.draftBusy = '';
      }
      await this.loadDrafts();
    },

    async loadAudit() {
      await this._readSection('audit', '/api/x/audit?limit=20', 'entries');
    },

    _localKey(d) {
      const y = d.getFullYear();
      const m = String(d.getMonth() + 1).padStart(2, '0');
      const day = String(d.getDate()).padStart(2, '0');
      return y + '-' + m + '-' + day;
    },

    _buildWeek() {
      const days = [];
      const now = new Date();
      now.setHours(0, 0, 0, 0);
      const locale = document.documentElement.lang || 'en';
      const counts = {};
      this.queue.forEach((item) => {
        const parsed = item.when ? new Date(item.when) : null;
        if (!parsed || Number.isNaN(parsed.getTime())) return;
        const key = this._localKey(parsed);
        counts[key] = (counts[key] || 0) + 1;
      });
      for (let i = 0; i < 7; i++) {
        const d = new Date(now);
        d.setDate(now.getDate() + i);
        const key = this._localKey(d);
        days.push({
          key: key,
          label: window.KazmaFormat ? window.KazmaFormat.dateTime(d, { weekday: 'short' }) : key,
          count: counts[key] || 0,
        });
      }
      this.week = days;
    },

    _scheduleInstant(raw) {
      const parsed = new Date(raw);
      if (!Number.isFinite(parsed.getTime()) || this.toLocalInput(parsed.toISOString()) !== String(raw).slice(0, 16)) {
        throw new Error(this.t('x_studio.time_gap'));
      }
      // Local datetime controls have no offset selector. Refuse both folds
      // instead of silently choosing the browser's preferred occurrence.
      for (const minutes of [-120, -90, -60, -30, 30, 60, 90, 120]) {
        const alternative = new Date(parsed.getTime() + minutes * 60000);
        if (this.toLocalInput(alternative.toISOString()) === String(raw).slice(0, 16)) throw new Error(this.t('x_studio.time_fold'));
      }
      return parsed.toISOString();
    },

    toLocalInput(iso) {
      if (!iso) return '';
      const d = new Date(iso);
      if (Number.isNaN(d.getTime())) return '';
      const shifted = new Date(d.getTime() - d.getTimezoneOffset() * 60000);
      return shifted.toISOString().slice(0, 16);
    },

    /* Through KazmaFormat, with the zone named (Scheduled audit SCH-S12):
     * the browser's own locale rules gave Arabic-Indic digits in some
     * engines, and the time named no zone. */
    fmtWhen(iso) {
      if (!iso) return '';
      const fmt = window.KazmaFormat;
      if (!fmt) return iso;
      return fmt.dateTime(iso, {
        month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', timeZoneName: 'short',
      }) || iso;
    },

    auditText(entry) {
      if (!entry) return '';
      // Falling back to the ACTION NAME was why the list read
      // "read_mentions / read_mentions / verify_credentials" with the same
      // word repeated on the line below it. A row with no text is a call,
      // not a post; say what it did instead of echoing its own label.
      if (entry.text) return entry.text;
      if (entry.error_detail) return entry.error_detail;
      return this.auditLabel(entry);
    },

    auditLabel(entry) {
      const a = (entry && entry.action) || '';
      const map = {
        read_mentions: 'checked mentions',
        read_tweet: 'fetched a post',
        verify_credentials: 'checked the connection',
        tier_probe: 'probed the API tier',
        post: 'posted',
        reply: 'replied',
        delete: 'deleted a post',
      };
      return map[a] || a.replace(/_/g, ' ');
    },

    // The line under each row said `action + tweet_id` and nothing else --
    // no time, no status, on a field literally called "when". The audit
    // store has had ts, status, http_status and duration_ms all along.
    auditWhen(entry) {
      if (!entry) return '';
      const bits = [];
      if (entry.ts) {
        try {
          bits.push(window.KazmaFormat ? window.KazmaFormat.dateTime(entry.ts) : String(entry.ts));
        } catch (_e) { bits.push(String(entry.ts)); }
      }
      if (entry.action === 'policy_hold') {
        bits.push(this.t('x_studio.policy_hold'));
      } else if (entry.owner_override) {
        // A reply the owner's override released without a release evaluation.
        bits.push(this.t('x_studio.owner_override'));
      } else if (entry.status && entry.status !== 'success') {
        bits.push(String(entry.status).toUpperCase());
      }
      if (entry.http_status && Number(entry.http_status) >= 400) {
        bits.push('HTTP ' + entry.http_status);
      }
      if (entry.duration_ms) bits.push(Math.round(entry.duration_ms) + 'ms');
      if (entry.tweet_id) bits.push(entry.tweet_id);
      return bits.join(' · ');
    },

    auditFailed(entry) {
      if (!entry) return false;
      return (entry.status && entry.status !== 'success')
        || (entry.http_status && Number(entry.http_status) >= 400);
    },

    useDraft(d) {
      this.clearThread();
      this.mediaIds = '';
      this.text = (d && d.text) || '';
      this.proposalId = (d && (d.id || d.proposal_id)) || '';
      this._draftText = this.text;
      this.onInput();
    },

    clearThread() {
      this.composeMode = 'reply';
      this.quoteOf = '';
      this.replyToId = '';
    },

    continueThread() {
      if (this.lastPostId) this.replyTo({ tweet_id: this.lastPostId });
    },

    replyTo(entry) {
      this.clearThread();
      this.replyToId = this.parseTweetId((entry && entry.tweet_id) || '');
    },

    _payload() {
      const quoteMode = this.composeMode === 'quote';
      const body = {
        expected_account_id: this.status.verified_account_id,
        expected_audience: this.status.audience || 'unknown',
        text: (this.text || '').trim(),
        reply_to_id: quoteMode ? '' : this.parseTweetId(this.replyToId),
        quote_tweet_id: quoteMode ? this.parseTweetId(this.quoteOf) : '',
      };
      if (this.mediaAllowed()) {
        const media = this._mediaList();
        if (media.length) body.media_ids = media;
      }
      if (this.proposalId) body.proposal_id = this.proposalId;
      const signature = JSON.stringify(body);
      if (!this._intentKey || this._intentSignature !== signature) {
        this._intentSignature = signature;
        this._intentKey = window.kazmaRandomId ? window.kazmaRandomId() : crypto.randomUUID();
      }
      body.idempotency_key = this._intentKey;
      return body;
    },

    _resetComposer() {
      this.text = '';
      this.proposalId = '';
      this._draftText = '';
      this._intentKey = '';
      this._intentSignature = '';
      this.clearThread();
      this.mediaIds = '';
      this.when = this._defaultWhen();
      this.onInput();
    },

    async postNow() {
      if (this.busy || this.uploadBusy) return;
      const payload = this._payload();
      const body = (this.text || '').trim();
      if (!body) {
        window.showToast(this.t('x_studio.text_required'), 'error');
        return;
      }
      this.busy = true;
      try {
        if (!await this._confirmPublication(payload)) return;
        const resp = await this._mutating('POST', '/api/x/post', payload);
        const data = await resp.json().catch(() => ({}));
        // Nothing was sent: the next click is a new request, not this answer again.
        if (data.retry_allowed === true) this._intentKey = '';
        if (resp.ok && data.ok === true && data.posted === true) {
          window.showToast(this.t('x_studio.posted'), 'success');
          this._sayNotice(data);
          if (this._samePost(payload)) {
            this.lastPostId = String(data.tweet_id || '');
            this._resetComposer();
          }
          await Promise.all([this.loadStatus(), this.loadAudit(), this.loadDrafts()]);
        } else {
          window.showToast(data.error || data.reason || this.t('x_studio.post_failed'), 'error');
        }
      } catch (e) {
        window.showToast(this.t('x_studio.post_failed') + ': ' + e.message, 'error');
      } finally {
        this.busy = false;
      }
    },

    async schedule() {
      if (this.busy || this.uploadBusy) return;
      if (this.composeMode === 'quote') {
        window.showToast(this.t('x_studio.quote_posts_now'), 'error');
        return;
      }
      const body = (this.text || '').trim();
      if (!body) {
        window.showToast(this.t('x_studio.text_required'), 'error');
        return;
      }
      if (!(this.when || '').trim()) {
        window.showToast(this.t('x_studio.timing_required'), 'error');
        return;
      }
      this.busy = true;
      try {
        const whenIso = this._scheduleInstant(this.when);
        const payload = this._payload();
        delete payload.quote_tweet_id;
        payload.when = whenIso;
        if (!await this._confirmPublication(payload)) return;
        const resp = await this._mutating('POST', '/api/scheduled/x', payload);
        const data = await resp.json().catch(() => ({}));
        if (resp.ok && data.ok === true && data.scheduled === true) {
          window.showToast(this.t('x_studio.scheduled_ok'), 'success');
          this._sayNotice(data);
          if (this._samePost(payload)) this._resetComposer();
          await Promise.all([this.loadQueue(), this.loadDrafts()]);
        } else {
          window.showToast(data.error || this.t('x_studio.schedule_failed'), 'error');
        }
      } catch (e) {
        window.showToast(this.t('x_studio.schedule_failed') + ': ' + e.message, 'error');
      } finally {
        this.busy = false;
      }
    },

    async reschedule(item) {
      if (this.queueBusy || !item.can_reschedule) return;
      if (!(item.editWhen || '').trim()) {
        window.showToast(this.t('x_studio.timing_required'), 'error');
        return;
      }
      this.queueBusy = item.id;
      try {
        const whenIso = this._scheduleInstant(item.editWhen);
        const revision = item.version;
        const payload = {text: item.text, kind: item.kind, expected_account_id: item.account_id, when: whenIso,
          reply_to_id: item.reply_to_id, quote_tweet_id: item.quote_tweet_id,
          media_ids: item.media_ids?.length ? item.media_ids : undefined};
        const confirmed = await window.kazmaConfirm({title: this.t('x_studio.reschedule'),
          message: this._reviewMessage(payload),
          confirmText: this.t('x_studio.reschedule')});
        if (!confirmed) return;
        if (this._destroyed || revision !== item.version || !this.queue.includes(item) ||
            item.account_id !== this.status.verified_account_id || this._scheduleInstant(item.editWhen) !== whenIso) {
          window.showToast(this.t('x_studio.review_changed'), 'error');
          return;
        }
        const resp = await this._mutating('POST', '/api/x/queue/' + item.id + '/reschedule', { when: whenIso, expected_version: revision });
        const data = await resp.json().catch(() => ({}));
        if (resp.ok && data.ok) {
          window.showToast(this.t('x_studio.rescheduled'), 'success');
          this._sayNotice(data);
          await this.loadQueue();
        } else {
          window.showToast(data.error || this.t('x_studio.reschedule_failed'), 'error');
        }
      } catch (e) {
        window.showToast(this.t('x_studio.reschedule_failed') + ': ' + e.message, 'error');
      } finally {
        this.queueBusy = '';
      }
    },

    canDeletePosted(entry) {
      if (!entry || !entry.tweet_id) return false;
      const action = String(entry.action || '');
      if (action === 'delete') return false;
      return action === 'post' || action === 'reply' || !action;
    },

    async deletePosted(entry) {
      const tid = this.parseTweetId((entry && entry.tweet_id) || '');
      if (!tid || this.deleteBusy) return;
      this.deleteBusy = tid;
      try {
      const ok = await window.kazmaConfirm({
        title: this.t('x_studio.delete_post'),
        message: this.t('x_studio.confirm_delete') + '\n\n' + (this.auditText(entry) || tid),
        confirmText: this.t('x_studio.delete_post'),
        danger: true,
      });
      if (!ok) return;
        const resp = await this._mutating('POST', '/api/x/delete', { tweet_id: tid });
        const data = await resp.json().catch(() => ({}));
        if (resp.ok && data.ok) {
          window.showToast(this.t('x_studio.deleted'), 'success');
          if (this.replyToId === tid) this.replyToId = '';
          await this.loadAudit();
        } else {
          window.showToast(data.error || this.t('x_studio.delete_failed'), 'error');
        }
      } catch (e) {
        window.showToast(this.t('x_studio.delete_failed') + ': ' + e.message, 'error');
      } finally { this.deleteBusy = ''; }
    },

    async cancel(item) {
      if (this.queueBusy || !item.can_cancel) return;
      this.queueBusy = item.id;
      const version = item.version;
      try {
      const ok = await window.kazmaConfirm({
        title: this.t('x_studio.cancel'),
        message: item.summary || '',
        confirmText: this.t('x_studio.cancel'),
        danger: true,
      });
      if (!ok) return;
        const resp = await this._mutating('POST', '/api/x/queue/' + item.id + '/cancel', { expected_version: version });
        const data = await resp.json().catch(() => ({}));
        if (resp.ok && data.ok) {
          await this.loadQueue();
        } else {
          window.showToast(data.error || this.t('x_studio.cancel_failed'), 'error');
        }
      } catch (e) {
        window.showToast(this.t('x_studio.cancel_failed') + ': ' + e.message, 'error');
      } finally {
        this.queueBusy = '';
      }
    },
  };
}

window.xStudioPage = xStudioPage;
