/** Settings mixin: hub — providers, models, hub providers/connectors/profiles */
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
    root.KazmaSettingsMixins.hub = function () {
        return {
        // NOTE: a second, complete provider CRUD path used to live here —
        // loadProviders / openAddProvider / applyProviderPreset / saveProvider
        // / deleteProvider / toggleProvider / testProvider, all against
        // /api/settings/providers. No template bound to any of it; the page
        // runs entirely on the hub* functions below, which call
        // /api/providers. It was found while tracing which route the Test
        // button reaches — the same duplication that had already cost this
        // refactor a phase shipped into the wrong endpoint. Deleted rather
        // than left as a second thing to keep in step.

        async fetchModels() {
            if (!this.currentModel.base_url) { showToast(_k('settings.hub.enter_a_base_url_first', 'Enter a base URL first'), 'error'); return; }
            this.fetchingModels = true;
            try {
                const data = await ModelsManager.discover(this.modelProvider, this.currentModel.base_url, this.currentModel.api_key);
                if (data.error) {
                    showToast(data.error, 'error');
                } else if (data.models && data.models.length) {
                    this.availableModels = data.models;
                    showToast(_k('settings.hub.models_found', 'Models found: {n}', { n: data.models.length }), 'success');
                } else {
                    showToast(_k('settings.hub.no_models_returned_check_your', 'No models returned. Check your API key.'), 'error');
                }
            } catch (e) {
                showToast(_k('settings.hub.fetch_failed', 'Fetch failed: ') + e.message, 'error');
            }
            this.fetchingModels = false;
        },

        onProviderChange() {
            const preset = ProvidersManager.getPreset(this.modelProvider);
            if (preset) this.currentModel.base_url = preset.base_url;
            this.availableModels = [];
        },

        async saveModel() {
            this.saving = true;
            const updates = Object.entries(this.currentModel).map(([k, v]) => ({
                key: 'llm.' + k, value: v, category: 'model'
            }));
            try {
                await window.kazmaSave('/api/settings', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify(updates),
                });
                // Reconfigure the live LLM provider so subsequent chat
                // requests use the new model/base_url/api_key (Bug 3 fix).
                try {
                    await window.kazmaSave('/api/provider/switch', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                        body: JSON.stringify({
                            provider: this.modelProvider || 'custom',
                            base_url: this.currentModel.base_url,
                            model: this.currentModel.model,
                            api_key: this.currentModel.api_key,
                        }),
                    });
                } catch (switchErr) {
                    console.warn('[Settings] provider/switch failed:', switchErr);
                }

                // If a profile name was entered, save as a named profile
                if (this.profileName && this.profileName.trim()) {
                    await this.saveModelProfile();
                }

                showToast(_k('settings.hub.model_settings_saved', 'Model settings saved'), 'success');
            } catch (e) {
                showToast(_k('settings.hub.save_failed', 'Save failed'), 'error');
            }
            this.saving = false;
        },

        async testModel() {
            this.testing = true;
            this.testResult = null;
            if (!this.currentModel.model) {
                this.testResult = { success: false, error: 'Enter a model name first' };
                this.testing = false;
                return;
            }
            try {
                const resp = await fetch('/api/settings/test-model', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify(this.currentModel),
                });
                this.testResult = await resp.json();
            } catch (e) {
                this.testResult = { success: false, error: e.message };
            }
            this.testing = false;
        },

        async saveModelDefault(taskType) {
            await ModelsManager.setDefault(taskType, this.modelDefaults[taskType]);
            showToast(_k('settings.hub.default_set', 'Default for "{task}" set to {model}', { task: taskType, model: this.modelDefaults[taskType] }), 'success');
        },

        async saveModelProfile() {
            const name = (this.profileName || '').trim();
            if (!name) { showToast(_k('settings.hub.enter_a_profile_name', 'Enter a profile name'), 'error'); return; }
            try {
                const resp = await fetch('/api/models/saved', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify({
                        name: name,
                        base_url: this.currentModel.base_url || '',
                        api_key: this.currentModel.api_key || '',
                        model: this.currentModel.model || '',
                        provider: this.modelProvider || 'custom',
                    }),
                });
                const result = await resp.json();
                if (result.error) {
                    showToast(result.error, 'error');
                    return;
                }
                this.profileName = '';
                await this.loadSavedModels();
                showToast(_k('settings.hub.profile_saved', 'Profile "{name}" saved', { name: name }), 'success');
            } catch (e) {
                showToast(_k('settings.hub.failed_to_save_profile', 'Failed to save profile: ') + e.message, 'error');
            }
        },

        async deleteModelProfile(name) {
            if (!(await window.kazmaConfirm({
                title: _k('settings.hub.delete_profile', 'Delete profile'),
                message: _k('settings.hub.delete_profile_message', 'Delete profile "{name}"? This cannot be undone.', { name: name }),
                confirmText: _k('settings.hub.delete', 'Delete'),
                danger: true,
            }))) return;
            try {
                await window.kazmaSave(`/api/models/saved/${encodeURIComponent(name)}`, { method: 'DELETE' });
                await this.loadSavedModels();
                showToast(_k('settings.hub.profile_deleted', 'Profile "{name}" deleted', { name: name }), 'success');
            } catch (e) {
                showToast(_k('settings.hub.failed_to_delete_profile', 'Failed to delete profile: ') + e.message, 'error');
            }
        },

        async loadSavedModels() {
            const saved = await this._fetch('/api/models/saved');
            if (Array.isArray(saved)) this.savedModels = saved;
        },


        async runModelComparison() {
            if (!this.comparePrompt || this.compareModels.length === 0) {
                showToast(_k('settings.hub.enter_a_prompt_and_select', 'Enter a prompt and select models'), 'error');
                return;
            }
            this.comparing = true;
            try {
                this.compareResults = await ModelsManager.compare(this.comparePrompt, this.compareModels);
            } catch (e) {
                showToast(_k('settings.hub.comparison_failed', 'Comparison failed: ') + e.message, 'error');
            }
            this.comparing = false;
        },

        async refreshGateway() {
            this.saving = true;
            try {
                const resp = await fetch('/api/gateway/refresh-adapters', { method: 'POST' });
                const data = await resp.json();
                if (resp.ok) {
                    const running = data.adapters_count || 0;
                    showToast(running
                        ? window.kazmaCount('settings.hub.gateway_refreshed', running, { names: (data.adapters || []).join(', ') })
                        : _k('settings.hub.gateway_refreshed_none', 'Gateway refreshed — no adapters are running'), 'success');
                } else {
                    showToast(_k('settings.hub.gateway_refresh_failed', 'Gateway refresh failed: ') + window.kazmaErrorText(data, resp.statusText), 'error');
                }
            } catch (e) {
                showToast(_k('settings.hub.gateway_refresh_failed', 'Gateway refresh failed: ') + e.message, 'error');
            }
            this.saving = false;
        },

        // The timed fetch returns null for an abort, a refused response or
        // unreadable JSON. Only an array can establish a count (including 0).
        listFailed: {},
        listRequests: {},
        async _loadList(key, request, setLoaded, select = data => data) {
            // A tab change or a save can start another read before this one ends.
            this.listRequests[key] = request;
            const data = await request;
            if (this.listRequests[key] !== request) return;
            this.listRequests[key] = null;
            const rows = data && select(data);
            const loaded = Array.isArray(rows);
            if (loaded) this[key] = rows;
            // Drop obsolete rows after a failed refresh. A cleared buffer is
            // never a successful empty result.
            else if (this[key].length) this[key] = [];
            setLoaded(loaded);
            this.listFailed[key] = !loaded;
        },

        async loadHubProviders() {
            await this._loadList('hubProviders', this._fetch('/api/providers'),
                loaded => { this.hubProvidersLoaded = loaded; }, raw => {
                if (!Array.isArray(raw) || !raw.every(p => p && typeof p.name === 'string' && p.name.trim())) return null;
                // Carry test results across the reload that Toggle/Discover
                // trigger — otherwise pressing any other button on the card
                // erases the answer the operator just asked for.
                const previous = Object.create(null);
                (this.hubProviders || []).forEach(function (p) {
                    if (p && p._test) previous[p.name] = p._test;
                });
                // Normalize so Alpine x-for always gets string arrays
                return raw.map(function (p) {
                    if (previous[p.name]) p._test = previous[p.name];
                    var disc = p.discovered_models;
                    if (!Array.isArray(disc)) disc = [];
                    p.discovered_models = disc.map(function (m) {
                        if (m && typeof m === 'object') return String(m.id || m.name || m);
                        return String(m);
                    }).filter(Boolean);
                    if (!Array.isArray(p.selected_models)) p.selected_models = [];
                    if (p._modelQuery === undefined) p._modelQuery = '';
                    return p;
                });
            });
        },

        async loadHubConnectors() {
            await this._loadList('hubConnectors', this._fetch('/api/connectors'),
                loaded => { this.hubConnectorsLoaded = loaded; });
        },

        async loadAdapterRouting() {
            // Delivery & Routing card v4 (2026-09-03): the connector state
            // loads from /api/connectors — the SAME source the old
            // per-platform cards used (token masked ****XXXX, extras +
            // enabled included) — so the card shows exactly what the old
            // dialogs showed. Destinations + selectors come from the
            // settings snapshot; the group route from the output target.
            try {
                const [data, connectors] = await Promise.all([
                    this._fetch('/api/settings'),
                    this._fetch('/api/connectors'),
                ]);
                if (!data) return;
                const byName = {};
                for (const c of (Array.isArray(connectors) ? connectors : [])) {
                    byName[c.name] = c;
                }
                const conn = data.connectors || {};
                const notif = data.notifications || {};
                // get_all() groups FULL dotted keys under the category
                // (data.notifications['notifications.ops.channels']); read
                // that shape first, with a prefix-stripped fallback. v2–v4
                // read the stripped shape only, so every routing checkbox
                // and chat-id field silently reset after each save.
                const grouped = (section, prefix, key) => {
                    if (section[key] !== undefined) return section[key];
                    const short = key.startsWith(prefix + '.')
                        ? key.slice(prefix.length + 1) : key;
                    return section[short];
                };
                let swarmRoutes = grouped(notif, 'notifications', 'notifications.swarm.routes');
                if (typeof swarmRoutes === 'string') {
                    swarmRoutes = swarmRoutes.split(',').map(x => x.trim()).filter(Boolean);
                }
                const r = this.adapterRouting;
                const ex = (name, key) => String(((byName[name] || {}).extras || {})[key] || '');
                r.tgToken = String((byName.telegram || {}).token || '');
                r.tgEnabled = (byName.telegram || {}).enabled !== false;
                r.tgAllowed = ex('telegram', 'allowed_users');
                r.discordToken = String((byName.discord || {}).token || '');
                r.discordEnabled = (byName.discord || {}).enabled !== false;
                r.discordGuild = ex('discord', 'guild_id');
                r.discordAllowed = ex('discord', 'allowed_users');
                r.slackToken = String((byName.slack || {}).token || '');
                r.slackAppToken = ex('slack', 'app_token');
                r.slackWorkspace = ex('slack', 'workspace');
                r.slackAllowed = ex('slack', 'allowed_users');
                r.slackEnabled = (byName.slack || {}).enabled !== false;
                r.waToken = String((byName.whatsapp || {}).token || '');
                r.waEnabled = (byName.whatsapp || {}).enabled !== false;
                r.waPhoneId = ex('whatsapp', 'phone_number_id');
                r.waAppSecret = ex('whatsapp', 'app_secret');
                r.waVerifyToken = ex('whatsapp', 'verify_token');
                r.waAllowed = ex('whatsapp', 'allowed_users');
                // The address Meta must call: the server's public one (KAZMA_PUBLIC_URL).
                r.waWebhook = String((byName.whatsapp || {}).endpoint || '');
                r.tgMainChat = String(grouped(conn, 'connectors', 'connectors.telegram.swarm_chat_id') || '');
                r.discordChannel = String(grouped(conn, 'connectors', 'connectors.discord.swarm_channel_id') || '');
                r.slackChannel = String(grouped(conn, 'connectors', 'connectors.slack.swarm_channel_id') || '');
                r.swarmRoutes = Array.isArray(swarmRoutes) ? swarmRoutes : [];
                // Group route lives in swarm.output_target (masked token).
                r.tgGroupChat = '';
                r.tgGroupToken = '';
                r.tgGroupEnabled = false;
                try {
                    const t = await this._fetch('/api/swarm/output-target');
                    const ot = (t && t.output_target) || {};
                    r.tgGroupChat = ot.chat_id != null ? String(ot.chat_id) : '';
                    r.tgGroupToken = ot.bot_token === '***' ? '***' : (ot.bot_token || '');
                    r.tgGroupEnabled = !!ot.enabled && !!ot.chat_id;
                } catch (eGrp) { /* group route not configured */ }
                // Snapshot for dirty-checking: Save only writes what changed
                // (and only restarts the platform adapters when credentials
                // actually changed — refresh takes seconds and used to run
                // on EVERY save, even routing-only ones).
                this.adapterRoutingSnapshot = JSON.stringify(this._routingDiffable());
            } catch (e) {
                console.error('[Hub] Failed to load adapter routing:', e);
            }
        },

        _routingDiffable() {
            // The comparable state of the card: everything Save would write.
            const r = this.adapterRouting;
            return {
                tgToken: String(r.tgToken || ''),
                tgEnabled: !!r.tgEnabled,
                tgAllowed: String(r.tgAllowed || '').trim(),
                tgMainChat: String(r.tgMainChat || '').trim(),
                tgGroupEnabled: !!(r.tgGroupEnabled && String(r.tgGroupChat || '').trim()),
                tgGroupChat: String(r.tgGroupChat || '').trim(),
                tgGroupToken: String(r.tgGroupToken || ''),
                discordToken: String(r.discordToken || ''),
                discordEnabled: !!r.discordEnabled,
                discordGuild: String(r.discordGuild || '').trim(),
                discordAllowed: String(r.discordAllowed || '').trim(),
                discordChannel: String(r.discordChannel || '').trim(),
                slackToken: String(r.slackToken || ''),
                slackAppToken: String(r.slackAppToken || ''),
                slackEnabled: !!r.slackEnabled,
                slackWorkspace: String(r.slackWorkspace || '').trim(),
                slackAllowed: String(r.slackAllowed || '').trim(),
                slackChannel: String(r.slackChannel || '').trim(),
                waToken: String(r.waToken || ''),
                waEnabled: !!r.waEnabled,
                waPhoneId: String(r.waPhoneId || '').trim(),
                waAppSecret: String(r.waAppSecret || ''),
                waVerifyToken: String(r.waVerifyToken || ''),
                waAllowed: String(r.waAllowed || '').trim(),
                swarmRoutes: [...(r.swarmRoutes || [])].sort(),
            };
        },

        _routingChanged(prev, curr, key) {
            return JSON.stringify(prev[key]) !== JSON.stringify(curr[key]);
        },

        toggleRoutingList(list, item, checked) {
            if (!Array.isArray(list)) return;
            const idx = list.indexOf(item);
            if (checked && idx === -1) list.push(item);
            if (!checked && idx !== -1) list.splice(idx, 1);
        },

        _connectorPayloadFor(name) {
            // Build the {name, token, enabled, extras} body the old
            // per-platform dialogs POSTed — masked values are sent back
            // as-is and the server preserves the stored secret.
            const r = this.adapterRouting;
            if (name === 'telegram') {
                return {
                    name, token: String(r.tgToken || ''), enabled: !!r.tgEnabled,
                    extras: { allowed_users: String(r.tgAllowed || '').trim() },
                };
            }
            if (name === 'discord') {
                return {
                    name, token: String(r.discordToken || ''), enabled: !!r.discordEnabled,
                    extras: {
                        guild_id: String(r.discordGuild || '').trim(),
                        allowed_users: String(r.discordAllowed || '').trim(),
                    },
                };
            }
            if (name === 'whatsapp') {
                return {
                    name, token: String(r.waToken || '').trim(), enabled: !!r.waEnabled,
                    extras: {
                        phone_number_id: String(r.waPhoneId || '').trim(),
                        app_secret: String(r.waAppSecret || '').trim(),
                        verify_token: String(r.waVerifyToken || '').trim(),
                        allowed_users: String(r.waAllowed || '').trim(),
                    },
                };
            }
            if (name === 'slack') {
                return {
                    name, token: String(r.slackToken || ''), enabled: !!r.slackEnabled,
                    extras: {
                        app_token: String(r.slackAppToken || ''),
                        workspace: String(r.slackWorkspace || '').trim(),
                        allowed_users: String(r.slackAllowed || '').trim(),
                    },
                };
            }
            return null;
        },

        async saveAdapterRouting() {
            // Diff-driven save (2026-09-04): only the CHANGED values are
            // written. The server rebuilds a platform's adapter when its
            // token or switch changed, in the background, so the Save button
            // never sits grayed while a platform reconnects.
            this.adapterRoutingSaving = true;
            try {
                const r = this.adapterRouting;
                const prev = {};
                try { Object.assign(prev, JSON.parse(this.adapterRoutingSnapshot || '{}')); } catch (eSnap) { /* empty */ }
                const curr = this._routingDiffable();
                const changed = (k) => this._routingChanged(prev, curr, k);
                const puts = [];
                const single = (key, value, category) => puts.push(fetch('/api/settings/single', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify({ key, value, category }),
                }));
                const connectorPut = (payload) => puts.push(fetch('/api/connectors', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify(payload),
                }));
                // Credential fields: the masked value round-trips unchanged —
                // the server preserves the stored secret; a typed value replaces.
                const secretChanged = (field) => {
                    const v = String(curr[field] || '');
                    return v !== '' && !v.startsWith('****') && v !== String(prev[field] || '');
                };

                // Platform connectors (POST /api/connectors — the endpoint the
                // old dialogs used: normalizes tokens, preserves masks, applies
                // allowlists live). Only platforms with actual changes.
                const platforms = [
                    {
                        name: 'telegram',
                        dirty: changed('tgToken') || changed('tgEnabled') || changed('tgAllowed'),
                        payload: () => ({
                            name: 'telegram',
                            token: secretChanged('tgToken') ? String(r.tgToken).trim() : String(r.tgToken || ''),
                            enabled: !!r.tgEnabled,
                            extras: { allowed_users: String(r.tgAllowed || '').trim() },
                        }),
                    },
                    {
                        name: 'discord',
                        dirty: changed('discordToken') || changed('discordEnabled') || changed('discordGuild') || changed('discordAllowed'),
                        payload: () => ({
                            name: 'discord',
                            token: String(r.discordToken || ''),
                            enabled: !!r.discordEnabled,
                            extras: {
                                guild_id: String(r.discordGuild || '').trim(),
                                allowed_users: String(r.discordAllowed || '').trim(),
                            },
                        }),
                    },
                    {
                        name: 'slack',
                        dirty: changed('slackToken') || changed('slackAppToken') || changed('slackEnabled') || changed('slackWorkspace') || changed('slackAllowed'),
                        payload: () => ({
                            name: 'slack',
                            token: String(r.slackToken || ''),
                            enabled: !!r.slackEnabled,
                            extras: {
                                app_token: String(r.slackAppToken || ''),
                                workspace: String(r.slackWorkspace || '').trim(),
                                allowed_users: String(r.slackAllowed || '').trim(),
                            },
                        }),
                    },
                    {
                        name: 'whatsapp',
                        dirty: ['waToken', 'waEnabled', 'waPhoneId', 'waAppSecret', 'waVerifyToken', 'waAllowed'].some(changed),
                        payload: () => this._connectorPayloadFor('whatsapp'),
                    },
                ];
                for (const p of platforms) {
                    if (!p.dirty) continue;
                    connectorPut(p.payload());
                }

                // Destinations + routing selectors.
                if (changed('tgMainChat')) single('connectors.telegram.swarm_chat_id', curr.tgMainChat, 'connectors');
                if (changed('discordChannel')) single('connectors.discord.swarm_channel_id', curr.discordChannel, 'connectors');
                if (changed('slackChannel')) single('connectors.slack.swarm_channel_id', curr.slackChannel, 'connectors');
                if (changed('swarmRoutes')) single('notifications.swarm.routes', (r.swarmRoutes || []).join(','), 'notifications');

                // Group route (swarm.output_target) — only when it changed.
                if (changed('tgGroupEnabled') || changed('tgGroupChat') || changed('tgGroupToken')) {
                    if (r.tgGroupEnabled && String(r.tgGroupChat || '').trim()) {
                        const payload = {
                            platform: 'telegram',
                            chat_id: String(r.tgGroupChat).trim(),
                            enabled: true,
                        };
                        const tok = String(r.tgGroupToken || '');
                        if (tok && tok !== '***' && !tok.startsWith('***')) {
                            payload.bot_token = tok.trim();
                        }
                        puts.push(fetch('/api/swarm/output-target', {
                            method: 'PUT',
                            headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                            body: JSON.stringify(payload),
                        }));
                    } else {
                        puts.push(fetch('/api/swarm/output-target', {
                            method: 'PUT',
                            headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                            body: JSON.stringify({ clear: true }),
                        }));
                    }
                }

                if (puts.length === 0) {
                    showToast(_k('settings.hub.nothing_to_save_no_changes', 'Nothing to save — no changes.'), 'info');
                    this.adapterRoutingSaving = false;
                    return;
                }
                const results = await Promise.all(puts);
                const bad = results.find(x => !x.ok);
                if (bad) throw new Error('HTTP ' + bad.status);
                // A 200 that says {"ok": false} is a refusal too (KB-S10).
                const bodies = await Promise.all(results.map(x => x.json().catch(() => null)));
                const refused = bodies.find(b => b && (b.ok === false || b.status === 'error'));
                if (refused) throw new Error(window.kazmaErrorText(refused, 'HTTP 200'));
                showToast(_k('settings.hub.saved', 'Saved.'), 'success');
                this.adapterRoutingSnapshot = JSON.stringify(curr);

                // No adapter refresh from here: the server applies a changed
                // token, switch or channel to the running adapter itself
                // (kazma_gateway.chat_adapters, 2026-10-01).
                this.loadAdapterRouting();
            } catch (e) {
                showToast(_k('settings.hub.save_failed_2', 'Save failed: ') + e.message, 'error');
            }
            this.adapterRoutingSaving = false;
        },

        async testRoute(name) {
            // Mirrors the old modal's test: save this platform's card state
            // first (the test runs against SAVED credentials), then run the
            // platform health check and show the result inline.
            if (!['telegram', 'discord', 'slack', 'whatsapp'].includes(name)) return;
            this.adapterRoutingTesting = name;
            this.adapterRoutingTest = null;
            try {
                const payload = this._connectorPayloadFor(name);
                if (payload) {
                    const saveResp = await fetch('/api/connectors', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                        body: JSON.stringify(payload),
                    });
                    if (!saveResp.ok) throw new Error('save failed (HTTP ' + saveResp.status + ')');
                }
                const resp = await fetch('/api/connectors/' + encodeURIComponent(name) + '/test', { method: 'POST' });
                const result = await resp.json();
                this.adapterRoutingTest = { name, ...result };
                showToast(result.success
                    ? _k('settings.hub.connection_test_ok', 'Connection test succeeded')
                    : _k('settings.hub.test_failed_error', 'Test failed: {error}', { error: result.error || '?' }),
                result.success ? 'success' : 'error');
            } catch (e) {
                this.adapterRoutingTest = { name, success: false, error: e.message };
                showToast(_k('settings.hub.test_failed', 'Test failed: ') + e.message, 'error');
            }
            this.adapterRoutingTesting = '';
        },

        connectorCheckTitle(key) {
            // The title of one check a platform Test made (its detail is the
            // server's own words, shown as written).
            const titles = {
                token: _k('settings.hub.check_token', 'Bot token'),
                message_text: _k('settings.hub.check_message_text', 'Message text'),
                servers: _k('settings.hub.check_servers', 'Servers'),
                channel: _k('settings.hub.check_channel', 'Delivery channel'),
                latest: _k('settings.hub.check_latest', 'Your latest message'),
                direct_message: _k('settings.hub.check_direct_message', 'Your direct messages'),
                receiving: _k('settings.hub.check_receiving', 'How messages arrive'),
                groups: _k('settings.hub.check_groups', 'Groups'),
                chat: _k('settings.hub.check_chat', 'Delivery chat'),
                group: _k('settings.hub.check_group', 'Group route'),
                app_token: _k('settings.hub.check_app_token', 'Socket Mode token'),
                scopes: _k('settings.hub.check_scopes', 'Permissions'),
                allowed: _k('settings.hub.check_allowed', 'Allowed users'),
                listening: _k('settings.hub.check_listening', 'Kazma is listening'),
                commands: _k('settings.hub.check_commands', 'Command registration'),
                app_secret: _k('settings.hub.check_app_secret', 'App secret'),
                webhook: _k('settings.hub.check_webhook', 'Webhook'),
                window: _k('settings.hub.check_window', '24-hour window'),
            };
            return titles[key] || key;
        },

        makeWhatsAppVerifyToken() {
            // A long random verify token for Meta's webhook setup: shown, and
            // copied so it can be pasted there before Save masks it.
            const bytes = new Uint8Array(24);
            window.crypto.getRandomValues(bytes);
            const token = Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('');
            this.adapterRouting.waVerifyToken = token;
            this.routingShow.waVerifyToken = true;
            // "Copied" only when it was; else copy_text.js shows it selected
            // (it is on the card too).
            return window.kazmaCopyText(token, {
                copied: false,
                title: _k('settings.hub.whatsapp_verify_token', 'Webhook verify token'),
            }).then((got) => {
                if (got.copied) showToast(_k('settings.hub.whatsapp_generated', "A verify token was made and copied. Paste it into Meta's webhook setup, then Save here."), 'info');
            });
        },

        connectorLinkOk(link) {
            // A check's link opens the platform's own app or site, nothing else.
            const s = String(link || '');
            return s.startsWith('https://discord.com/') || s.startsWith('https://slack.com/');
        },

        connectorLinkLabel(platform) {
            return platform === 'slack'
                ? _k('settings.hub.open_in_slack', 'Open this conversation in Slack')
                : _k('settings.hub.open_in_discord', 'Open this conversation in Discord');
        },

        // ── Model details (kazma_core.model_details), a model's price among them ──
        /** The Model details card (providers stage 3): every chat model,
         *  what is known about it and where from, the price a call is
         *  charged at, and the owner's overrides (kept as the form's strings
         *  until saved). A model's price is edited here since 2026-12-05:
         *  the Model prices card kept it apart, and the two disagreed. */
        async loadModelDetails() {
            this.modelDetailsFailed = false;
            const data = window.kazmaGetJson ? await window.kazmaGetJson('/api/settings/model-details') : null;
            if (!data) {
                this.modelDetailsFailed = true;
                return;
            }
            const str = (v) => (v === undefined || v === null ? '' : String(v));
            this.modelDetails = (data.models || []).map((m) => {
                const own = m.override || {};
                const override = {};
                for (const k of this.modelDetailFields()) override[k] = str(own[k]);
                // What was saved, to tell an unsaved change from it.
                return { ...m, _editing: false, override: override, _saved: JSON.stringify(override) };
            });
            this.modelDetailsCatalogAsOf = String(data.catalog_as_of || '');
            this.modelDetailsPriceMax = Number(data.price_max) || 1000;
            this.defaultModelRef = String(data.default || '');
            this.modelDetailsLoaded = true;
        },

        /** The fields the owner sets for a model, in the edit row's order. */
        modelDetailFields() {
            return ['context_window', 'max_output', 'vision', 'tools',
                'input_per_1m', 'cached_input_per_1m', 'output_per_1m'];
        },

        /** The install's default model (new chats, chat apps with no model of
         *  their own): the one switch, model and provider together. */
        async setDefaultModel(ref) {
            if (!ref) return;
            const previous = this.defaultModelRef;
            try {
                await window.kazmaSave('/api/settings/active_model', {
                    method: 'PUT',
                    body: { active_model: ref },
                });
                this.defaultModelRef = ref;
                document.dispatchEvent(new CustomEvent('model-changed', { detail: ref }));
                showToast(_k('settings.default_model_saved', 'Default model: {model}', { model: ref }), 'success');
            } catch (e) {
                this.defaultModelRef = previous;
                showToast(_k('settings.default_model_failed', 'The default model was not changed: ') + e.message, 'error');
            }
        },

        /** The Model details table's rows (2026-11-08: it listed every model
         *  of every working provider, OpenRouter's 425 among them, and was
         *  most of the page). A provider or words narrow it; otherwise "In
         *  use" lists the default, the models used in the last 30 days, those
         *  you changed and the one you are editing, and "All models" every
         *  one. The table scrolls under its own header. */
        shownModelDetails() {
            let rows = this.modelDetails || [];
            if (this.modelDetailsProvider) rows = rows.filter(m => m.provider === this.modelDetailsProvider);
            const words = String(this.modelDetailsQuery || '').toLowerCase().split(/\s+/).filter(Boolean);
            if (words.length) {
                rows = rows.filter(m => {
                    const text = (String(m.ref) + ' ' + String(m.provider_label || '')).toLowerCase();
                    return words.every(w => text.includes(w));
                });
            } else if (!this.modelDetailsShowAll && !this.modelDetailsProvider) {
                const short = rows.filter(m => m.ref === this.defaultModelRef || Number(m.used) > 0
                    || m._editing || this.modelDetailChanged(m));
                rows = short.length ? short : rows.slice(0, 10);
            }
            return this.sortedModelDetails(rows);
        },

        /** The rows in the column's order, or the tab's own: the default
         *  first, then the most used, then the ones you changed. A value not
         *  known sorts last whichever way. */
        sortedModelDetails(rows) {
            const key = this.modelDetailsSort;
            const dir = this.modelDetailsSortDir;
            const known = (v) => v !== null && v !== undefined && v !== '';
            const value = (m) => {
                if (key === 'model') return String(m.model || '').toLowerCase();
                if (key === 'window') return m.context_window;
                if (key === 'price') return m.price ? m.price.input : null;
                if (key === 'calls') return Number(m.used) || 0;
                return null;
            };
            const out = rows.slice();
            if (!key) {
                return out.sort((a, b) => (b.ref === this.defaultModelRef) - (a.ref === this.defaultModelRef)
                    || (Number(b.used) || 0) - (Number(a.used) || 0)
                    || this.modelDetailChanged(b) - this.modelDetailChanged(a));
            }
            return out.sort((a, b) => {
                const va = value(a), vb = value(b);
                if (!known(va) || !known(vb)) return known(va) ? -1 : (known(vb) ? 1 : 0);
                if (typeof va === 'string') return va.localeCompare(vb) * dir;
                return (va - vb) * dir;
            });
        },

        /** A column header's click: that column, then the other way, then
         *  the tab's own order. Numbers start with the largest. */
        sortModelDetails(key) {
            const first = key === 'model' ? 1 : -1;
            if (this.modelDetailsSort !== key) {
                this.modelDetailsSort = key;
                this.modelDetailsSortDir = first;
            } else if (this.modelDetailsSortDir === first) {
                this.modelDetailsSortDir = -first;
            } else {
                this.modelDetailsSort = '';
            }
        },

        modelDetailsSortMark(key) {
            if (this.modelDetailsSort !== key) return '';
            return this.modelDetailsSortDir > 0 ? ' ▲' : ' ▼';
        },

        modelDetailsAriaSort(key) {
            if (this.modelDetailsSort !== key) return 'none';
            return this.modelDetailsSortDir > 0 ? 'ascending' : 'descending';
        },

        /** The providers of the models, in the list's order, each with its
         *  models: the default model's choice and the provider filter. */
        modelDetailGroups() {
            const groups = [];
            const seen = {};
            for (const m of this.modelDetails || []) {
                const name = String(m.provider || String(m.ref).split(':')[0]);
                if (!seen[name]) {
                    seen[name] = { provider: name, label: String(m.provider_label || name), models: [] };
                    groups.push(seen[name]);
                }
                seen[name].models.push(m);
            }
            return groups;
        },

        /** A model's line in the default-model list: its name, and a mark
         *  when it is the default kept although its provider's location does
         *  not serve it (models/options.py `served`). */
        modelOptionLabel(m) {
            const name = String((m && m.model) || '');
            if (!m || m.served !== false) return name;
            return name + ' · ' + window.kazmaT('common.ui.model_not_served_here', "not served at this provider's location");
        },

        defaultModelDetail() {
            return (this.modelDetails || []).find(m => m.ref === this.defaultModelRef) || null;
        },

        /** The four numbers at the top of the tab. */
        modelDetailsStats() {
            const all = this.modelDetails || [];
            return {
                total: all.length,
                used: all.filter(m => Number(m.used) > 0).length,
                changed: all.filter(m => this.modelDetailChanged(m)).length,
                unpriced: all.filter(m => !m.price).length,
            };
        },

        /** True when the owner set any of this model's details. */
        modelDetailChanged(m) {
            const o = (m && m.override) || {};
            return this.modelDetailFields().some(k => String(o[k] || '').trim() !== '');
        },

        /** True while a row's values differ from what was saved. */
        modelDetailsDirty() {
            return (this.modelDetails || []).some(m => JSON.stringify(m.override) !== m._saved);
        },

        /** A table cell's value, short: the facts' sentences are the default
         *  model's, and the row reads by its column header. */
        modelDetailCell(m, field) {
            const num = (v) => (window.KazmaFormat ? window.KazmaFormat.number(v) : String(v));
            if (field === 'context_window' || field === 'max_output') return m[field] ? num(m[field]) : '—';
            if (field === 'calls') return Number(m.used) > 0 ? num(Number(m.used)) : '—';
            const p = m.price;
            if (!p) return _k('settings.models_cell_unknown', 'Not known');
            if (p.source === 'local') return _k('settings.model_details_free', 'Free (on your network)');
            return _k('settings.models_price_pair', 'in ${input} · out ${output}',
                { input: p.input, output: p.output });
        },

        /** Where a cell's value came from, in the page's words, or nothing.
         *  The price's is the price a call is charged at (the route's
         *  ``price``, kazma_core.model_prices.price_for). */
        modelDetailSource(m, field) {
            if (field === 'price') return this.modelPriceSource(m);
            const s = (m.sources || {})[field];
            return s ? _k('settings.model_details_source_' + s, s) : '';
        },

        /** A day Kazma's price list states (YYYY-MM-DD), the page's way: as
         *  the list writes it, an Arabic line turns it round. */
        modelPriceDay(day) {
            const d = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(day || ''));
            return d && window.KazmaFormat
                ? window.KazmaFormat.date(new Date(Number(d[1]), Number(d[2]) - 1, Number(d[3]))) : String(day || '');
        },

        /** Where the price a call is charged at came from: your price, the
         *  provider's list, Kazma's catalog (with the day this price was
         *  read, and that it ended when its maker named a last day and no
         *  next price), or nothing (free on your network says so itself;
         *  not known has its own note). */
        modelPriceSource(m) {
            const p = m && m.price;
            if (!p || p.source === 'local') return '';
            if (p.source === 'owner') return _k('settings.model_details_price_source_owner', 'your price');
            if (p.source === 'provider') return _k('settings.model_details_price_source_provider', "the provider's list");
            const date = this.modelPriceDay(m.price_read_on || this.modelDetailsCatalogAsOf);
            return m.price_ended
                ? _k('settings.model_details_price_source_catalog_ended',
                    "Kazma's catalog, as of {date}; this price ended on {ended}",
                    { date: date, ended: this.modelPriceDay(m.price_ended) })
                : _k('settings.model_details_price_source_catalog', "Kazma's catalog, as of {date}", { date: date });
        },

        /** That a model's provider stopped serving it, or the day it will
         *  (Kazma's list, kazma_core.model_prices.has_stopped), or nothing. */
        modelEndLine(m) {
            if (!m || (!m.stopped && !m.stops_on)) return '';
            const date = this.modelPriceDay(m.stops_on);
            if (!m.stopped) return _k('settings.model_details_stops_on', 'Its provider stops serving it on {date}', { date: date });
            return date ? _k('settings.model_details_stopped_on', 'No longer served since {date}', { date: date })
                : _k('settings.model_details_stopped', 'No longer served');
        },

        modelDetailFlag(v) {
            if (v === true) return _k('settings.model_details_yes', 'yes');
            if (v === false) return _k('settings.model_details_no', 'no');
            return _k('settings.model_details_unknown', 'not known');
        },

        modelDetailFlagClass(v) {
            return v === true ? 'flag-yes' : (v === false ? 'flag-no' : 'flag-unknown');
        },

        modelDetailsCountLine() {
            const total = (this.modelDetails || []).length;
            const shown = this.shownModelDetails().length;
            return window.kazmaCount ? window.kazmaCount('settings.model_details_shown', total, { shown: shown }) : '';
        },

        /** One fact of a model, with where it came from, in the page's words. */
        modelDetailFact(m, field) {
            const src = (f) => {
                const s = (m.sources || {})[f];
                return s ? ' (' + _k('settings.model_details_source_' + s, s) + ')' : '';
            };
            if (field === 'context_window') {
                if (!m.context_window) return _k('settings.model_details_window_unknown', 'Window: not known');
                const n = window.KazmaFormat ? window.KazmaFormat.number(m.context_window) : String(m.context_window);
                const said = window.kazmaCount
                    ? window.kazmaCount('settings.model_details_window_is', m.context_window, { n: n })
                    : 'Window: ' + n;
                return said + src('context_window');
            }
            if (field === 'vision' || field === 'tools') {
                const v = m[field];
                const label = field === 'vision' ? _k('settings.model_details_vision', 'Sees images')
                    : _k('settings.model_details_tools', 'Uses tools');
                const answer = v === true ? _k('settings.model_details_yes', 'yes')
                    : (v === false ? _k('settings.model_details_no', 'no') : _k('settings.model_details_unknown', 'not known'));
                return label + ': ' + answer + (v === null || v === undefined ? '' : src(field));
            }
            const p = m.price;
            if (!p) return _k('settings.model_details_price_unknown', 'Price: not known');
            if (p.source === 'local') return _k('settings.model_details_free', 'Free (on your network)');
            const from = this.modelPriceSource(m);
            return _k('settings.model_details_price_is', 'Price per million tokens: input ${input}, output ${output}',
                { input: p.input, output: p.output }) + (from ? ' (' + from + ')' : '');
        },

        /** A row's changed fields, typed: ``{field: value, or null to clear
         *  it}``, or null when its price is not a whole one -- input and
         *  output together, each from 0 to the most a price may be (the old
         *  Model prices card's check; the server checks again). A price is
         *  one unit: any of its fields changed sends all three. */
        modelDetailChanges(m) {
            const o = m.override || {};
            const was = JSON.parse(m._saved || '{}');
            const filled = (v) => String(v === undefined || v === null ? '' : v).trim() !== '';
            const prices = ['input_per_1m', 'output_per_1m', 'cached_input_per_1m'];
            const values = {};
            for (const k of this.modelDetailFields()) {
                if (String(o[k] ?? '') === String(was[k] ?? '') || prices.includes(k)) continue;
                if (!filled(o[k])) values[k] = null;
                else if (k === 'vision' || k === 'tools') values[k] = o[k] === 'true';
                else values[k] = Number(o[k]);
            }
            if (!prices.some(k => String(o[k] ?? '') !== String(was[k] ?? ''))) return values;
            const given = prices.filter(k => filled(o[k]));
            if (given.length && (!filled(o.input_per_1m) || !filled(o.output_per_1m))) return null;
            for (const k of prices) {
                if (!filled(o[k])) { values[k] = null; continue; }
                const n = Number(o[k]);
                if (!Number.isFinite(n) || n < 0 || n > this.modelDetailsPriceMax) return null;
                values[k] = n;
            }
            return values;
        },

        /** Save: only the rows you changed, and in each only the fields you
         *  changed; the server merges them into what is stored now
         *  (PUT /api/settings/model-details), so another tab's save or a
         *  restore since this page loaded is never undone by it. */
        async saveModelDetails() {
            const changes = [];
            for (const m of this.modelDetails) {
                if (JSON.stringify(m.override) === m._saved) continue;
                const values = this.modelDetailChanges(m);
                if (values === null) {
                    m._editing = true;
                    showToast(_k('settings.model_details_price_incomplete',
                        'A price needs an input and an output price, each in US dollars per million tokens, from 0 up to {max}.',
                        { max: this.modelDetailsPriceMax }) + ' (' + m.model + ')', 'error');
                    return;
                }
                if (Object.keys(values).length) changes.push({ provider: m.provider, model: m.model, values: values });
            }
            if (!changes.length) return;
            this.modelDetailsSaving = true;
            try {
                await window.kazmaSave('/api/settings/model-details', {
                    method: 'PUT',
                    body: { changes: changes },
                });
                showToast(_k('settings.model_details_saved', 'Model details saved'), 'success');
                await this.loadModelDetails();
            } catch (e) {
                showToast(_k('settings.model_details_not_saved', 'Model details not saved: ') + e.message, 'error');
            } finally {
                this.modelDetailsSaving = false;
            }
        },

        async loadHubProfiles() {
            await this._loadList('hubProfiles', this._fetch('/api/models/profiles'),
                loaded => { this.hubProfilesLoaded = loaded; });
        },

        _defaultConnectorExtras(name) {
            const defaults = {
                telegram: { allowed_users: '' },
                discord: { guild_id: '', allowed_users: '' },
                slack: { app_token: '', workspace: '', allowed_users: '' },
                whatsapp: { phone_number_id: '', app_secret: '', verify_token: '', allowed_users: '' },
                email: { smtp_host: '', smtp_port: '', username: '', password: '', imap_host: '' },
                webhook: { incoming_url: '', outgoing_url: '', secret: '' },
            };
            return { ...(defaults[name] || {}) };
        },

        _isMaskedApiKey(value) {
            const s = String(value || '').trim();
            return !s || s === '***' || s === '****' || s.includes('****');
        },

        openHubProviderModal(name) {
            this.hubProviderTested = false;
            this.hubShowProviderKey = false;
            this.hubTestResult = null;
            if (name) {
                const p = this.hubProviders.find(x => x.name === name);
                if (p) {
                    const stored = String(p.api_key || '');
                    const preset = ProvidersManager.getPreset(p.preset || p.name) || {};
                    const form = p.form || preset.form || 'key';
                    this.hubEditingProvider = {
                        name: p.name,
                        display_name: p.display_name || '',
                        base_url: p.base_url || '',
                        // Never put the masked **** value in the input — Test
                        // would send dots instead of a key. Blank = keep stored.
                        api_key: '',
                        models: Array.isArray(p.models) ? p.models.join(', ') : (p.models || ''),
                        enabled: p.enabled !== false,
                        google_mode: p.google_mode || (p.project_id ? 'vertex_ai' : 'ai_studio'),
                        project_id: p.project_id || '',
                        location: p.location || (form === 'vertex_key' ? 'global' : 'us-central1'),
                        // Providers stages 2 and 4: masked secrets stay masked
                        // in the form, and a masked value posted back is kept.
                        preset: p.preset || (preset.id || ''),
                        form: form,
                        kind: p.kind === 'speech' ? 'speech' : 'chat',
                        url_as_typed: !!p.url_as_typed,
                        headerRows: Object.entries(p.headers || {}).map(([name, value]) => ({ name: name, value: value })),
                        api_version: p.api_version || '',
                        region: p.region || '',
                        aws_access_key_id: p.aws_access_key_id || '',
                        aws_secret_access_key: p.aws_secret_access_key || '',
                        aws_session_token: p.aws_session_token || '',
                        extraKeys: (p.api_keys || []).map(k => ({ id: k.id, label: k.label || '', api_key: k.api_key || '' })),
                        url_hint: preset.url_hint || '',
                        _existing: true,
                        _has_stored_key: !!(stored && stored !== '—' && stored !== '***'),
                    };
                    this.hubProviderTested = true; // editing an existing tested provider is acceptable
                }
            }
            this.hubProviderModal = true;
        },

        editHubProvider(name) {
            this.openHubProviderModal(name);
        },

        /** The dialog's fields as the save and the check take them
         *  (providers stages 2 and 4): headers and extra keys from their
         *  rows, a masked secret left masked (the server keeps it). */
        providerFormBody() {
            const p = this.hubEditingProvider;
            const headers = {};
            (p.headerRows || []).forEach(row => {
                const n = String(row.name || '').trim();
                if (n) headers[n] = String(row.value || '');
            });
            const body = {
                name: String(p.name || '').trim(), display_name: p.display_name || '', base_url: p.base_url || '',
                enabled: p.enabled !== false, preset: p.preset || '', kind: p.kind === 'speech' ? 'speech' : 'chat',
                url_as_typed: !!p.url_as_typed, headers: headers,
                api_version: p.api_version || '', region: p.region || '',
                aws_access_key_id: p.aws_access_key_id || '', aws_secret_access_key: p.aws_secret_access_key || '',
                aws_session_token: p.aws_session_token || '',
                google_mode: p.google_mode || '', project_id: p.project_id || '', location: p.location || '',
                api_keys: (p.extraKeys || []).filter(k => String(k.api_key || '').trim())
                    .map((k, i) => ({ id: k.id || ('k' + Date.now().toString(36) + i), label: k.label || '', api_key: k.api_key })),
            };
            const typed = String(p.api_key || '').trim();
            body.api_key = typed && !this._isMaskedApiKey(typed) ? typed : '';
            const models = typeof p.models === 'string'
                ? p.models.split(',').map(m => m.trim()).filter(Boolean)
                : (Array.isArray(p.models) ? p.models : []);
            body.models = models;
            return body;
        },

        /** The provider list, chat providers first, then speech services
         *  (providers stage 2). */
        orderedHubProviders() {
            const shown = this.hubShowOffProviders
                ? this.hubProviders : this.hubProviders.filter(p => !this.providerFoldedAway(p));
            const chat = shown.filter(p => p.kind !== 'speech');
            return chat.concat(shown.filter(p => p.kind === 'speech'));
        },

        /** Off, and chat could not call it (no key, no sign-in): folded away
         *  until asked for. Most of a list of every provider Kazma knows
         *  (2026-11-08: 20 of live's 26 rows). The one open stays. */
        providerFoldedAway(p) {
            if (!p || p.enabled !== false || p.callable !== false) return false;
            return this.hubSelectedProvider !== p.name;
        },

        foldedProviderCount() {
            return this.hubProviders.filter(p => this.providerFoldedAway(p)).length;
        },

        foldedProvidersLabel() {
            if (this.hubShowOffProviders) {
                return _k('settings.providers_off_hide', 'Hide the providers that are off and have no key');
            }
            const n = this.foldedProviderCount();
            return window.kazmaCount ? window.kazmaCount('settings.providers_off_show', n) : '';
        },

        /** The first speech service shown: the section's heading goes above it. */
        firstSpeechProvider() {
            const first = this.orderedHubProviders().find(p => p.kind === 'speech');
            return first ? first.name : '';
        },

        /** True when the dialog's form needs an address (Google and Bedrock
         *  compute theirs). */
        providerNeedsAddress() {
            const form = this.hubEditingProvider.form || 'key';
            return form !== 'google' && form !== 'bedrock' && form !== 'vertex_key';
        },

        addProviderHeader() {
            this.hubEditingProvider.headerRows.push({ name: '', value: '' });
            this.hubProviderTested = false;
        },

        removeProviderHeader(i) {
            this.hubEditingProvider.headerRows.splice(i, 1);
            this.hubProviderTested = false;
        },

        addProviderKey() {
            this.hubEditingProvider.extraKeys.push({ id: '', label: '', api_key: '' });
        },

        removeProviderKey(i) {
            this.hubEditingProvider.extraKeys.splice(i, 1);
        },

        async saveHubProvider() {
            if (!this.hubEditingProvider.name || (!this.hubEditingProvider.base_url && this.providerNeedsAddress())) {
                showToast(_k('settings.hub.name_and_base_url_are', 'Name and Base URL are required'), 'error');
                return;
            }
            this.saving = true;
            try {
                const data = this.providerFormBody();
                const resp = await fetch('/api/providers', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify(data),
                });
                const result = await resp.json();
                if (!resp.ok || result.error) {
                    // A refusal (400) answers in `detail`: a masked key beside a
                    // changed address, a masked URL password.
                    showToast(window.kazmaErrorText(result, _k('settings.failed', 'Failed')), 'error');
                } else {
                    this.hubProviderModal = false;
                    await this.loadHubProviders();
                    // Saved, but left off: no key (a provider that fails every
                    // message is not switched on); a second row at one address.
                    if (result.switched_off === 'no_key') {
                        showToast(_k('settings.provider_saved_off', 'The provider is saved, but left off: it has no API key.'), 'warning');
                    } else {
                        showToast(_k('settings.hub.provider_saved', 'Provider saved'), 'success');
                    }
                    if (Array.isArray(result.same_address_as) && result.same_address_as.length) {
                        showToast(_k('settings.provider_same_address', 'Same address as:') + ' ' + result.same_address_as.join(', '), 'info');
                    }
                }
            } catch (e) {
                showToast(_k('settings.hub.failed_to_save_provider', 'Failed to save provider: ') + e.message, 'error');
            }
            this.saving = false;
        },

        async deleteHubProvider(name) {
            if (!(await window.kazmaConfirm({
                title: _k('settings.hub.delete_provider', 'Delete provider'),
                message: _k('settings.hub.delete_provider_message', 'Delete provider "{name}"? This cannot be undone.', { name: name }),
                confirmText: _k('settings.hub.delete', 'Delete'),
                danger: true,
            }))) return;
            try {
                await window.kazmaSave(`/api/providers/${encodeURIComponent(name)}`, { method: 'DELETE' });
                await this.loadHubProviders();
                showToast(_k('settings.hub.provider_removed', 'Provider removed'), 'success');
            } catch (e) {
                showToast(_k('settings.hub.failed_to_delete_provider', 'Failed to delete provider: ') + e.message, 'error');
            }
        },

        async toggleHubProvider(name, enabled) {
            try {
                await window.kazmaSave(`/api/providers/${encodeURIComponent(name)}/toggle`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify({ enabled }),
                });
                await this.loadHubProviders();
            } catch (e) {
                if (e?.body?.detail?.code === 'no_key') {
                    showToast(_k('settings.provider_no_key_on', 'This provider has no API key: add its key before switching it on.'), 'error');
                } else {
                    showToast(_k('settings.hub.toggle_failed', 'Toggle failed: ') + e.message, 'error');
                }
            }
        },

        async testHubProvider(name) {
            this.hubTestingProvider = name;
            this.hubTestResult = { type: 'provider' };
            let outcome;
            try {
                const resp = await fetch(`/api/providers/${encodeURIComponent(name)}/test`, { method: 'POST' });
                const result = await resp.json();
                let success = !!result.success;
                // Only a refusal's words: a passed test's own message is not an error.
                const errorMsg = window.kazmaErrorText({ error: result.error, detail: result.detail },
                    resp.ok ? '' : `HTTP ${resp.status}`) || null;
                outcome = { type: 'provider', source: 'card', success, error: errorMsg, ...result };
            } catch (e) {
                outcome = { type: 'provider', source: 'card', success: false, error: e.message };
            }
            this.hubTestResult = outcome;
            // Also pin it to the card it belongs to. One shared result line at
            // the bottom of the list cannot say *which* of six providers just
            // failed, and the answer is the whole point of pressing Test.
            const card = this.hubProviders.find(x => x.name === name);
            if (card) card._test = outcome;
            this.hubTestingProvider = null;
        },

        /** @returns {'working'|'chat_failing'|'unreachable'|'untested'} */
        providerState(p) {
            return ProvidersManager.cardState(p, p && p._test);
        },

        providerStateLabel(p) {
            return ProvidersManager.stateLabel(this.providerState(p));
        },

        /** The one line under the pill: what the last test actually found. */
        providerStateDetail(p) {
            if (!p || p.enabled === false) return '';
            if (!p._test) return ProvidersManager.storedDetail(p);
            return ProvidersManager.describe(p._test).detail || '';
        },

        providerCapabilities(p) {
            return ProvidersManager.capabilityBadges(p);
        },

        providerWireFacts(p) {
            return ProvidersManager.wireFacts(p);
        },

        // ── control-plane view ──────────────────────────────────────────
        // The page is master-detail: a list of providers with their state,
        // and one open at a time. Selection is by name rather than index so
        // it survives the reload that Toggle and Discover trigger.

        selectHubProvider(name) {
            this.hubSelectedProvider = name;
        },

        /** The open provider, defaulting to the first one in the list. */
        selectedHubProvider() {
            const list = this.hubProviders || [];
            if (!list.length) return null;
            const found = list.find(p => p.name === this.hubSelectedProvider);
            // With none chosen, the first provider the list shows.
            return found || this.orderedHubProviders()[0] || list[0];
        },

        providerStateCounts() {
            return ProvidersManager.stateCounts(this.hubProviders || []);
        },

        providerApiVersion(p) {
            return ProvidersManager.apiVersionOf(p);
        },

        providerChecks(p) {
            return ProvidersManager.checksFor(p && p._test, p && p.health, p && p.enabled);
        },

        /** One short line for the list row: what the last check measured. */
        providerRowMeta(p) {
            const state = this.providerState(p);
            if (state === 'untested') return '—';
            const result = p && p._test;
            if (!result) return '';
            if (result.success && result.chat_ms != null) return result.chat_ms + ' ms';
            if (result.reachable && result.chat_ok === false) {
                return ProvidersManager.stateLabel('models_ok_chat_failing');
            }
            return result.latency_ms != null ? result.latency_ms + ' ms' : '';
        },

        // Test checks the provider AS TYPED, without saving it
        // (POST /api/providers/check, kazma_core.provider_check): one short
        // message through the client chat would build for it. The dialog
        // used to save the provider, typed key and all, before testing, and
        // Save opened after any attempt -- a refused key stayed saved.
        async testHubProviderFromModal() {
            const p = this.hubEditingProvider;
            const name = String(p.name || '').trim();
            if (!name || (!p.base_url && this.providerNeedsAddress())) {
                showToast(_k('settings.hub.enter_a_provider_name_and', 'Enter a provider name and base URL first'), 'error');
                return;
            }
            this.hubTestingProvider = 'modal';
            this.hubTestResult = null;
            try {
                // Every field as typed (providers stage 2): Azure's version,
                // Bedrock's keys, headers -- checked before anything is saved.
                const body = this.providerFormBody();
                const typedModels = body.models;
                body.model = typedModels[0] || '';
                delete body.models;
                delete body.api_keys;
                const resp = await fetch('/api/providers/check', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify(body),
                });
                let result = {};
                try { result = (await resp.json()) || {}; } catch (e) { result = {}; }
                const success = !!result.success;
                const errorMsg = success ? null : this.providerCheckError(result, resp);
                this.hubTestResult = { type: 'provider', source: 'modal', ...result, success, error: errorMsg };
                // Save opens on an answer; a failure offers "Save anyway". A
                // speech service takes no chat message: nothing to test, and
                // Save opens.
                const speech = result.error_code === 'speech_provider';
                this.hubProviderTested = success || speech;
                if (success && !typedModels.length && result.chat_model) {
                    p.models = String(result.chat_model);  // the model that answered
                }
                if (speech) p.kind = 'speech';
                if (success) {
                    const connected = this.providerCheckSuccess(result);
                    showToast(connected || _k('settings.hub.connection_test_succeeded', 'Connection test succeeded'), 'success');
                } else if (speech) {
                    showToast(errorMsg, 'info');
                } else {
                    showToast(_k('settings.hub.test_failed_error', 'Test failed: {error}', { error: errorMsg }), 'error');
                }
            } catch (e) {
                this.hubTestResult = { type: 'provider', source: 'modal', success: false, error: e.message };
                this.hubProviderTested = false;
                showToast(_k('settings.hub.test_failed', 'Test failed: ') + e.message, 'error');
            }
            this.hubTestingProvider = null;
        },

        /** {project}, {model} and {location} for a check sentence. */
        providerCheckVars(result) {
            return {
                project: (result && result.project) || '',
                model: (result && (result.chat_model || result.model)) || '',
                location: (result && result.location) || '',
            };
        },

        /** A failed check's words: its code in the page's language
         *  (kazma_core.provider_check), else what the server said. */
        providerCheckError(result, resp) {
            const code = String((result && result.error_code) || '');
            const said = window.kazmaErrorText(result, resp ? 'HTTP ' + resp.status : '');
            return code ? _k('settings.provider_check.' + code, said || code, this.providerCheckVars(result)) : said;
        },

        /** A success that names what answered (Agent Platform), else "". */
        providerCheckSuccess(result) {
            const code = String((result && result.message_code) || '');
            if (!code) return '';
            const said = (result && result.message) || '';
            return _k('settings.provider_check.' + code, said, this.providerCheckVars(result));
        },

        /** Save a provider whose test failed (a provider down for now, a key
         *  to be paid for later) -- after saying so. */
        async saveHubProviderAnyway() {
            const ok = await window.kazmaConfirm({
                title: _k('settings.save_untested_title', 'Save without a working test?'),
                message: _k('settings.save_untested_body',
                    'The test did not get an answer from this provider. Kazma saves it as it is; chat will fail on it until it answers.'),
                confirmText: _k('settings.save_untested', 'Save anyway'),
                danger: true,
            });
            if (!ok) return;
            await this.saveHubProvider();
        },

        /** The page's words for a failed discovery's code (FA-107). */
        discoveryReason(code) {
            var c = String(code || '');
            var m = /^http_(\d+)$/.exec(c);
            if (m) return _k('settings.hub.discover_reason.http', 'the provider answered HTTP {status}', { status: m[1] });
            var known = { not_found: 'the provider was not found', no_base_url: 'the provider has no base URL',
                blocked_url: 'Kazma does not send requests to that address',
                unreachable: 'the provider could not be reached',
                bad_answer: "the provider's answer was not a list of models" };
            if (known[c]) return _k('settings.hub.discover_reason.' + c, known[c]);
            return _k('settings.hub.discover_reason.unreachable', known.unreachable);
        },

        async discoverHubProvider(name) {
            this.hubDiscoveringProvider = name;
            try {
                const resp = await fetch(`/api/providers/${encodeURIComponent(name)}/discover`, { method: 'POST' });
                let data = null;
                try { data = await resp.json(); } catch (_) { data = null; }
                if (!resp.ok || !data || data.ok === false) {
                    // A failure is a failure (FA-107): the route answered the
                    // earlier list and this said "Found 2 models".
                    var code = (data && data.error) || ('http_' + resp.status);
                    var msg = _k('settings.hub.discover_failed_reason', 'Discovery failed: {reason}.',
                        { reason: this.discoveryReason(code) });
                    if (data && Array.isArray(data.cached) && data.cached.length) {
                        msg += ' ' + _k('settings.hub.discover_cached_note', 'The list shown is from an earlier discovery.');
                    }
                    showToast(msg, 'error');
                    this.hubDiscoveryStale = Object.assign({}, this.hubDiscoveryStale, { [name]: true });
                    this.hubDiscoveringProvider = null;
                    return;
                }
                this.hubDiscoveryStale = Object.assign({}, this.hubDiscoveryStale, { [name]: false });
                const count = data.count || 0;
                const speech = data.speech_omitted || 0;
                // Counts in their plural forms, in the page's language
                // (it was English on every page, 2026-10-02).
                var msg = window.kazmaCount('settings.hub.models_discovered', count);
                if (speech) msg += window.kazmaCount('settings.hub.speech_models_hidden', speech);
                showToast(msg, count > 0 ? 'success' : 'warning');
                await this.loadHubProviders();
            } catch (e) {
                showToast(_k('settings.hub.discover_failed', 'Discover failed: ') + e.message, 'error');
            }
            this.hubDiscoveringProvider = null;
        },

        filteredDiscoveredModels(provider) {
            if (!provider) return [];
            var list = provider.discovered_models;
            if (!Array.isArray(list)) return [];
            // Coerce entries to strings (API should return strings)
            var models = list.map(function (m) {
                if (m && typeof m === 'object') return String(m.id || m.name || m);
                return String(m);
            }).filter(Boolean);
            var q = String(provider._modelQuery || '').trim().toLowerCase();
            if (!q) return models;
            return models.filter(function (m) {
                return m.toLowerCase().indexOf(q) !== -1;
            });
        },

        async toggleModelSelection(providerName, model, checked) {
            const p = this.hubProviders.find(x => x.name === providerName);
            if (!p) return;
            if (!p.selected_models) p.selected_models = [];
            if (checked) {
                if (!p.selected_models.includes(model)) p.selected_models.push(model);
            } else {
                p.selected_models = p.selected_models.filter(m => m !== model);
            }
            try {
                await window.kazmaSave(`/api/providers/${encodeURIComponent(providerName)}/select-models`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify({ models: p.selected_models }),
                });
            } catch (e) {
                showToast(_k('settings.hub.failed_to_save_model_selection', 'Failed to save model selection'), 'error');
            }
        },

        async toggleAllModels(providerName) {
            const p = this.hubProviders.find(x => x.name === providerName);
            if (!p || !p.discovered_models) return;
            // Toggle only the currently filtered set when searching
            const visible = this.filteredDiscoveredModels(p);
            const allVisibleSelected = visible.length > 0 && visible.every(
                m => (p.selected_models || []).includes(m)
            );
            if (allVisibleSelected) {
                p.selected_models = (p.selected_models || []).filter(m => !visible.includes(m));
            } else {
                const set = new Set(p.selected_models || []);
                visible.forEach(m => set.add(m));
                p.selected_models = Array.from(set);
            }
            try {
                await window.kazmaSave(`/api/providers/${encodeURIComponent(providerName)}/select-models`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify({ models: p.selected_models }),
                });
            } catch (e) {
                showToast(_k('settings.hub.failed_to_save_model_selection', 'Failed to save model selection'), 'error');
            }
        },

        async deleteProviderDiscoveredModel(providerName, model) {
            try {
                const resp = await fetch(`/api/providers/${encodeURIComponent(providerName)}/models/${encodeURIComponent(model)}`, {
                    method: 'DELETE',
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                });
                const result = resp.ok ? await resp.json() : null;
                if (result && result.status === 'ok') {
                    showToast(_k('settings.hub.model_removed', 'Removed {model}', { model: model }), 'success');
                } else if (result && result.status === 'not_found') {
                    showToast(_k('settings.hub.model_not_in_list', '{model} is not in the list', { model: model }), 'info');
                } else {
                    showToast(_k('settings.hub.failed_to_remove_model', 'Failed to remove model'), 'error');
                }
                await this.loadHubProviders();
            } catch (e) {
                showToast(_k('settings.hub.failed_to_remove_model_2', 'Failed to remove model: ') + e.message, 'error');
            }
        },

        async clearHubDiscovered(providerName) {
            if (!(await window.kazmaConfirm({
                title: _k('settings.hub.clear_discovered_models', 'Clear discovered models'),
                message: _k('settings.hub.clear_models_message', 'Clear discovered models for "{name}"? Your selected models for this provider will also be cleared.', { name: providerName }),
                confirmText: _k('settings.hub.clear', 'Clear'),
                danger: true,
            }))) return;
            try {
                const resp = await fetch(`/api/providers/${encodeURIComponent(providerName)}/clear-discovered`, {
                    method: 'POST',
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                });
                if (resp.ok) {
                    showToast(_k('settings.hub.cleared_discovered_models', 'Cleared discovered models'), 'success');
                    await this.loadHubProviders();
                } else {
                    showToast(_k('settings.hub.failed_to_clear_models', 'Failed to clear models'), 'error');
                }
            } catch (e) {
                showToast(_k('settings.hub.failed_to_clear_models_2', 'Failed to clear models: ') + e.message, 'error');
            }
        },

        openHubConnectorModal(name) {
            this.hubConnectorTested = false;
            this.hubShowConnectorToken = false;
            this.hubTestResult = null;
            if (name) {
                const c = this.hubConnectors.find(x => x.name === name);
                if (c) {
                    this.hubEditingConnector = {
                        name: c.name,
                        token: c.token || '',
                        enabled: c.enabled !== false,
                        extras: { ...(c.extras || {}), _existing: true },
                        _existing: true,
                    };
                    this.hubConnectorTested = true; // existing connectors can be saved without re-test
                }
            } else {
                this.hubEditingConnector = { name: '', token: '', enabled: true, extras: {}, _existing: false };
            }
            this.hubConnectorModal = true;
        },

        editHubConnector(name) {
            this.openHubConnectorModal(name);
        },

        onHubConnectorPlatformChange() {
            const name = this.hubEditingConnector.name;
            this.hubEditingConnector.extras = this._defaultConnectorExtras(name);
            this.hubConnectorTested = false;
        },

        async saveHubConnector() {
            if (!this.hubEditingConnector.name) {
                showToast(_k('settings.hub.connector_name_is_required', 'Connector name is required'), 'error');
                return;
            }
            this.saving = true;
            try {
                const data = { ...this.hubEditingConnector };
                const extras = { ...(data.extras || {}) };
                delete extras._existing;
                data.extras = extras;
                delete data._existing;
                const resp = await fetch('/api/connectors', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify(data),
                });
                const result = await resp.json();
                if (result.error) {
                    showToast(result.error, 'error');
                } else {
                    this.hubConnectorModal = false;
                    await this.loadHubConnectors();
                    showToast(_k('settings.hub.connector_saved', 'Connector saved'), 'success');
                }
            } catch (e) {
                showToast(_k('settings.hub.failed_to_save_connector', 'Failed to save connector: ') + e.message, 'error');
            }
            this.saving = false;
        },

        async deleteHubConnector(name) {
            if (!(await window.kazmaConfirm({
                title: _k('settings.hub.delete_connector', 'Delete connector'),
                message: _k('settings.hub.delete_connector_message', 'Delete connector "{name}"? This cannot be undone.', { name: name }),
                confirmText: _k('settings.hub.delete', 'Delete'),
                danger: true,
            }))) return;
            try {
                await window.kazmaSave(`/api/connectors/${encodeURIComponent(name)}`, { method: 'DELETE' });
                await this.loadHubConnectors();
                showToast(_k('settings.hub.connector_removed', 'Connector removed'), 'success');
            } catch (e) {
                showToast(_k('settings.hub.failed_to_delete_connector', 'Failed to delete connector: ') + e.message, 'error');
            }
        },

        async toggleHubConnector(name, enabled) {
            try {
                await window.kazmaSave(`/api/connectors/${encodeURIComponent(name)}/toggle`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify({ enabled }),
                });
                await this.loadHubConnectors();
            } catch (e) {
                showToast(_k('settings.hub.toggle_failed', 'Toggle failed: ') + e.message, 'error');
            }
        },

        async testHubConnector(name) {
            this.hubTestingConnector = name;
            this.hubTestResult = { type: 'connector' };
            try {
                const resp = await fetch(`/api/connectors/${encodeURIComponent(name)}/test`, { method: 'POST' });
                this.hubTestResult = { type: 'connector', ...await resp.json() };
            } catch (e) {
                this.hubTestResult = { type: 'connector', success: false, error: e.message };
            }
            this.hubTestingConnector = null;
        },

        async testHubConnectorFromModal() {
            const name = this.hubEditingConnector.name;
            if (!name) {
                showToast(_k('settings.hub.select_a_connector_name_first', 'Select a connector name first'), 'error');
                return;
            }
            this.hubTestingConnector = 'modal';
            this.hubTestResult = null;
            try {
                // Save a temporary connector so the test can run against the modal values.
                const data = { ...this.hubEditingConnector };
                const extras = { ...(data.extras || {}) };
                delete extras._existing;
                data.extras = extras;
                delete data._existing;
                await window.kazmaSave('/api/connectors', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify(data),
                });
                const resp = await fetch(`/api/connectors/${encodeURIComponent(name)}/test`, { method: 'POST' });
                const result = await resp.json();
                this.hubTestResult = { type: 'connector', ...result };
                if (result.success) {
                    this.hubConnectorTested = true;
                }
                showToast(result.success ? _k('settings.hub.connection_test_ok', 'Connection test succeeded') : _k('settings.hub.test_failed_error', 'Test failed: {error}', { error: result.error }), result.success ? 'success' : 'error');
            } catch (e) {
                this.hubTestResult = { type: 'connector', success: false, error: e.message };
                showToast(_k('settings.hub.test_failed', 'Test failed: ') + e.message, 'error');
            }
            this.hubTestingConnector = null;
        },

        openHubProfileModal(name) {
            this.hubShowProfileKey = false;
            if (name) {
                const p = this.hubProfiles.find(x => x.name === name);
                if (p) {
                    this.hubEditingProfile = {
                        name: p.name,
                        provider: p.provider || '',
                        base_url: p.base_url || '',
                        api_key: p.api_key || '',
                        model: p.model || '',
                        _existing: true,
                    };
                }
            } else {
                this.hubEditingProfile = { name: '', provider: '', base_url: '', api_key: '', model: '', _existing: false };
            }
            this.hubProfileModal = true;
        },

        editHubProfile(name) {
            this.openHubProfileModal(name);
        },

        // "Use": Kazma switches to the profile's model, and the provider that
        // serves it (the chat picker's route). "Load" filled fields no part of
        // the page showed, said "Loaded", and changed nothing (providers stage 1).
        async loadHubProfile(name) {
            const p = this.hubProfiles.find(x => x.name === name);
            if (!p || !p.model) return;
            try {
                await window.kazmaSave('/api/settings/active_model', {
                    method: 'PUT',
                    body: { active_model: p.model },
                });
                showToast(_k('settings.profile_in_use', 'Kazma now uses {model}', { model: p.model }), 'success');
                document.dispatchEvent(new CustomEvent('model-changed', { detail: p.model }));
            } catch (e) {
                showToast(_k('settings.profile_not_used', 'Kazma could not switch to {model}: ', { model: p.model }) + e.message, 'error');
            }
        },

        async saveHubProfile() {
            const name = (this.hubEditingProfile.name || '').trim();
            if (!name) { showToast(_k('settings.hub.profile_name_is_required', 'Profile name is required'), 'error'); return; }
            this.saving = true;
            try {
                const resp = await fetch('/api/models/profiles', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                    body: JSON.stringify(this.hubEditingProfile),
                });
                const result = await resp.json();
                if (result.error) {
                    showToast(result.error, 'error');
                } else {
                    this.hubProfileModal = false;
                    await this.loadHubProfiles();
                    showToast(_k('settings.hub.profile_saved', 'Profile "{name}" saved', { name: name }), 'success');
                }
            } catch (e) {
                showToast(_k('settings.hub.failed_to_save_profile', 'Failed to save profile: ') + e.message, 'error');
            }
            this.saving = false;
        },

        async deleteHubProfile(name) {
            if (!(await window.kazmaConfirm({
                title: _k('settings.hub.delete_profile', 'Delete profile'),
                message: _k('settings.hub.delete_profile_message', 'Delete profile "{name}"? This cannot be undone.', { name: name }),
                confirmText: _k('settings.hub.delete', 'Delete'),
                danger: true,
            }))) return;
            try {
                await window.kazmaSave(`/api/models/profiles/${encodeURIComponent(name)}`, { method: 'DELETE' });
                await this.loadHubProfiles();
                showToast(_k('settings.hub.profile_deleted', 'Profile "{name}" deleted', { name: name }), 'success');
            } catch (e) {
                showToast(_k('settings.hub.failed_to_delete_profile', 'Failed to delete profile: ') + e.message, 'error');
            }
        },
        };
    };
})(typeof window !== "undefined" ? window : globalThis);
