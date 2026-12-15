/* X Studio — compose / schedule / drafts. Mutating calls send X-Requested-With. */

function xStudioPage() {
  return {
    status: { can_post: false, handle: '', caps: {} },
    controls: null,
    controlsBusy: false,
    controlsError: '',
    text: '',
    when: '',
    replyToId: '',
    composeMode: 'reply',
    quoteOf: '',
    mediaIds: '',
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
    qualification: null,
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
    composerError: '',
    composerSavedAt: null,
    _unloadHandler: null,
    _destroyed: false,
    _previewSequence: 0,
    _loadSequence: {},
    loadStates: {},

    tab: 'today',
    tabs: ['today', 'studio', 'conversations', 'threads', 'datasets'],
    briefing: null,
    conversations: [],
    conversationsNext: '',
    conversationQuery: '',
    conversationState: '',
    conversationSide: '',
    conversationMood: '',
    convLoading: false,
    convBusy: '',
    subjectCards: [],
    subjectLibraries: [],
    canEditSubjects: false,
    subjectsRevision: 0,
    subjectsError: '',
    subjectsBusy: false,
    // The poller now makes two read calls every cycle, so reads drown the
    // posts in a card titled "Posted". Default to the writes.
    auditWritesOnly: true,

    get auditRows() {
      if (!this.auditWritesOnly) return this.audit;
      const writes = ['post', 'reply', 'delete'];
      return (this.audit || []).filter(function (e) {
        return writes.indexOf((e && e.action) || '') !== -1;
      });
    },

    t(key) { return (window.t && window.t(key)) || key; },

    selectTab(name) {
      if (!this.tabs.includes(name)) return;
      this.tab = name;
      const url = new URL(window.location.href); url.searchParams.set('tab', name);
      window.history.replaceState(null, '', url);
      if (name === 'today') this.loadBriefing();
      if (name === 'threads') this.loadThreads();
      if (name === 'conversations') {
        this.loadConversations();
        this.loadSubjects();
      }
    },

    tabsKeydown(event) {
      const names = this.tabs;
      const index = names.indexOf(this.tab);
      const direction = document.documentElement.dir === 'rtl' ? -1 : 1;
      const step = event.key === 'ArrowRight' ? direction : (event.key === 'ArrowLeft' ? -direction : 0);
      const next = event.key === 'Home' ? 0 : (event.key === 'End' ? names.length - 1 : (index + step + names.length) % names.length);
      if (!step && event.key !== 'Home' && event.key !== 'End') return;
      event.preventDefault();
      this.selectTab(names[next]);
      document.getElementById('xs-tab-' + names[next]).focus();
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
      this.selectTab('studio');
      this.operationQuery = '';
      this.loadOperations();
      this.$nextTick(() => document.getElementById('xs-operation-search')?.focus());
    },

    openCalendar() {
      this.selectTab('studio');
      this.loadQueue();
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
        if (!response.ok || !data.ok) throw new Error(data.detail || data.error || this.t('x_studio.load_failed'));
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
        this._threadIntent = crypto.randomUUID();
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
          message: frozen.segments.map(segment => (segment.index + 1) + '. ' + segment.text + '\n' + this.t('x_studio.status_' + segment.state)).join('\n\n'),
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
        if (data) this.conversationsNext = data.next_cursor || '';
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
        if (!response.ok || !data.ok) throw new Error(data.error || this.t('x_studio.load_failed'));
        this.canEditSubjects = !!data.can_edit_subjects;
        this.subjectsRevision = data.settings_revision || 0;
        this.subjectCards = (data.subjects || []).map(function (subject) {
          return {
            id: subject.id,
            side: subject.side || 'support',
            target: subject.target || '',
            mood: subject.mood || 'dry',
            chipsText: (subject.match || []).join(', '),
            libraryIds: (subject.libraries || []).slice(),
            view: subject.view || '',
            register: subject.register || '',
            hard_lines: subject.hard_lines || [],
            examples: subject.examples || [],
            schema_version: subject.schema_version || 2,
            revision: subject.revision || 1,
            aliases: subject.aliases || [],
            exclusions: subject.exclusions || [],
            scope: subject.scope || '',
            exceptions: subject.exceptions || [],
            allowed_moods: subject.allowed_moods || [],
            allow_draft: subject.allow_draft !== false,
            allow_auto: !!subject.allow_auto,
            evidence_policy: subject.evidence_policy || '',
            evidence_max_age_days: subject.evidence_max_age_days || 30,
            required_checks: subject.required_checks || ['context', 'target', 'stance', 'evidence', 'safety'],
            counterexamples: subject.counterexamples || [],
            owner: subject.owner || '',
            change_reason: subject.change_reason || '',
            reply_style: subject.reply_style || {},
          };
        });
        const libraries = await fetch('/api/kb/libraries', { credentials: 'same-origin' });
        const listed = await libraries.json();
        this.subjectLibraries = (listed && listed.libraries) || [];
        this.subjectsError = '';
      } catch (error) {
        this.subjectsError = String(error.message || error);
      }
    },

    addSubject() {
      if (!this.canEditSubjects) return;
      this.subjectCards.push({
        id: 'subject_' + crypto.randomUUID().replace(/-/g, '').slice(0, 20),
        side: 'support', target: '', mood: 'dry', chipsText: '', libraryIds: [],
        view: '', register: '', hard_lines: [], examples: [], schema_version: 2, revision: 1,
        aliases: [], exclusions: [], scope: '', exceptions: [], allowed_moods: [],
        allow_draft: true, allow_auto: false, evidence_policy: '', evidence_max_age_days: 30,
        required_checks: ['context', 'target', 'stance', 'evidence', 'safety'],
        counterexamples: [], owner: '', change_reason: '', reply_style: {},
      });
    },

    suggestChip(card) {
      const target = String(card.target || '').trim();
      if (!target) return;
      const chips = String(card.chipsText || '').split(',').map(function (part) { return part.trim(); }).filter(Boolean);
      if (chips.indexOf(target) === -1) chips.push(target);
      card.chipsText = chips.join(', ');
    },

    toggleSubjectLibrary(card, libraryId, checked) {
      const current = (card.libraryIds || []).slice();
      const index = current.indexOf(libraryId);
      if (checked && index === -1) current.push(libraryId);
      if (!checked && index !== -1) current.splice(index, 1);
      card.libraryIds = current;
    },

    async saveSubjects() {
      if (!this.canEditSubjects || this.subjectsBusy) return;
      this.subjectsBusy = true;
      try {
        const subjects = this.subjectCards.map(function (card) {
          return {
            id: card.id,
            side: card.side,
            target: String(card.target || '').trim(),
            match: String(card.chipsText || '').split(',').map(function (part) { return part.trim(); }).filter(Boolean),
            mood: card.mood || 'dry',
            libraries: card.side === 'informative' ? (card.libraryIds || []) : [],
            view: card.view || '',
            register: card.register || '',
            hard_lines: card.hard_lines || [],
            examples: card.examples || [],
            schema_version: card.schema_version || 2,
            revision: card.revision || 1,
            aliases: card.aliases || [],
            exclusions: card.exclusions || [],
            scope: card.scope || '',
            exceptions: card.exceptions || [],
            allowed_moods: card.allowed_moods || [],
            allow_draft: card.allow_draft !== false,
            allow_auto: !!card.allow_auto,
            evidence_policy: card.evidence_policy || '',
            evidence_max_age_days: card.evidence_max_age_days || 30,
            required_checks: card.required_checks || ['context', 'target', 'stance', 'evidence', 'safety'],
            counterexamples: card.counterexamples || [],
            owner: card.owner || '',
            change_reason: card.change_reason || '',
            reply_style: card.reply_style || {},
          };
        });
        if (typeof kazmaInstallSettings === 'function' && !kazmaInstallSettings()) return;
        const response = await this._mutating('PUT', '/api/x/reply/subjects', {
          expected_revision: this.subjectsRevision,
          subjects: subjects,
        });
        const data = await response.json();
        if (!response.ok || !data.ok) {
          throw new Error((data.problems && data.problems.join(' ')) || data.error || this.t('x_studio.load_failed'));
        }
        this.subjectsRevision = data.settings_revision || this.subjectsRevision;
        this.subjectsError = '';
        if (window.showToast) window.showToast(this.t('x_studio.subjects_save'), 'success');
      } catch (error) {
        this.subjectsError = String(error.message || error);
      } finally {
        this.subjectsBusy = false;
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

    async convAction(kind, row) {
      const id = row && row.summon_id;
      if (!id || this.convBusy) return;
      this.convBusy = id;
      const revision = row.approval_token || '';
      try {
      if (kind === 'approve' || kind === 'deny' || kind === 'delete') {
        const posted = kind === 'delete' && row.status === 'posted' && row.tweet_id;
        const ok = await window.kazmaConfirm({
          title: kind === 'approve' ? this.t('x_studio.confirm_post_reply')
            : (kind === 'delete'
              ? (posted ? this.t('x_studio.confirm_delete_on_x') : this.t('x_studio.confirm_remove_log'))
              : this.t('x_studio.confirm_discard')),
          message: posted
            ? ((row.reply || '') + '\n\n' + this.t('x_studio.removes_tweet'))
            : (row.reply || row.reason || id),
          confirmText: kind === 'approve' ? this.t('common.approve') : (kind === 'delete' ? this.t('common.delete') : this.t('common.deny')),
          danger: kind !== 'approve',
        });
        if (!ok) return;
      }
        const resp = await this._mutating('POST', '/api/x/reply/' + kind,
          { summon_id: id, approval_token: revision });
        const data = await resp.json().catch(function () { return {}; });
        if (resp.ok && data.ok !== false) {
          const msg = kind === 'approve' && data.url
            ? this.t('x_studio.posted_url').replace('{url}', data.url)
            : (kind === 'delete' ? (data.reason || this.t('x_studio.reply_deleted'))
              : (kind === 'deny' ? this.t('x_studio.denied') : (data.action === 'awaiting_approval' ? this.t('x_studio.redrafted') : (data.reason || this.t('x_studio.done')))));
          window.showToast(msg, data.action === 'failed' ? 'error' : 'success');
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
      const requestedTab = new URL(window.location.href).searchParams.get('tab');
      if (this.tabs.includes(requestedTab)) this.tab = requestedTab;
      if (this.tab === 'today') this.loadBriefing();
      this.when = this._defaultWhen();
      this._unloadHandler = (event) => {
        if (this._composerLoaded && this._composerSignature() !== this._composerSaved) {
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
      // Leaving the page (a sidebar link) cancelled the pending autosave, and
      // up to 600 ms of typing was lost (audit 2026-10-26 AUD-067). Save it
      // now: a soft navigation keeps the page, so the request completes.
      if (this._composerLoaded && !this.composerError
          && this._composerSignature() !== this._composerSaved) {
        this.saveComposer();
      }
      if (this._unloadHandler) window.removeEventListener('beforeunload', this._unloadHandler);
    },

    _composerPayload() {
        return { text: this.text || '', reply_to_id: this.replyToId || '', when: this.when || '',
          proposal_id: this.proposalId || '', draft_text: this._draftText || '', thread_segments: this.threadSegments.slice(),
          compose_mode: this.composeMode === 'quote' ? 'quote' : 'reply', quote_of: this.quoteOf || '',
          media_ids: this._mediaList() };
    },
    _composerSignature() { return JSON.stringify(this._composerPayload()); },

    async loadComposer() {
      const before = this._composerSignature();
      try {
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
        this._composerRevision = data.revision;
        this._composerSaved = this._composerSignature();
        this._composerLoaded = true;
        this.composerError = '';
        this.composerSavedAt = data.updated_at;
      } catch (error) { this.composerError = String(error.message || error); }
    },

    queueComposerSave() {
      if (!this._composerLoaded || this.composerError) return;
      clearTimeout(this._composerTimer);
      this._composerTimer = setTimeout(() => this.saveComposer(), 600);
    },

    async saveComposer() {
      if (!this._composerLoaded || this._composerSaving || this.composerError) return;
      const signature = this._composerSignature();
      if (signature === this._composerSaved) return;
      this._composerSaving = true;
      try {
        const payload = Object.assign({ expected_revision: this._composerRevision }, this._composerPayload());
        const response = await this._mutating('PUT', '/api/x/composer', payload);
        const data = await response.json();
        if (!response.ok || !data.ok) throw new Error(data.error || this.t('common.request_failed'));
        this._composerRevision = data.revision;
        this._composerSaved = signature;
        this.composerSavedAt = data.updated_at;
      } catch (error) { this.composerError = String(error.message || error); }
      finally { this._composerSaving = false; }
      if (this._composerSignature() !== this._composerSaved && !this.composerError) this.queueComposerSave();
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
      } catch (error) { this.qualificationError = String(error.message || error); }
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

    async generateDrafts() {
      const brief = (this.draftBrief || '').trim();
      if (!brief || this.generateBusy) return;
      this.generateBusy = true;
      this.generateError = '';
      try {
        const response = await this._mutating('POST', '/api/x/generate', { brief: brief, count: Number(this.draftCount) || 1 });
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

    _mediaList() {
      return String(this.mediaIds || '').split(/[\s,]+/).filter(Boolean);
    },

    _reviewMessage(payload) {
      const label = payload.quote_tweet_id ? 'x_studio.compose_quote'
        : payload.reply_to_id ? 'x_studio.compose_reply' : 'x_studio.new_post';
      const target = payload.quote_tweet_id || payload.reply_to_id;
      const lines = [this.t(label) + (target ? ' · ' + target : ''),
        this.t('x_studio.posting_as') + ' ' + (this.status.handle || '') + ' (' + payload.expected_account_id + ')'];
      if (payload.media_ids) lines.push(this.t('x_studio.media_ids') + ' · ' + payload.media_ids.join(', '));
      if (payload.when) lines.push(this.fmtWhen(payload.when), payload.when);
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
      this.preview = Object.assign({}, this.preview, { allow: false });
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
    editControls() {
      const policy = this.status.governance;
      if (!policy) return;
      this.controls = { ...policy,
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
          controls.blackout_start = start ? Date.parse(this._scheduleInstant(start)) / 1000 : 0;
          controls.blackout_end = end ? Date.parse(this._scheduleInstant(end)) / 1000 : 0;
          const ok = await window.kazmaConfirm({
            title: this.t('x_studio.controls'), message: this.t('x_studio.controls_confirm'),
            confirmText: this.t('x_studio.apply_controls')
          });
          if (!ok || this._destroyed) return;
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
      if (entry.status && entry.status !== 'success') {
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
      if (this.busy) return;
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
        if (resp.ok && data.ok === true && data.posted === true) {
          window.showToast(this.t('x_studio.posted'), 'success');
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
      if (this.busy) return;
      if (this.composeMode === 'quote') {
        window.showToast(this.t('x_studio.quote_posts_now'), 'error');
        return;
      }
      if (this.mediaAllowed() && this._mediaList().length) {
        window.showToast(this.t('x_studio.media_posts_now'), 'error');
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
        delete payload.media_ids;
        payload.when = whenIso;
        if (!await this._confirmPublication(payload)) return;
        const resp = await this._mutating('POST', '/api/scheduled/x', payload);
        const data = await resp.json().catch(() => ({}));
        if (resp.ok && data.ok === true && data.scheduled === true) {
          window.showToast(this.t('x_studio.scheduled_ok'), 'success');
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
        const resp = await this._mutating('POST', '/api/x/queue/' + item.id + '/reschedule', { when: whenIso, expected_version: item.version });
        const data = await resp.json().catch(() => ({}));
        if (resp.ok && data.ok) {
          window.showToast(this.t('x_studio.rescheduled'), 'success');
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
