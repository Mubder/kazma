/** Settings mixin: agent — agent, safety, memory backends, embedder, time travel */
(function (root) {
    "use strict";
    // Text built here: the catalog's text in the page's language, else the
    // English given; {name} placeholders filled from vars.
    function _k(key, en, vars) {
        var f = root && root.kazmaT;
        if (typeof f === "function") return f(key, en, vars);
        var s = en;
        if (vars) for (var v in vars) s = s.split("{" + v + "}").join(String(vars[v]));
        return s;
    }
    root.KazmaSettingsMixins = root.KazmaSettingsMixins || {};
    root.KazmaSettingsMixins.agent = function () {
        return {
        async saveAgent() {
            this.saving = true;
            try {
                await window.kazmaSave('/api/settings/agent', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify(this.agent),
                });
                showToast(window.t ? window.t('settings.agent_saved') : 'Agent settings saved', 'success');
            } catch (e) {
                showToast(window.t ? window.t('settings.save_failed') : 'Save failed', 'error');
            }
            this.saving = false;
        },

        async setPersonality(name) {
            this.agent.personality = name;
            const p = this.personalities.find(p => p.name === name);
            if (p && p.system_prompt) this.agent.system_prompt = p.system_prompt;
        },

        async saveSafety() {
            this.saving = true;
            try {
                await window.kazmaSave('/api/settings/agent/safety', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify(this.safety),
                });
                showToast(window.t ? window.t('settings.safety_saved') : 'Safety settings saved', 'success');
                await this.loadSoulPending();
            } catch (e) {
                showToast(window.t ? window.t('settings.save_failed') : 'Save failed', 'error');
            }
            this.saving = false;
        },

        async loadSoulPending() {
            try {
                const resp = await fetch('/api/commitment/soul/pending', {
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                });
                const data = await resp.json().catch(function () { return {}; });
                this.soulPending = (data && data.pending) || [];
            } catch (e) {
                this.soulPending = [];
            }
        },

        // AUD-104: the confirm/reject routes answer a code with a real
        // status; the page words it in its language (the body's error is
        // the server's English diagnostic).
        _soulRefusal(data) {
            const keys = {
                not_found: 'settings.soul_not_found',
                not_confirmed: 'settings.soul_not_confirmed',
                not_applied: 'settings.soul_not_applied',
                apply_failed: 'settings.soul_apply_failed',
            };
            const key = keys[(data && data.code) || ''] || 'settings.save_failed';
            return window.t ? window.t(key) : key;
        },

        async confirmSoul(cid) {
            try {
                const resp = await fetch('/api/commitment/soul/' + encodeURIComponent(cid) + '/confirm', {
                    method: 'POST',
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                });
                const data = await resp.json().catch(function () { return {}; });
                if (resp.ok && data.confirmed) {
                    showToast(window.t ? window.t('settings.soul_confirmed') : 'Soul delta confirmed', 'success');
                } else {
                    showToast(this._soulRefusal(data), 'error');
                }
                await this.loadSoulPending();
            } catch (e) {
                showToast(window.t ? window.t('settings.save_failed') : 'Save failed', 'error');
            }
        },

        async rejectSoul(cid) {
            try {
                const resp = await fetch('/api/commitment/soul/' + encodeURIComponent(cid) + '/reject', {
                    method: 'POST',
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                });
                const data = await resp.json().catch(function () { return {}; });
                if (resp.ok && data.rejected) {
                    showToast(window.t ? window.t('settings.soul_rejected') : 'Soul delta rejected', 'success');
                } else {
                    showToast(this._soulRefusal(data), 'error');
                }
                await this.loadSoulPending();
            } catch (e) {
                showToast(window.t ? window.t('settings.save_failed') : 'Save failed', 'error');
            }
        },

        async saveContext() {
            this.saving = true;
            try {
                await window.kazmaSave('/api/settings/agent/context', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify(this.context),
                });
                showToast(window.t ? window.t('settings.context_saved') : 'Context settings saved', 'success');
            } catch (e) {
                showToast(window.t ? window.t('settings.save_failed') : 'Save failed', 'error');
            }
            this.saving = false;
        },

        async saveNonstop() {
            this.saving = true;
            try {
                const resp = await fetch('/api/settings/agent/nonstop', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify(this.nonstop),
                });
                if (!resp.ok) {
                    const err = await resp.json().catch(function() { return {}; });
                    showToast(_k('settings.agentjs.save_failed', 'Save failed: ') + (err.detail || resp.status), 'error');
                    this.saving = false;
                    return;
                }
                // A 200 that says {"ok": false} is a refusal too (KB-S10).
                const saved = await resp.json().catch(function() { return {}; });
                if (saved && (saved.ok === false || saved.status === 'error')) {
                    showToast(_k('settings.agentjs.save_failed', 'Save failed: ') + (saved.error || saved.detail || resp.status), 'error');
                    this.saving = false;
                    return;
                }
                showToast(_k('settings.agentjs.non_stop_settings_saved_applies', 'Non-stop settings saved — applies live'), 'success');
                this.loadFailoverBackup();
            } catch (e) {
                showToast(_k('settings.agentjs.save_failed_2', 'Save failed'), 'error');
            }
            this.saving = false;
        },

        // ── The backup models (kazma_core.failover_backup) ──
        async loadFailoverBackup() {
            const data = window.kazmaGetJson ? await window.kazmaGetJson('/api/settings/failover-backup') : null;
            if (data) this.failoverBackup = data;
        },

        /** Offer usable backups when no backup of another vendor can answer. */
        backupSuggestionsShown() {
            const b = this.failoverBackup;
            if (!b || !(b.suggestions || []).length) return false;
            return !(b.chain || []).some(function (row) { return row.usable && !row.same_vendor; });
        },

        /** Put a suggested backup in the chain, in place of the ones that
         *  cannot answer; the owner saves it with the section's button. */
        useBackup(model) {
            const usable = ((this.failoverBackup && this.failoverBackup.chain) || [])
                .filter(function (row) { return row.usable; })
                .map(function (row) { return row.model; });
            if (usable.indexOf(model) < 0) usable.unshift(model);
            this.nonstop.failover_chain = usable.join(', ');
            this.nonstop.failover_enabled = true;
        },

        // The per-platform and per-user memory modes are retired: an install
        // that still stores one can end it here (the server saves only
        // 'shared'), and nothing can choose one again.
        async endLegacyTenantMode() {
            this.saving = true;
            try {
                await window.kazmaSave('/api/settings', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify([{ key: 'memory.tenant_mode', value: 'shared', category: 'memory' }]),
                });
                this.memoryTenantMode = 'shared';
                showToast(_k('settings.agentjs.memory_one_memory_saved', 'Saved. Kazma keeps one memory from the next turn.'), 'success');
            } catch (e) {
                showToast(_k('settings.agentjs.save_failed_2', 'Save failed'), 'error');
            }
            this.saving = false;
        },

        async loadAboutMe() {
            try {
                const r = await window.kazmaSave('/api/memory/v2/profile');
                this.aboutMe = this.aboutMeSaved = (r && r.about) || '';
                if (r && r.max_chars) this.aboutMeMax = r.max_chars;
                this.aboutMeShared = !!(r && r.shared);
                this.aboutMeError = '';
            } catch (e) {
                this.aboutMeError = (e && e.message) || 'Could not load About me';
            }
        },

        async copyAboutMeFromPersonal() {
            // Once: the two texts are independent after that (N31).
            this.aboutMeSaving = true;
            this.aboutMeError = '';
            try {
                const r = await window.kazmaSave('/api/memory/v2/profile/copy-personal', { method: 'POST' });
                if (!r || !r.ok) {
                    const code = r && r.code;
                    throw new Error(code === 'nothing_to_copy'
                        ? _k('settings.about_me_nothing_to_copy', "Your personal space's About me is empty.")
                        : _k('settings.agentjs.save_failed_2', 'Save failed'));
                }
                this.aboutMe = this.aboutMeSaved = r.about || '';
                showToast(_k('settings.about_me_copied', 'Copied from your personal space.'), 'success');
            } catch (e) {
                const body = e && e.body;
                this.aboutMeError = body && body.code === 'nothing_to_copy'
                    ? _k('settings.about_me_nothing_to_copy', "Your personal space's About me is empty.")
                    : ((e && e.message) || _k('settings.agentjs.save_failed_2', 'Save failed'));
            } finally {
                this.aboutMeSaving = false;
            }
        },

        async saveAboutMe() {
            this.aboutMeSaving = true;
            this.aboutMeError = '';
            try {
                const r = await window.kazmaSave('/api/memory/v2/profile', {
                    method: 'PUT',
                    body: { about: this.aboutMe || '' },
                });
                if (r && r.code === 'about_too_long') {
                    // Worded here, in the page's language (Memory audit M32).
                    throw new Error(_k('settings.about_me_too_long', 'About me is longer than the limit ({n} / {max}).',
                        { n: r.length, max: r.max }));
                }
                if (!r || !r.ok) throw new Error((r && r.error) || _k('settings.agentjs.save_failed_2', 'Save failed'));
                this.aboutMe = this.aboutMeSaved = r.about || '';
                showToast(this.t ? this.t('settings.about_me_saved') : 'Saved', 'success');
            } catch (e) {
                // A 422 carries the code in its body (Memory audits M32, M35).
                const body = e && e.body;
                this.aboutMeError = body && body.code === 'about_too_long'
                    ? _k('settings.about_me_too_long', 'About me is longer than the limit ({n} / {max}).',
                        { n: body.length, max: body.max })
                    : ((e && e.message) || _k('settings.agentjs.save_failed_2', 'Save failed'));
            } finally {
                this.aboutMeSaving = false;
            }
        },

        async saveMemoryKbMerge() {
            try {
                await window.kazmaSave('/api/settings/memory/merge-kb', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify({
                        merge_knowledge_into_chat: !!this.memoryMergeKb,
                        smart_search: !!this.memorySmartSearch,
                        explain_recall: !!this.memoryExplainRecall,
                    }),
                });
                showToast(_k('settings.agentjs.memory_knowledge_settings_saved', 'Memory / Knowledge settings saved'), 'success');
            } catch (e) {
                showToast(_k('settings.agentjs.save_failed_2', 'Save failed'), 'error');
            }
        },

        async saveMemoryBackends() {
            this.memoryBackendsSaving = true;
            this.memoryBackendsStatus = _k('settings.agentjs.st_saving', 'Saving…');
            try {
                const resp = await fetch('/api/settings/memory/backends', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify(this.memoryBackends),
                });
                const data = await resp.json();
                if (data.ok) {
                    if (data.backends) {
                        const b = data.backends;
                        this.memoryBackends.embedder = Object.assign({}, this.memoryBackends.embedder, b.embedder || {});
                        this.memoryBackends.vector = Object.assign({}, this.memoryBackends.vector, b.vector || {});
                        this.memoryBackends.graph = Object.assign({}, this.memoryBackends.graph, b.graph || {});
                        this.memoryBackends.state = Object.assign({}, this.memoryBackends.state, b.state || {});
                    }
                    this.memoryBackendsStatus = _k('settings.agentjs.st_saved_next', 'Saved. Next: Test Neo4j, then Sync beliefs → Neo4j.');
                    showToast(_k('settings.agentjs.memory_backends_saved', 'Memory backends saved'), 'success');
                } else {
                    this.memoryBackendsStatus = data.error || _k('settings.agentjs.st_save_failed', 'Save failed');
                    showToast(_k('settings.agentjs.save_failed_2', 'Save failed'), 'error');
                }
            } catch (e) {
                this.memoryBackendsStatus = _k('settings.agentjs.st_save_failed', 'Save failed');
                showToast(_k('settings.agentjs.save_failed_2', 'Save failed'), 'error');
            }
            this.memoryBackendsSaving = false;
        },

        async testMemoryNeo4j() {
            this.memoryNeo4jStatus = _k('settings.agentjs.st_testing_neo4j', 'Testing Neo4j…');
            this.memoryNeo4jOk = false;
            try {
                const resp = await fetch('/api/settings/memory/backends/test-neo4j', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify({ graph: this.memoryBackends.graph || {} }),
                });
                const data = await resp.json();
                if (data.ok) {
                    this.memoryNeo4jOk = true;
                    this.memoryNeo4jStatus = _k('settings.agentjs.st_neo4j_connected', 'Connected · {ms}ms — {detail}', { ms: data.latency_ms || 0, detail: data.detail || '' });
                    showToast(_k('settings.agentjs.neo4j_connected', 'Neo4j connected'), 'success');
                } else {
                    this.memoryNeo4jStatus = (data.error || _k('settings.agentjs.status_failed', 'Failed')) + (data.hint ? (' — ' + data.hint) : '');
                    showToast(_k('settings.agentjs.neo4j_test_failed', 'Neo4j test failed'), 'error');
                }
            } catch (e) {
                this.memoryNeo4jStatus = _k('settings.agentjs.st_test_error', 'Test error: {error}', { error: e });
            }
        },

        async syncMemoryNeo4j() {
            this.memoryNeo4jStatus = _k('settings.agentjs.st_syncing_neo4j', 'Syncing beliefs to Neo4j…');
            this.memoryNeo4jOk = false;
            try {
                const resp = await fetch('/api/settings/memory/backends/sync-neo4j', {
                    method: 'POST',
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                });
                const data = await resp.json();
                if (data.ok) {
                    this.memoryNeo4jOk = true;
                    this.memoryNeo4jStatus = window.kazmaCount('settings.agentjs.st_synced_beliefs', data.synced || 0)
                        + (data.behind ? ' ' + _k('settings.agentjs.st_neo4j_more_follow', 'The rest follow on the next maintenance passes (every 15 minutes).') : '');
                    showToast(window.kazmaCount('settings.agentjs.synced_neo4j', data.synced || 0), 'success');
                } else {
                    this.memoryNeo4jStatus = data.error || _k('settings.agentjs.st_sync_failed', 'Sync failed');
                    showToast(_k('settings.agentjs.neo4j_sync_failed', 'Neo4j sync failed'), 'error');
                }
            } catch (e) {
                this.memoryNeo4jStatus = _k('settings.agentjs.st_sync_error', 'Sync error: {error}', { error: e });
            }
        },

        async syncMemoryState() {
            this.memoryStateSyncStatus = _k('settings.agentjs.st_syncing_postgres', 'Syncing beliefs + episodes to Postgres…');
            this.memoryStateSyncOk = false;
            try {
                const resp = await fetch('/api/settings/memory/backends/sync-postgres', {
                    method: 'POST',
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                });
                const data = await resp.json();
                if (data.ok) {
                    this.memoryStateSyncOk = true;
                    this.memoryStateSyncStatus = data.detail || window.kazmaCount('settings.agentjs.st_synced_rows', data.synced || 0);
                    showToast(data.detail || window.kazmaCount('settings.agentjs.synced_rows_postgres', data.synced || 0), 'success');
                } else {
                    this.memoryStateSyncStatus = data.error || _k('settings.agentjs.st_sync_failed', 'Sync failed');
                    showToast(_k('settings.agentjs.postgres_sync_failed', 'Postgres sync failed'), 'error');
                }
            } catch (e) {
                this.memoryStateSyncStatus = _k('settings.agentjs.st_sync_error', 'Sync error: {error}', { error: e });
            }
        },

        async testMemoryEmbed() {
            this.memoryBackendsStatus = _k('settings.agentjs.st_testing_embedder', 'Testing embedder…');
            try {
                const resp = await fetch('/api/settings/memory/backends/test-embed', {
                    method: 'POST',
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                });
                const data = await resp.json();
                this.memoryBackendsStatus = data.ok
                    ? _k('settings.agentjs.st_embed_ok', 'Embed OK · {ms}ms · dim {dim}', { ms: data.latency_ms || 0, dim: data.dim || '?' })
                    : _k('settings.agentjs.st_embed_failed', 'Embed failed: {error}', { error: data.error || _k('settings.agentjs.st_unknown', 'unknown') });
            } catch (e) {
                this.memoryBackendsStatus = _k('settings.agentjs.st_embed_test_error', 'Embed test error');
            }
        },

        async testMemoryVector() {
            this.memoryBackendsStatus = _k('settings.agentjs.st_testing_vector', 'Testing vector backend…');
            try {
                const resp = await fetch('/api/settings/memory/backends/test-vector', {
                    method: 'POST',
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                });
                const data = await resp.json();
                // A note rides on an OK: the store that serves memory passed,
                // and the one Kazma picked automatically is not in use.
                this.memoryBackendsStatus = data.ok
                    ? (_k('settings.agentjs.st_vector_ok', 'Vector OK · {provider} · {ms}ms', { provider: data.provider || '', ms: data.latency_ms || 0 })
                        + (data.note ? ' — ' + data.note : ''))
                    : _k('settings.agentjs.st_vector_failed', 'Vector failed: {error}', { error: data.error || _k('settings.agentjs.st_unknown', 'unknown') });
                // A remote test re-probes the store; the banner reads that probe.
                if (data.capability) {
                    this.memoryBackendsCapability = Object.assign(
                        {}, this.memoryBackendsCapability, data.capability
                    );
                }
            } catch (e) {
                this.memoryBackendsStatus = _k('settings.agentjs.st_vector_test_error', 'Vector test error');
            }
        },

        async resetMemoryBackendsLocal() {
            try {
                const resp = await fetch('/api/settings/memory/backends/reset-local', {
                    method: 'POST',
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                });
                const data = await resp.json();
                if (data.backends) {
                    const b = data.backends;
                    this.memoryBackends = {
                        mode: b.mode || 'local',
                        embedder: Object.assign({}, this.memoryBackends.embedder, b.embedder || {}),
                        vector: Object.assign({}, this.memoryBackends.vector, b.vector || {}),
                        graph: Object.assign({}, this.memoryBackends.graph, b.graph || {}),
                        state: Object.assign({}, this.memoryBackends.state, b.state || {}),
                        failover: Object.assign({}, this.memoryBackends.failover, b.failover || {}),
                    };
                }
                this.memoryBackendsStatus = _k('settings.agentjs.st_reset_local', 'Reset to local defaults');
                showToast(_k('settings.agentjs.memory_backends_reset_to_local', 'Memory backends reset to local'), 'success');
            } catch (e) {
                showToast(_k('settings.agentjs.reset_failed', 'Reset failed'), 'error');
            }
        },

        async rebuildMemoryEmbeddings() {
            const ok = window.kazmaConfirm
                ? await window.kazmaConfirm({
                    title: _k('settings.agentjs.rebuild_embeddings', 'Rebuild embeddings?'),
                    message: _k('settings.agentjs.re_embed_episodes_beliefs_for', 'Re-embed episodes/beliefs for the current model. May take minutes.'),
                })
                : await window.confirm(_k('settings.agentjs.rebuild_embeddings', 'Rebuild embeddings?'));
            if (!ok) return;
            try {
                const resp = await fetch('/api/settings/memory/backends/rebuild', {
                    method: 'POST',
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                });
                const data = await resp.json();
                if (data.code === 'restart_first') {
                    this.memoryBackendsStatus = this.embedderRestartFirstText(data);
                    showToast(this.memoryBackendsStatus, 'error');
                    return;
                }
                this.memoryBackendsStatus = data.ok ? _k('settings.agentjs.rebuild_started_status', 'Rebuild started (see status on Embedder page)') : (data.error || _k('settings.agentjs.status_failed', 'Failed'));
                showToast(data.ok
                    ? _k('settings.agentjs.rebuild_started', 'Rebuild started')
                    : _k('settings.agentjs.rebuild_failed', 'Rebuild failed'), data.ok ? 'success' : 'error');
            } catch (e) {
                showToast(_k('settings.agentjs.rebuild_failed', 'Rebuild failed'), 'error');
            }
        },

        async saveLogging() {
            this.saving = true;
            try {
                await window.kazmaSave('/api/settings/system/logging', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify(this.logging),
                });
                showToast(_k('settings.agentjs.logging_settings_saved_restart_for', 'Logging settings saved (restart for rotation changes)'), 'success');
            } catch (e) {
                showToast(_k('settings.agentjs.save_failed_2', 'Save failed'), 'error');
            }
            this.saving = false;
        },

        async saveSwarmRetention() {
            this.swarmRetentionSaving = true;
            try {
                await window.kazmaSave('/api/settings/single', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        key: 'swarm.task_retention_days',
                        value: this.swarmRetention.days,
                        category: 'swarm',
                    }),
                });
                showToast((window.t && window.t('settings.swarm_retention_saved')) || 'Swarm task retention saved', 'success');
            } catch (e) {
                showToast(e.message || _k('settings.agentjs.save_failed_2', 'Save failed'), 'error');
            }
            this.swarmRetentionSaving = false;
        },

        async saveCheckpointRetention() {
            this.checkpointRetentionSaving = true;
            try {
                await window.kazmaSave('/api/settings/single', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        key: 'checkpoints.retention_days',
                        value: this.checkpointRetention.days,
                        category: 'system',
                    }),
                });
                showToast((window.t && window.t('settings.checkpoint_retention_saved')) || 'Step history retention saved', 'success');
            } catch (e) {
                showToast(e.message || _k('settings.agentjs.save_failed_2', 'Save failed'), 'error');
            }
            this.checkpointRetentionSaving = false;
        },

        async saveTurnTimeout() {
            this.turnTimeoutSaving = true;
            try {
                await window.kazmaSave('/api/settings/single', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        key: 'agent.turn_timeout_seconds',
                        value: this.turnTimeout.seconds,
                        category: 'agent',
                    }),
                });
                showToast(_k('settings.turn_timeout_saved', 'Turn time limit saved'), 'success');
            } catch (e) {
                showToast(e.message || _k('settings.agentjs.save_failed_2', 'Save failed'), 'error');
            }
            this.turnTimeoutSaving = false;
        },

        async saveTurnSpending() {
            this.turnSpendingSaving = true;
            try {
                const pairs = [
                    ['agent.turn_token_budget', this.turnSpending.tokens],
                    ['agent.daily_cost_limit_usd', this.turnSpending.dailyUsd],
                ];
                for (const [key, value] of pairs) {
                    await window.kazmaSave('/api/settings/single', {
                        method: 'PUT',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ key, value, category: 'agent' }),
                    });
                }
                showToast(_k('settings.turn_spending_saved', 'Spending limits saved'), 'success');
            } catch (e) {
                showToast(e.message || _k('settings.agentjs.save_failed_2', 'Save failed'), 'error');
            }
            this.turnSpendingSaving = false;
        },

        async saveContainerEngine() {
            this.containerEngineSaving = true;
            try {
                await window.kazmaSave('/api/settings/single', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        key: 'containers.engine',
                        value: this.containerEngine.engine || '',
                        category: 'containers',
                    }),
                });
                showToast(_k('settings.containers_saved', 'Container engine saved'), 'success');
                await this.loadContainerEngine();
            } catch (e) {
                showToast(e.message || _k('settings.agentjs.save_failed_2', 'Save failed'), 'error');
            }
            this.containerEngineSaving = false;
        },

        async saveChatReasoning() {
            this.chatReasoningSaving = true;
            try {
                await window.kazmaSave('/api/settings/single', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        key: 'agent.chat_reasoning',
                        value: this.chatReasoning.level,
                        category: 'agent',
                    }),
                });
                showToast(_k('settings.chat_reasoning_saved', 'Reasoning level saved'), 'success');
            } catch (e) {
                showToast(e.message || _k('settings.agentjs.save_failed_2', 'Save failed'), 'error');
            }
            this.chatReasoningSaving = false;
        },

        async loadProxy() {
            try {
                const data = await this._fetch('/api/settings/proxy');
                if (data) {
                    this.proxy = {
                        provider: data.provider || 'none',
                        host: data.host || 'portal.anyip.io',
                        port: String(data.port || '1080'),
                        username: data.username || '',
                        password: data.password || '',
                        network: data.network || 'mixed',
                        country: data.country || '',
                        session_sticky: !!data.session_sticky,
                    };
                    this.proxyPolicy = data.policy || null;
                }
            } catch (e) { /* keep defaults */ }
            this.proxyTestResult = null;
        },

        _syncWorkerProfileChoice() {
            const w = this.documents.worker_isolation;
            const known = ['process', 'container'];
            const chosen = w && (w.setting || w.mode);
            this.documents.worker_profile_choice = known.indexOf(chosen) >= 0 ? chosen : 'process';
        },

        workerProfileFromEnvironment() {
            const w = this.documents.worker_isolation;
            return !!(w && w.source === 'environment');
        },

        containerProfileNeeded() {
            const w = this.documents.worker_isolation;
            return !!(w && w.container_required && w.mode !== 'container');
        },

        async useContainerProfile() {
            this.documents.worker_profile_choice = 'container';
            await this.saveDocuments();
        },

        async saveDocuments() {
            this.documentsSaving = true;
            this.documentsStatus = '';
            try {
                const body = {
                    enabled: !!this.documents.enabled,
                    shadow: !!this.documents.shadow,
                    default_authoritative: !!this.documents.default_authoritative,
                    intake_max_bytes: Number(this.documents.intake_max_bytes),
                    intake_max_files: Number(this.documents.intake_max_files),
                    ocr_enabled: !!this.documents.ocr_enabled,
                    ocr_tables: !!this.documents.ocr_tables,
                    ocr_engine: String(this.documents.ocr_engine || 'auto'),
                    worker_timeout_seconds: Number(this.documents.worker_timeout_seconds),
                    worker_memory_mb: Number(this.documents.worker_memory_mb),
                    capacity_storage_free_floor_bytes: Number(this.documents.capacity_storage_free_floor_bytes),
                    security_malware_scan: this.documents.security_malware_scan || 'auto',
                    security_malware_fail_closed: !!this.documents.security_malware_fail_closed,
                    gc_enabled: !!this.documents.gc_enabled,
                    indexing_enabled: !!this.documents.indexing_enabled,
                };
                // The profile is written only when it is a change from what the
                // server reported: the server keeps "none chosen" (the process
                // default) until then, and a page that could not read it never
                // writes over it blind. The environment's value wins over the
                // setting, so the switch is not offered while it is set.
                const w = this.documents.worker_isolation;
                const choice = this.documents.worker_profile_choice;
                if (w && !this.workerProfileFromEnvironment() && choice && choice !== (w.setting || w.mode)) {
                    body.worker_isolation = choice;
                }
                const resp = await fetch('/api/settings/documents', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(body),
                });
                if (!resp.ok) throw new Error('save failed');
                // A 200 that says {"ok": false} is a refusal too (KB-S10).
                const saved = await resp.json().catch(function() { return {}; });
                if (saved && (saved.ok === false || saved.status === 'error')) throw new Error(saved.error || 'save failed');
                const refreshed = await this._fetch('/api/settings/documents');
                if (refreshed && !refreshed.error) {
                    Object.assign(this.documents, refreshed);
                    this._syncWorkerProfileChoice();
                }
                this.documentsStatus = _k('settings.agentjs.st_saved', 'Saved');
                if (window.showToast) window.showToast(_k('settings.agentjs.document_settings_saved', 'Document settings saved'), 'success');
            } catch (e) {
                this.documentsStatus = _k('settings.agentjs.st_save_failed', 'Save failed');
                if (window.showToast) window.showToast(_k('settings.agentjs.document_settings_save_failed', 'Document settings save failed'), 'error');
            } finally {
                this.documentsSaving = false;
            }
        },

        async saveProxy() {
            this.saving = true;
            try {
                await window.kazmaSave('/api/settings/proxy', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify(this.proxy),
                });
                showToast(_k('settings.proxy_saved', 'Proxy settings saved'), 'success');
            } catch (e) {
                showToast(_k('settings.agentjs.save_failed_2', 'Save failed'), 'error');
            }
            this.saving = false;
        },

        async testProxy() {
            this.proxyTesting = true;
            this.proxyTestResult = null;
            try {
                // Save first so the test uses the just-entered credentials.
                await window.kazmaSave('/api/settings/proxy', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify(this.proxy),
                });
                const resp = await fetch('/api/settings/proxy/test', { method: 'POST' });
                this.proxyTestResult = await resp.json();
            } catch (e) {
                this.proxyTestResult = { success: false, error: e.message };
            }
            this.proxyTesting = false;
        },

        async loadEmbedder() {
            try {
                const data = await this._fetch('/api/settings/embedder');
                if (!data) return;
                this.embedderStatus = {
                    config: data.config || {},
                    active: data.active || null,
                    db: data.db || { episodes: {}, beliefs: {} },
                };
                this.embedderLoaded = true;
                const store = data.store || {};
                if (store.model) {
                    this.embedder = {
                        provider: store.provider || 'local',
                        model: store.model,
                        dim: store.dim ? Number(store.dim) : 1024,
                        base_url: store.base_url || '',
                        api_key_env: store.api_key_env || 'KAZMA_EMBED_API_KEY',
                        _preset: this.embedderPresets.some(p => p.model === store.model) ? store.model : '__custom__',
                    };
                } else {
                    // Nothing persisted in the store — mirror the effective config.
                    const cfg = data.config || {};
                    this.embedder = {
                        provider: cfg.provider || 'local',
                        model: cfg.model || 'BAAI/bge-m3',
                        dim: cfg.dim || 1024,
                        base_url: cfg.base_url || '',
                        api_key_env: cfg.api_key_env || 'KAZMA_EMBED_API_KEY',
                        _preset: this.embedderPresets.some(p => p.model === (cfg.model || '')) ? cfg.model : '__custom__',
                    };
                }
                if (data.rebuild) this.embedderRebuildStatus = { state: 'idle', model: '', total: 0, done: 0, error: null, ...data.rebuild };
                if (this.embedderRebuildStatus.state === 'running') this.startEmbedderRebuildPoll();
                this.embedderProfiles = Array.isArray(data.profiles) ? data.profiles : [];
                this.embedderSuggestion = data.suggestion || null;
                this.embedderPgvectorTable = data.pgvector_table || '';
                // The size saved (waiting for a restart) or in use stays
                // picked; a model of the operator's own picks neither
                // (nothing switches until they choose).
                this.embedderProfileChoice = this.embedderSavedProfile() || this.embedderCurrentProfile();
            } catch (e) {
                console.error('[Settings] Failed to load embedder status:', e);
            }
        },

        /** A rebuild refused: the saved model runs only after a restart (reembed.RestartFirst). */
        embedderRestartFirstText(data) {
            return _k('settings.embedder_rebuild_restart_first',
                '{saved} is saved, but {running} is still running. Restart the server first, then rebuild: a rebuild now would re-embed with the old model.',
                { saved: (data && data.saved) || '', running: (data && data.running) || '' });
        },

        /** The profile this server runs ('standard' / 'light'), '' for a model of the operator's own. */
        embedderCurrentProfile() {
            const cur = (this.embedderProfiles || []).find(p => p.current);
            return cur ? cur.name : '';
        },

        /** The profile saved and waiting for the restart, '' when none waits. */
        embedderSavedProfile() {
            const saved = (this.embedderProfiles || []).find(p => p.saved);
            return saved ? saved.name : '';
        },

        /** The size the next start runs: the one saved, else the one running. */
        embedderNextProfile() {
            return this.embedderSavedProfile() || this.embedderCurrentProfile();
        },

        embedderProfileName(name) {
            return name === 'light'
                ? _k('settings.embedder_profile_light', 'Light (for smaller PCs)')
                : _k('settings.embedder_profile_standard', 'Standard (best quality)');
        },

        /** Gigabytes as the report prints them: one decimal from 1 GB, two below (0.22). */
        _embedderGb(n) {
            const value = Number(n) || 0;
            const fmt = window.KazmaFormat;
            const size = fmt ? fmt.number(value, { maximumFractionDigits: value >= 1 ? 1 : 2 }) : String(n);
            return _k('settings.embedder_gb', '{size} GB', { size: size });
        },

        /** "About 2.5 GB of memory, 2.3 GB to download": measured, not a card's figure. */
        embedderProfileCost(p) {
            return _k('settings.embedder_profile_cost', 'About {ram} of memory, {disk} to download.',
                { ram: this._embedderGb(p.ram_gb), disk: this._embedderGb(p.disk_gb) });
        },

        embedderProfileWhat(p) {
            return p.name === 'light'
                ? _k('settings.embedder_profile_light_what', 'For a PC with little memory. It finds somewhat fewer memories than Standard, most of all in Arabic, and shows more unrelated ones beside them.')
                : _k('settings.embedder_profile_standard_what', 'The model Kazma has used so far: the best at finding memories, in English and in Arabic.');
        },

        /** The machine's suggestion, and why, in the page's language. */
        embedderSuggestionText() {
            const s = this.embedderSuggestion;
            if (!s) return '';
            const name = this.embedderProfileName(s.profile);
            const vars = { name: name, ram: this._embedderGb(s.ram_gb), need: this._embedderGb(s.standard_ram_gb),
                           cores: window.KazmaFormat ? window.KazmaFormat.number(s.cpu_count || 0) : String(s.cpu_count || 0) };
            if (s.reason === 'low_ram') {
                return _k('settings.embedder_suggest_low_ram', 'Suggested for this PC: {name}. It has {ram} of memory, and the standard model needs about {need} of it.', vars);
            }
            if (s.reason === 'no_gpu_few_cores') {
                return _k('settings.embedder_suggest_no_gpu_few_cores', 'Suggested for this PC: {name}. It has no graphics card the model can use, and its processor core count is {cores}, so the standard model would be slow here.', vars);
            }
            if (s.reason === 'enough') {
                return _k('settings.embedder_suggest_enough', 'Suggested for this PC: {name}. It has {ram} of memory, enough for the standard model.', vars);
            }
            return _k('settings.embedder_suggest_unknown', "This PC's memory could not be read, so nothing is suggested: Standard is the default.", vars);
        },

        /** A duration in the page's language: Intl's own unit words, never an English one glued on. */
        _embedderDuration(seconds) {
            const s = Math.max(1, Math.round(Number(seconds) || 0));
            const minutes = Math.round(s / 60);
            const value = minutes >= 1 ? minutes : s;
            const opts = { style: 'unit', unit: minutes >= 1 ? 'minute' : 'second', unitDisplay: 'long' };
            const fmt = window.KazmaFormat;
            if (fmt) return fmt.number(value, opts);
            return new Intl.NumberFormat(window.KAZMA_LANG || 'en', opts).format(value);
        },

        /** What switching to the picked size does, said before the switch: one line a consequence. */
        embedderSwitchWarning() {
            const p = (this.embedderProfiles || []).find(x => x.name === this.embedderProfileChoice);
            if (!p) return [];
            const fmt = window.KazmaFormat;
            const lines = [];
            if (p.rebuild_rows === 0) {
                lines.push(_k('settings.embedder_switch_nothing_stored', 'No memory is stored with another model, so nothing needs re-embedding. The new model is used after a restart.'));
            } else if (p.rebuild_rows == null) {
                lines.push(_k('settings.embedder_switch_rows_unknown', 'Switching re-embeds every stored memory with the new model; how many could not be counted. Until a memory is re-embedded, Kazma finds it by its words only.'));
            } else {
                lines.push(_k('settings.embedder_switch_warning',
                    'Switching re-embeds every stored memory with the new model ({rows}): about {time} on a fast desktop, longer on a slower PC. Until a memory is re-embedded, Kazma finds it by its words only.',
                    { rows: window.kazmaCount('settings.embedder_rows_here', p.rebuild_rows,
                                             { n: fmt ? fmt.number(p.rebuild_rows) : String(p.rebuild_rows) }),
                      time: this._embedderDuration(p.rebuild_s) }));
            }
            lines.push(_k('settings.embedder_switch_restart',
                'The switch applies after a restart; then press Rebuild embeddings, or maintenance moves the memories over a few at a time. A rebuild before the restart is refused: it would re-embed with the old model.'));
            if (p.downloaded === false) {
                lines.push(_k('settings.embedder_switch_download',
                    'The new model is not on this PC yet: the first start after the switch downloads it ({disk}), and meaning search waits until it has.',
                    { disk: this._embedderGb(p.disk_gb) }));
            }
            lines.push(_k('settings.embedder_switch_knowledge',
                "The Knowledge Library starts its documents over in the new model's space: its meaning search is off until it has re-embedded them, which it does on its own."));
            if (this.embedderPgvectorTable) {
                lines.push(_k('settings.embedder_switch_pgvector',
                    "Memory's vectors in Postgres (the pgvector table {table}) keep the old size, so remote vector search stops (dimension mismatch) until Settings → Memory names a new table and the memories are rebuilt.",
                    { table: this.embedderPgvectorTable }));
            }
            return lines;
        },

        /** Save the picked size: its model and dimension, the same embedding.* keys. Never silent. */
        async switchEmbedderProfile() {
            const name = this.embedderProfileChoice;
            if (!name || name === this.embedderNextProfile()) return;
            const ok = await window.kazmaConfirm({
                title: _k('settings.embedder_switch_title', 'Switch to {name}?', { name: this.embedderProfileName(name) }),
                message: this.embedderSwitchWarning().join(' '),
                confirmText: _k('settings.embedder_switch_confirm', 'Switch'),
                danger: true,
            });
            if (!ok) return;
            this.embedderProfileSaving = true;
            try {
                const resp = await fetch('/api/settings/embedder', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify({ profile: name }),
                });
                const data = await resp.json();
                if (!resp.ok || data.status === 'error' || data.ok === false) {
                    showToast(data.error || _k('settings.agentjs.save_failed_2', 'Save failed'), 'error');
                } else {
                    showToast(_k('settings.embedder_switch_saved', 'Saved. Restart the server to use the new model, then press Rebuild embeddings to re-embed the memories.'), 'success');
                    this.loadEmbedder();
                }
            } catch (e) {
                showToast(_k('settings.agentjs.save_failed', 'Save failed: ') + e.message, 'error');
            }
            this.embedderProfileSaving = false;
        },

        applyEmbedderPreset() {
            const preset = this.embedderPresets.find(p => p.model === this.embedder._preset);
            if (preset) {
                this.embedder.model = preset.model;
                this.embedder.dim = preset.dim;
            }
        },

        async saveEmbedder() {
            if (!this.embedder.model || !String(this.embedder.model).trim()) {
                showToast(_k('settings.agentjs.model_is_required', 'Model is required'), 'error');
                return;
            }
            this.embedderSaving = true;
            try {
                const resp = await fetch('/api/settings/embedder', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify(this.embedder),
                });
                const data = await resp.json();
                if (!resp.ok || data.status === 'error' || data.ok === false) {
                    showToast(data.error || _k('settings.agentjs.save_failed_2', 'Save failed'), 'error');
                } else {
                    showToast(_k('settings.agentjs.embedder_settings_saved_restart_the', 'Embedder settings saved. Restart the server to apply.'), 'success');
                    this.loadEmbedder();
                }
            } catch (e) {
                showToast(_k('settings.agentjs.save_failed', 'Save failed: ') + e.message, 'error');
            }
            this.embedderSaving = false;
        },

        async rebuildEmbeddings() {
            const ok = await window.kazmaConfirm({
                title: _k('settings.agentjs.rebuild_embeddings', 'Rebuild embeddings?'),
                message: _k('settings.agentjs.all_memory_rows_not_in', 'All memory rows not in the current vector space will be re-encoded with the active model. This runs in the background and can take a while for large stores. A backup is created automatically first.'),
                danger: true,
            });
            if (!ok) return;
            this.embedderRebuilding = true;
            try {
                const resp = await fetch('/api/settings/embedder/rebuild', {
                    method: 'POST',
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                });
                const data = await resp.json();
                if (data.status === 'ok') {
                    showToast(_k('settings.agentjs.rebuild_started_in_the_background', 'Rebuild started in the background.'), 'success');
                    this.startEmbedderRebuildPoll();
                } else if (data.status === 'already') {
                    showToast(_k('settings.agentjs.a_rebuild_is_already_running', 'A rebuild is already running.'), 'info');
                    this.startEmbedderRebuildPoll();
                } else if (data.status === 'restart_first') {
                    showToast(this.embedderRestartFirstText(data), 'error');
                } else {
                    showToast(data.detail || _k('settings.agentjs.failed_to_start_rebuild', 'Failed to start rebuild'), 'error');
                }
            } catch (e) {
                showToast(_k('settings.agentjs.rebuild_failed_to_start', 'Rebuild failed to start: ') + e.message, 'error');
            }
            this.embedderRebuilding = false;
        },

        startEmbedderRebuildPoll() {
            if (this._embedderPollTimer) clearInterval(this._embedderPollTimer);
            this._embedderPollTimer = setInterval(async () => {
                try {
                    const status = await this._fetch('/api/settings/embedder/rebuild');
                    if (status) this.embedderRebuildStatus = status;
                    if (status && status.state !== 'running') {
                        clearInterval(this._embedderPollTimer);
                        this._embedderPollTimer = null;
                        this.loadEmbedder(); // refresh DB composition
                        if (status.state === 'done') {
                            showToast(_k('settings.agentjs.embedding_rebuild_complete', 'Embedding rebuild complete.'), 'success');
                        } else if (status.state === 'error') {
                            showToast(_k('settings.agentjs.embedding_rebuild_failed', 'Embedding rebuild failed: ') + (status.error || _k('settings.agentjs.unknown_error', 'unknown error')), 'error');
                        }
                    }
                } catch (e) { /* server still up, keep polling */ }
            }, 3000);
        },

        activeEmbedderClass() {
            if (this.embedderStatus.active && this.embedderStatus.active.class) {
                return this.embedderStatus.active.class.replace('Embedder', '');
            }
            return '—';
        },

        embedderRestartNeeded() {
            const cfg = this.embedderStatus.config || {};
            const active = this.embedderStatus.active;
            if (!active) return true; // singleton not instantiated yet — restart harmless
            const modelMatch = !active.model || active.model === (cfg.model || '');
            const dimMatch = active.dim == cfg.dim;
            return !(modelMatch && dimMatch);
        },

        embedderDbVersions() {
            const db = this.embedderStatus.db || {};
            const versions = new Set([...Object.keys(db.episodes || {}), ...Object.keys(db.beliefs || {})]);
            return [...versions].map(v => ({
                version: v,
                episodes: (db.episodes || {})[v] || 0,
                beliefs: (db.beliefs || {})[v] || 0,
            })).sort((a, b) => (b.episodes + b.beliefs) - (a.episodes + a.beliefs));
        },

        rebuildPercent() {
            const total = this.embedderRebuildStatus.total || 0;
            if (!total) return 0;
            return Math.min(100, Math.round((this.embedderRebuildStatus.done / total) * 100));
        },

        /** Turn-completion desktop notifications (Turn Delivery V2 P4). */
        async loadTurnNotify() {
            try {
                const data = await this._fetch('/api/notifications/turn-complete');
                if (data && typeof data.enabled === 'boolean') {
                    this.turnNotify = { enabled: data.enabled };
                    // Mirror so already-open chat tabs pick up the operator
                    // value without a reload.
                    try {
                        localStorage.setItem('kazma.notifyOnComplete', data.enabled ? '1' : '0');
                    } catch (e) { /* ignore */ }
                }
            } catch (e) {
                console.error('[Settings] Failed to load turn notification setting:', e);
            }
        },

        async saveTurnNotify() {
            this.turnNotifySaving = true;
            try {
                const enabled = !!this.turnNotify.enabled;
                const resp = await fetch('/api/settings/single', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify({
                        key: 'notifications.turn_complete',
                        value: enabled ? '1' : '0',
                        category: 'notifications',
                    }),
                });
                const data = await resp.json();
                if (!resp.ok || data.status === 'error' || data.ok === false) {
                    showToast(data.error || _k('settings.agentjs.save_failed_2', 'Save failed'), 'error');
                } else {
                    try {
                        localStorage.setItem('kazma.notifyOnComplete', enabled ? '1' : '0');
                    } catch (e) { /* ignore */ }
                    showToast(_k('settings.agentjs.notification_preference_saved', 'Notification preference saved.'), 'success');
                }
            } catch (e) {
                showToast(_k('settings.agentjs.save_failed', 'Save failed: ') + e.message, 'error');
            }
            this.turnNotifySaving = false;
        },

        async loadTimeTravel() {            try {
                const data = await this._fetch('/api/settings/time_travel');
                if (!data) return;
                const store = data.store || {};
                this.timeTravel = {
                    max_snapshots: store.max_snapshots != null ? Number(store.max_snapshots) : 50,
                    retention_days: store.retention_days != null ? Number(store.retention_days) : 30,
                    auto_maintain: store.auto_maintain != null ? Boolean(store.auto_maintain) : true,
                };
                this.timeTravelEffective = data.effective != null ? Number(data.effective) : 50;
            } catch (e) {
                console.error('[Settings] Failed to load time travel settings:', e);
            }
        },

        timeTravelRestartNeeded() {
            return Number(this.timeTravel.max_snapshots) !== Number(this.timeTravelEffective);
        },

        async saveTimeTravel() {
            const n = Number(this.timeTravel.max_snapshots);
            if (!n || n < 1) {
                showToast(_k('settings.agentjs.snapshots_per_thread_must_be', 'Snapshots per thread must be at least 1'), 'error');
                return;
            }
            const rd = Number(this.timeTravel.retention_days);
            if (!rd || rd < 1) {
                showToast(_k('settings.agentjs.retention_days_must_be_at', 'Retention days must be at least 1'), 'error');
                return;
            }
            this.timeTravelSaving = true;
            try {
                const resp = await fetch('/api/settings/time_travel', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify({ max_snapshots: n, retention_days: rd, auto_maintain: !!this.timeTravel.auto_maintain }),
                });
                const data = await resp.json();
                if (!resp.ok || data.status === 'error' || data.ok === false) {
                    showToast(data.error || _k('settings.agentjs.save_failed_2', 'Save failed'), 'error');
                } else {
                    showToast(_k('settings.agentjs.time_travel_settings_saved_restart', 'Time travel settings saved. Restart the server to apply.'), 'success');
                }
            } catch (e) {
                showToast(_k('settings.agentjs.save_failed', 'Save failed: ') + e.message, 'error');
            }
            this.timeTravelSaving = false;
        },

        /* What the browser thinks you are in — offered, never imposed. */
        browserTimezone() {
            try {
                return Intl.DateTimeFormat().resolvedOptions().timeZone || '';
            } catch (e) {
                return '';
            }
        },

        useBrowserTimezone() {
            const tz = this.browserTimezone();
            if (tz) {
                this.cronTz.value = tz;
                this.cronTzPreview();
            }
        },

        /* Show the current time in the chosen zone, as it is typed.
         *
         * The zone NAME does not tell you whether you picked the right one;
         * the clock does. It also turns an invalid entry into immediate
         * feedback rather than a 400 discovered on save -- the backend
         * still rejects bad zones, this just stops you getting there. */
        cronTzPreview() {
            const tz = String(this.cronTz.value || '').trim();
            this.cronTzNow = '';
            this.cronTzOffset = '';
            this.cronTzError = false;
            if (!tz) return;
            try {
                const now = new Date();
                this.cronTzNow = new Intl.DateTimeFormat(
                    document.documentElement.lang || 'en',
                    { timeZone: tz, dateStyle: 'medium', timeStyle: 'short' },
                ).format(now);
                const parts = new Intl.DateTimeFormat('en', {
                    timeZone: tz, timeZoneName: 'shortOffset',
                }).formatToParts(now);
                const off = parts.find(p => p.type === 'timeZoneName');
                this.cronTzOffset = off ? off.value : '';
            } catch (e) {
                this.cronTzError = true;
            }
        },

        async loadCronTimezone() {
            try {
                const data = await this._fetch('/api/settings/cron-timezone');
                if (!data) return;
                this.cronTz = {
                    value: String(data.timezone || 'UTC'),
                    source: String(data.source || 'default'),
                };
                this.cronTzPreview();
            } catch (e) {
                console.error('[Settings] Failed to load schedule timezone:', e);
            }
        },

        async saveCronTimezone() {
            const value = String(this.cronTz.value || '').trim();
            if (!value) return;
            this.cronTzSaving = true;
            try {
                const resp = await fetch('/api/settings/single', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify({ key: 'cron.timezone', value: value }),
                });
                if (!resp.ok) {
                    let detail = 'Save failed';
                    try {
                        const err = await resp.json();
                        detail = err.detail || detail;
                    } catch (e0) { /* non-JSON body */ }
                    showToast(detail, 'error');
                    this.cronTzSaving = false;
                    return;
                }
                // A 200 that says {"ok": false} is a refusal too (KB-S10).
                const saved = await resp.json().catch(function() { return {}; });
                if (saved && (saved.ok === false || saved.status === 'error')) {
                    showToast(saved.error || saved.detail || window.t('settings.cron_tz_save_failed'), 'error');
                    this.cronTzSaving = false;
                    return;
                }
                await this.loadCronTimezone();
                showToast(window.t('settings.cron_tz_saved'), 'success');
            } catch (e) {
                showToast(window.t('settings.cron_tz_save_failed') + ': ' + e.message, 'error');
            }
            this.cronTzSaving = false;
        },
        };
    };
})(typeof window !== "undefined" ? window : globalThis);
