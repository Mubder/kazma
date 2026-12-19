/** Settings mixin: core — state, init, _fetch, onTabChange, restartServer */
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
    root.KazmaSettingsMixins.core = function () {
        return {
        tab: 'providers_connectors',
        loading: true,
        saving: false,
        // The areas of Settings this page shows (Spaces S1-23): the server
        // says, on #settings-root's data-areas. A member is shown My account
        // and This space; Install is the admin's.
        settingsAreas: ['account', 'space', 'install'],
        // This space's tabs of a feature the person does not have (#settings-root's
        // data-tabs-off): never opened, so their routes are never asked.
        tabsOff: [],
        // ── Providers Tab ──
        // The providers UI lives entirely in the `hub*` state below. An older
        // parallel set (`providers`, `newProvider`, `showProviderModal`,
        // `testingProvider`, `providerTestResult`) reached
        // /api/settings/providers and was rendered by no template — a whole
        // second provider page that had stopped existing. It is gone.
        // Master-detail: which provider the right-hand pane is showing.
        // Held by name, so the selection survives the list reload that
        // Toggle and Discover trigger.
        hubSelectedProvider: '',

        // ── Models Tab ──
        modelRegistry: [],
        modelDefaults: { chat: '', code: '', summarize: '', translate: '' },
        modelUsage: {},
        availableModels: [],
        modelProvider: '',
        modelBaseUrl: '',
        modelApiKey: '',
        fetchingModels: false,
        comparePrompt: 'Hello, how are you?',
        compareModels: [],
        compareResults: [],
        comparing: false,
        currentModel: { base_url: '', api_key: '', model: '', max_tokens: 4096, temperature: 0.7, timeout: 60 },
        showKey: false,
        testing: false,
        testResult: null,

        // ── Saved Model Profiles ──
        savedModels: [],
        profileName: '',

        // ── Agent Tab ──
        agent: {
            name: 'kazma',
            language: 'ar',
            system_prompt: '',
            personality: 'default',
            max_iterations: 15,
            recursion_limit: 100,
            task_runtime_enabled: true,
        },
        personalities: [],
        safety: { hitl_enabled: true, require_approval_for: [], approval_timeout: 300, auto_deny_on_timeout: true, soul_requires_confirm: false, outbound_allowed_targets: [], install_edits_allowed: false },
        soulPending: [],
        // The shipped window (token_counter.DEFAULT_CONTEXT_WINDOW): Save sends
        // the whole form, so a failed load must not write a smaller window.
        context: { max_context_tokens: 1000000 },
        nonstop: {
            enabled: false,
            stall_threshold_seconds: 180,
            tool_timeout_seconds: 120,
            max_recovery_attempts: 3,
            backoff_base_seconds: 5,
            backoff_max_seconds: 300,
            failover_enabled: false,
            failover_chain: '',
            failover_cooldown_seconds: 300,
            ledger_enabled: true,
        },
        documents: {
            enabled: true,
            shadow: false,
            default_authoritative: false,
            mode: '',
            intake_max_bytes: 52428800,
            intake_max_files: 10,
            ocr_enabled: true,
            ocr_tables: true,
            ocr_engine: 'auto',
            ocr_engine_health: null,
            worker_timeout_seconds: 300,
            worker_memory_mb: 1024,
            capacity_storage_free_floor_bytes: 536870912,
            security_malware_scan: 'auto',
            security_malware_fail_closed: false,
            gc_enabled: true,
            indexing_enabled: true,
            malware_probe: { available: false },
            // Where untrusted documents run (security.execution.document_worker_isolation):
            // what the server reports, and the page's choice.
            worker_isolation: null,
            worker_profile_choice: 'process',
        },
        documentsSaving: false,
        documentsStatus: '',
        memoryTenantMode: 'shared',
        memoryBackends: {
            mode: 'local',
            embedder: { provider: 'local', model: 'BAAI/bge-m3', base_url: '', api_key: '', dim: 1024 },
            vector: { provider: 'sqlite_vec', url: '', api_key: '', collection: 'kazma_memory', dimension: 1024 },
            graph: { provider: 'sqlite', url: '', user: 'neo4j', password: '', api_key: '' },
            state: { provider: 'sqlite', url: '' },
            failover: { on_remote_error: 'local', timeout_ms: 5000 },
        },
        memoryBackendsSaving: false,
        memoryBackendsStatus: '',
        memoryBackendsCapability: {
            vector_write_ready: true,
            vector_status: 'full',
            vector_status_detail: '',
        },
        memoryBackendsStateCap: { detail: '' },
        memoryBackendsGraphCap: { detail: '' },
        memoryMergeKb: true,
        memorySmartSearch: false,
        knowledgeMaxPages: null,
        knowledgePageCeiling: null,
        invalidKnowledgeLimit: false,
        memoryExplainRecall: true,
        // "About me" (plan C1): the user's own words, shown to the model on
        // every call. Saved = what the server holds, so the page can tell.
        aboutMe: '',
        aboutMeSaved: '',
        aboutMeMax: 2000,
        aboutMeSaving: false,
        aboutMeError: '',
        // A shared space (Spaces S1-11, N31): this member's own text, and
        // "Copy from my personal space".
        aboutMeShared: false,
        memoryNeo4jStatus: '',
        memoryNeo4jOk: false,
        memoryStateSyncStatus: '',
        memoryStateSyncOk: false,
        logging: { level: 'INFO', format: 'text', retention_days: 7 },
        swarmRetention: { days: 30, default: 30, max: 3650 },
        swarmRetentionSaving: false,
        checkpointRetention: { days: 30, source: 'default', default: 30, max: 3650, keep_per_chat: 200, idle_keep: 10 },
        checkpointRetentionSaving: false,
        turnTimeout: { seconds: 0, source: 'default', max: 86400 },
        // Where problem reports go (support.report_url; REMAINING 3.1).
        reportUrl: { value: '', default: '', loaded: false, goes: '', host: '' },
        reportUrlSaving: false,
        a2a: { enabled: false, card: '', endpoint: '', loaded: false },
        a2aSaving: false,
        turnTimeoutSaving: false,
        turnSpending: { tokens: 500000, tokensMax: 100000000, dailyUsd: 0, dailyMax: 1000000 },
        turnSpendingSaving: false,
        chatReasoning: { level: 'default', applies: null, provider: '', takes: null },
        chatReasoningSaving: false,
        // agent.show_thinking: the web chat shows the model's thinking text.
        showThinking: false,
        showThinkingSaving: false,
        // Which container engine Kazma uses (containers.engine).
        containerEngine: { engine: '', effective: '', loaded: false, installed: { kazma: false, desktop: false } },
        containerEngineSaving: false,
        proxy: { provider: 'none', host: 'portal.anyip.io', port: '1080', username: '', password: '', network: 'mixed', country: '', session_sticky: false },
        proxyTestResult: null,
        proxyTesting: false,
        /** The acquisition policy as it bears on the proxy (FA-115). */
        proxyPolicy: null,

        // ── Embedder Tab ──
        embedder: { provider: 'local', model: 'BAAI/bge-m3', dim: 1024, base_url: '', api_key_env: 'KAZMA_EMBED_API_KEY', _preset: 'BAAI/bge-m3' },
        embedderStatus: { config: {}, active: null, db: { episodes: {}, beliefs: {} } },
        // Every list on these tabs says "none" only after the server answered
        // with none: an empty array before that is "not loaded yet", and a
        // failed read is not an answer (tests/test_empty_states_after_load.py).
        embedderLoaded: false,
        embedderPresets: [
            { model: 'BAAI/bge-m3', dim: 1024, label: 'BAAI/bge-m3 — multilingual (recommended)', note: 'multilingual_recommended' },
            { model: 'BAAI/bge-large-en-v1.5', dim: 1024, label: 'BAAI/bge-large-en-v1.5 — English', note: 'english' },
            { model: 'intfloat/multilingual-e5-large', dim: 1024, label: 'intfloat/multilingual-e5-large' },
            { model: 'Snowflake/snowflake-arctic-embed-l', dim: 1024, label: 'Snowflake arctic-embed-l (English)', note: 'english' },
            { model: 'nomic-ai/nomic-embed-text-v1.5', dim: 768, label: 'nomic-embed-text-v1.5' },
            { model: 'sentence-transformers/paraphrase-multilingual-mpnet-base-v2', dim: 768, label: 'paraphrase-multilingual-mpnet-base-v2' },
            { model: 'all-MiniLM-L6-v2', dim: 384, label: 'all-MiniLM-L6-v2 — lightweight (legacy)', note: 'lightweight_legacy' },
        ],
        // Saved models that do not exist: Settings says so (the server's list).
        embedderMissing: [],
        embedderSaving: false,
        embedderRestarting: false,
        embedderRebuilding: false,
        embedderRebuildStatus: { state: 'idle', model: '', total: 0, done: 0, error: null },
        _embedderPollTimer: null,

        // ── Turn-completion notifications (settings_agent.js) ──
        // Declared here because the template reads them before the loader
        // runs: undeclared, they threw "turnNotify is not defined" on every
        // Settings load (2026-09-26, tests/e2e/test_pages_load_clean.py).
        turnNotify: { enabled: false },
        // Whether Web Push works here (GET /api/push/vapid-public-key's
        // state): 'on', 'not_installed', 'no_key', or '' until read.
        pushState: '',
        turnNotifySaving: false,

        // ── Time Travel (replay / fork) ──
        timeTravel: { max_snapshots: 50, retention_days: 30, auto_maintain: true },
        timeTravelEffective: null,
        timeTravelSaving: false,
        timeTravelRestarting: false,

        // ── Scheduled tasks timezone (cron) ──
        cronTz: { value: 'UTC', source: 'default' },
        cronTzSaving: false,
        cronTzNow: '',
        cronTzOffset: '',
        cronTzError: false,

        /* Every IANA zone the browser knows, not a curated dozen.
         *
         * The list was twelve hand-picked zones. It is a datalist, so an
         * operator in Asia/Karachi could always type their own -- but they
         * got no completion, no confirmation, and a typo only surfaced as a
         * 400 on save. Intl.supportedValuesOf gives roughly 400 zones on
         * any current browser; the hand-picked set stays as the fallback
         * for engines that lack it, and leads so the common choices are
         * still one keystroke away. */
        get cronTzCommon() {
            return [
                'UTC', 'Asia/Kuwait', 'Asia/Riyadh', 'Asia/Dubai', 'Asia/Qatar',
                'Africa/Cairo', 'Europe/London', 'Europe/Berlin', 'Europe/Istanbul',
                'America/New_York', 'America/Chicago', 'America/Los_Angeles',
            ];
        },

        get cronTzAll() {
            try {
                const all = Intl.supportedValuesOf('timeZone');
                if (Array.isArray(all) && all.length) return all;
            } catch (e) { /* older engine — the shortlist still works */ }
            return this.cronTzCommon;
        },

        /* Grouped by region for a real <select>.
         *
         * A free-text field with a datalist let you type a zone that does
         * not exist, which the backend then rejected on save -- correct,
         * but the wrong moment to find out. Four hundred options are a lot
         * for one flat list, so they are grouped by region with the common
         * ones first; native selects also support type-to-jump, so the
         * shortcut the datalist gave is not lost. A value that cannot be
         * typed cannot be mistyped. */
        get cronTzGroups() {
            const common = this.cronTzCommon;
            const groups = [{ label: '★', zones: common.slice() }];
            const byRegion = {};
            for (const z of this.cronTzAll) {
                if (common.includes(z)) continue;
                const region = z.includes('/') ? z.split('/')[0] : 'Other';
                (byRegion[region] = byRegion[region] || []).push(z);
            }
            for (const region of Object.keys(byRegion).sort()) {
                groups.push({ label: region, zones: byRegion[region].sort() });
            }
            return groups;
        },

        // ── Connectors Tab ──
        connectors: { telegram: {}, discord: {}, slack: {}, whatsapp: {}, email: {}, webhook: {} },
        connectorStatuses: {},
        testingConnector: null,
        showTelegramToken: false,

        // ── Unified Providers & Connectors Hub ──
        hubSubtab: 'providers',
        hubProviders: [],
        hubProvidersLoaded: false,
        // Providers that are off and cannot be called fold away (2026-11-08).
        hubShowOffProviders: false,
        hubConnectors: [],
        hubConnectorsLoaded: false,
        // Delivery & Routing (Settings → Providers & Connectors →
        // Platform Connectors): every field the old per-platform cards
        // carried — token, allowed users, guild/workspace, enabled —
        // loaded from /api/connectors (masked ****XXXX round-trip), plus
        // each route's destination and the alert / swarm-output selectors
        // (2026-09-03 v4).
        adapterRouting: {
            tgToken: '', tgEnabled: true, tgAllowed: '', tgMainChat: '',
            tgGroupEnabled: false, tgGroupChat: '', tgGroupToken: '',
            discordToken: '', discordEnabled: true, discordGuild: '', discordAllowed: '', discordChannel: '',
            slackToken: '', slackAppToken: '', slackWorkspace: '', slackAllowed: '', slackEnabled: true, slackChannel: '',
            waToken: '', waEnabled: true, waPhoneId: '', waAppSecret: '', waVerifyToken: '', waAllowed: '', waWebhook: '',
            // Where alerts go and the server status messages moved to
            // Settings -> Alerts (settings_alerts.js).
            swarmRoutes: [],
        },
        adapterRoutingSaving: false,
        adapterRoutingSnapshot: '',
        routingShow: { tgToken: false, tgGroupToken: false, discordToken: false, slackToken: false, slackAppToken: false,
            waToken: false, waAppSecret: false, waVerifyToken: false },
        adapterRoutingTesting: '',
        adapterRoutingTest: null,
        hubProfiles: [],
        hubProfilesLoaded: false,
        // The backup models, each with the provider that would serve it,
        // and usable ones to offer (/api/settings/failover-backup).
        failoverBackup: null,
        // Model details (kazma_core.model_details, providers stage 3), a
        // model's price among them (2026-12-05: the Model prices card is
        // gone; the two disagreed). A save sends only the changed fields.
        modelDetails: [],
        modelDetailsCatalogAsOf: '',
        modelDetailsPriceMax: 1000,
        modelDetailsLoaded: false,
        modelDetailsFailed: false,
        modelDetailsSaving: false,
        // The card lists the models that matter first; search finds the rest.
        modelDetailsQuery: '',
        modelDetailsShowAll: false,
        modelDetailsProvider: '',
        // '' = the tab's own order: the default, then by calls, then yours.
        modelDetailsSort: '',
        modelDetailsSortDir: 1,
        defaultModelRef: '',
        hubProviderModal: false,
        hubConnectorModal: false,
        hubProfileModal: false,
        hubEditingProvider: { name: '', display_name: '', base_url: '', api_key: '', models: '', enabled: true, google_mode: 'ai_studio', project_id: '', location: 'us-central1', preset: '', form: 'key', kind: 'chat', url_as_typed: false, headerRows: [], api_version: '', region: '', aws_access_key_id: '', aws_secret_access_key: '', aws_session_token: '', extraKeys: [], url_hint: '', _existing: false, _has_stored_key: false },
        hubEditingConnector: { name: '', token: '', enabled: true, extras: {} },
        hubEditingProfile: { name: '', provider: '', base_url: '', api_key: '', model: '', _existing: false },
        hubShowProviderKey: false,
        hubShowConnectorToken: false,
        hubShowProfileKey: false,
        hubProviderTested: false,
        hubConnectorTested: false,
        hubTestingProvider: null,
        hubTestingConnector: null,
        hubDiscoveringProvider: null,
        /** Providers whose last discovery failed: their list is an earlier one (FA-107). */
        hubDiscoveryStale: {},
        /** Per-provider filter text for the discovered-models panel */
        modelSearch: {},
        hubTestResult: null,

        // ── MCP Tab ──
        mcpServers: [],
        mcpServersLoaded: false,
        showMcpModal: false,
        newMcpServer: { name: '', transport: 'stdio', command: '', url: '', env: '' },
        testingMcp: null,

        // ── Skills Tab ──
        skills: [],
        skillsLoaded: false,
        skillFilter: '',

        // ── Appearance Tab ──
        // accent_color '' = the theme's own accent. _accentLoaded is what the
        // server holds: Save sends the accent only when the owner changed it,
        // so a default nobody chose is never applied or stored.
        appearance: { theme: 'dark', accent_color: '', font_size: 14 },
        _accentLoaded: '',

        // ── Shortcuts Tab ──
        shortcuts: {},
        shortcutConflicts: [],
        capturingAction: null,

        // ── Account Tab ──
        account: { username: 'admin', created_at: '' },
        apiTokens: [],
        apiTokensLoaded: false,
        sessions: [],
        sessionsLoaded: false,
        // My account's session list shows the first few; the rest open on
        // "Show N more" (2026-12-04).
        sessionsShownFirst: 5,
        sessionsExpanded: false,
        // A member's own model keys (Spaces S2-04): never the keys themselves.
        ownKeys: [],
        ownKeysLoaded: false,
        ownKeysFailed: false,
        ownKeyDraft: {},
        ownKeyShapes: [],
        ownKeyAnswer: {},
        ownKeyBusy: {},
        passwordForm: { old_password: '', new_password: '', confirm_password: '' },
        tokenName: '',
        // The role a new API token acts with; the server's default too.
        tokenRole: 'operator',
        lastCreatedToken: '',
        // SaaS multi-user
        saasStatus: null,
        platformUsers: [],
        platformUsersLoaded: false,
        tenants: [],
        newUser: { username: '', password: '', role: 'operator' },
        newTenant: { id: '', name: '' },

        // ── Tools Tab ──
        tools: [],
        toolsLoaded: false,
        toolSearch: '',
        selectedTool: null,
        toolTestArgs: '{}',
        toolTestResult: null,

        // ── System Tab ──
        logs: [],
        logsLoaded: false,
        logLines: 100,
        diagnostics: {},
        updateInfo: null,
        vaultStatus: { enabled: false, secret_count: 0 },
        // A settings restore runs (preview, confirm, write, restart offer);
        // restoreUndo is the undo preview of the last restore, or null.
        restoring: false,
        restoreUndo: null,

        // ── Packages Tab ──
        pkgCore: [],
        pkgExtras: [],
        pkgTotal: 0,
        pkgPythonVer: '',
        pkgDbBackend: 'sqlite',
        pkgDbUrlSet: false,
        pkgMemory: { status: '', summary: '', headline: '', layers: {}, issues: [] },
        // Open dependency advisories, worded by the server (advisory_words).
        pkgAdvisories: [],
        pkgBrowser: [],
        // The install `kazma setup install` recorded: mode (express, full,
        // custom; null when none was recorded), when, and how many parts.
        pkgInstall: { mode: null, at: null, chosen: 0, total: 0 },
        pkgSearch: '',
        pkgLoading: false,
        pkgLoaded: false,
        pkgInstalling: '',
        pkgInstallMsg: '',
        pkgInstallOk: false,

        // ── Import/Export Tab ──
        exportFormat: 'yaml',
        importData: '',
        importSelective: false,
        importSections: [],
        // Settings key sections; ``model`` and ``skills`` stand for several
        // (settings_ops.js ``_sectionPrefixes``).
        availableSections: ['model', 'agent', 'connectors', 'mcp', 'skills', 'tools', 'safety', 'memory', 'notifications', 'voice', 'appearance', 'shortcuts'],

        // ── Backup Tab ──
        backupRunning: false,
        backupResult: null,
        backupProgressText: '',
        backupProgressPhase: '',
        backupList: [],
        backupListLoaded: false,
        backupRetention: 7,
        offsiteKeep: 7,
        _backupPollId: null,
        // The backup folder on this computer (backup.folder_copy).
        backupFolder: { state: 'off', path: '', repo: '', missing_since: null },
        backupFolderLoaded: false,
        backupFolderLoadFailed: false,
        backupFolderEnabled: false,
        backupFolderPath: '',
        backupFolderKeep: 7,
        backupFolderSaving: false,
        backupFolderTesting: false,
        backupFolderTest: null,
        backupFolderBrowsing: false,
        backupFolderBrowseLoaded: false,
        backupFolderBrowse: { path: '', parent: '', folders: [], drives: [], more: false, problem: '' },
        // The encrypted cloud copy in the S3 card's bucket (backup.encrypted_cloud).
        encryptedCloud: { enabled: false, state: 'off', keep: 7, plain: {}, wal: {}, drill: null, drill_running: false },
        encryptedCloudLoaded: false,
        encryptedCloudLoadFailed: false,
        encryptedCloudEnabled: false,
        encryptedCloudPassphraseOffsite: false,
        encryptedCloudSaving: false,
        encryptedCloudTesting: false,
        encryptedCloudTest: null,
        _encryptedCloudPollId: null,

        // ── Offsite Backup ──
        offsiteConfig: null,
        offsiteProvider: '',
        offsiteEnabled: true,
        offsiteTesting: false,
        offsiteTestResult: null,
        offsiteSaved: false,
        // WebDAV (WD MyCloud / NAS) credentials
        offsiteWebdavUrl: '',
        offsiteWebdavUser: '',
        offsiteWebdavPass: '',
        // FTP (WD MyCloud OS3 / NAS) credentials
        offsiteFtpHost: '',
        offsiteFtpPort: '21',
        offsiteFtpUser: '',
        offsiteFtpPass: '',
        offsiteFtpPath: '',
        // S3 / B2 credentials
        offsiteS3Key: '',
        offsiteS3Secret: '',
        offsiteS3Bucket: '',
        offsiteS3Endpoint: '',
        offsiteS3Region: 'us-east-1',

        // ── Voice Tab ──
        voiceForm: {
            enabled: false,
            tts_reply: true,
            stt_provider: 'openai',
            stt_model: 'default',
            stt_base_url: '',
            tts_provider: 'edgetts',
            tts_voice: 'default',
            // Per-language voices, used when tts_voice is 'auto'. Empty means
            // "use the built-in default for that script".
            tts_voice_en: '',
            tts_voice_ar: '',
            stt_api_key: '',
            stt_language: 'auto',
            tts_output_format: 'mp3',
            livekit_url: '',
            livekit_api_key: '',
            livekit_api_secret: '',
        },
        voiceProviders: { stt: ['openai', 'groq', 'cohere', 'nvidia', 'faster-whisper'], tts: ['edgetts', 'openai', 'nvidia', 'kokoro', 'coqui'], tts_instead: {} },
        voiceModels: [],
        voiceModelsLoaded: false,
        /** Normalized STT options: always [{id, label}] for Alpine x-for */
        sttModelOptions: [],
        sttModelsLoading: false,
        sttModelsLoaded: false,
        sttModelType: 'default',
        sttLanguageType: 'auto',
        ttsVoiceType: 'default',

        // ── Email tab (Connect Gmail / Microsoft — OAuth | IMAP | POP) ──
        emailStatus: {
            active_provider: 'sandbox',
            gmail_configured: false,
            gmail_address: '',
            gmail_auth_mode: 'none',
            gmail_oauth_client_set: false,
            microsoft_configured: false,
            microsoft_address: '',
            microsoft_auth_mode: 'none',
            ms_client_id_set: false,
            ms_tenant_id: 'common',
            imap_configured: false,
            pop_configured: false,
            sandbox_always: true,
            accounts: [],
        },
        emailAccounts: [],
        emailAccountsLoaded: false,
        // "Other accounts": the add-with-a-password form, and a Microsoft
        // account's sign-in by code.
        emailAccountForm: { open: false, alias: '', type: 'gmail', address: '', password: '', host: '', smtp_host: '' },
        accountMsDevice: { user_code: '', verification_uri: '', device_code: '', alias: '' },
        accountMsPolling: false,
        accountMsPollTimer: null,
        emailGmailMode: 'oauth',
        emailMsMode: 'oauth',
        emailGmail: { address: '', app_password: '' },
        emailGmailOAuth: { client_id: '', client_secret: '' },
        emailMs: { client_id: '', client_secret: '', tenant_id: 'common' },
        emailMsProtocol: { address: '', password: '' },
        emailMsDevice: { user_code: '', verification_uri: '', device_code: '', message: '' },
        emailMsConnecting: false,
        emailMsPollTimer: null,
        emailLoading: false,
        emailSaving: false,
        calendarStatus: {
            google_connected: false,
            google_address: '',
            google_ok: '',
            google_oauth_client_set: false,
            outlook_connected: false,
            outlook_address: '',
            outlook_oauth_client_set: false,
            active_provider: 'sandbox',
        },
        // Outlook Calendar's sign-in by code (a redirect Microsoft refuses)
        calendarMsDevice: { user_code: '', verification_uri: '', device_code: '' },
        calendarMsPolling: false,
        calendarMsPollTimer: null,

        // ── X (Twitter) official API ──
        xStatus: {
            configured: false,
            enabled: false,
            kill_switch: false,
            handle: '',
            can_post: false,
            verified_username: '',
            caps: { max_posts_per_day: 8, posts_today: 0, max_posts_per_month: 80, posts_30d: 0 },
            keys_set: { api_key: false, api_key_secret: false, access_token: false, access_token_secret: false },
        },
        xForm: { api_key: '', api_key_secret: '', access_token: '', access_token_secret: '', handle: '', enabled: true, max_posts_per_day: 8, max_posts_per_month: 80 },
        // Set by a read that succeeded: before it the card claims nothing.
        xStatusLoaded: false,
        xLoading: false,
        xSaving: false,
        // The whole X API (/api/x/api-access): the app's Bearer token and
        // Sign in with X. Never a token: the page only says which are set.
        xApi: {
            loaded: false,
            available_auth: { user: false, oauth2: false, app: false },
            operations: { total: 0, callable: 0, refused: 0 },
            bearer_set: false, bearer_from_env: false, client_id: '', client_secret_set: false,
            signed_in: false, account: {}, scopes: [], callback_url: '',
        },
        xApiForm: { bearer_token: '', client_id: '', client_secret: '' },
        xApiEveryScope: false,
        xApiSaving: false,
        // X audit log (append-only x_audit.db; loaded on demand)
        xShowKeys: false,

        // ── X auto-reply (connectors.x.reply.*) ──────────────────────
        // Subjects are the only config in the product where a malformed
        // entry is silently harmless at runtime (stance._parse_subjects
        // skips it), which is right for the server and wrong for the
        // author. The panel validates on save and shows per-subject
        // problems instead of letting a typo become a subject that never
        // fires.
        xReply: {
            reply_style: { language: 'source', dialect: '', slang: 'none', length: 'standard', allow_uncensored_language: false, profanity: 'none' },
            auto_qualification_hold: '', auto_qualification_hold_code: '',
            // The owner's override of the release qualification (x_api.owner_override).
            owner_override: { enabled: false, active: false, reason: 'off', account_ready: false, accepted_by: '', accepted_at: 0 },
            auto_owner_override: '',
            ai: { selection: 'global', provider: '', model: '' }, ai_options: [], ai_roles: [],
            enabled: false, mode: 'off', summoners: [], trigger: '',
            max_replies_per_day: 5, max_replies_per_target_per_day: 1,
            cooldown_per_thread_s: 3600, min_target_followers: 500,
            poll_interval_s: 600, subjects: [],
            summoner_policy: 'allowlist', allow_emoji_mood: true,
            stance_check: true, unmatched: 'skip', use_knowledge: false,
            knowledge_library: '', open_thread_marker: '', close_thread_marker: '', mood_emoji: {},
            post_length: 'full',
            moods: ['professional', 'friendly', 'humorous', 'roast', 'angry', 'dry', 'deadpan', 'supportive'],
            connector_ready: false, can_draft: false, handle: '',
            poller_running: false, live_reason: '', live_reason_code: '', live_reason_values: {},
        },
        xReplyRoleBindings: {},
        xSetupStep: '',
        xSetupJob: 'custom',
        xJobActive: '',
        xJobLimits: {},
        xJobBaseline: '',
        xSetupSteps: ['job', 'connection', 'model', 'sources', 'voice', 'limits', 'preview'],
        xSetupClock: null,
        xSetupSeconds: null,
        xVoiceRequest: '',
        // "Another model" chosen for X's model: the typed box shows.
        xReplyAIModelTyped: false,
        xReplyModelTesting: false,
        xReplyModelResult: null,
        xReplySummonersText: '',
        xReplyReferencesText: '',
        xEditorial: [],
        xEditorialAccount: '',
        xEditorialBaseline: '[]',
        xReplyLibraries: [],
        xReplyLibrariesLoaded: false,
        xReplyLoading: false,
        xReplyLoaded: false,
        xReplySaving: false,
        // The owner override's switch is being written.
        xOverrideBusy: false,
        xReplyProblems: [],
        // The last save's advisories (a missing reference file...): kept on the page.
        xReplyWarnings: [],
        xReplyPolicyBaseline: [],
        xReplyPolicyStaged: false,
        xReplySavedSignature: '',
        xReplyOpen: null,          // index of the expanded subject card
        xReplyPreview: { text: '', handle: '', subject_id: '', mood: '', result: null, busy: false },
        xReplyRecent: [],

        /* The area a tab is in: My account, This space or Install. */
        _tabArea(tab) {
            if (tab === 'account') return 'account';
            if (tab === 'email' || tab === 'x' || tab === 'space_data') return 'space';
            return 'install';
        },

        _tabShown(tab) {
            return this.settingsAreas.indexOf(this._tabArea(tab)) !== -1 && this.tabsOff.indexOf(tab) === -1;
        },

        async init() {
            const self = this;
            let hubLoaded = false;
            self.loading = true;
            const areasRoot = document.getElementById('settings-root');
            const areas = areasRoot && areasRoot.getAttribute('data-areas');
            if (areas) self.settingsAreas = areas.split(',').filter(Boolean);
            const tabsOff = areasRoot && areasRoot.getAttribute('data-tabs-off');
            if (tabsOff) self.tabsOff = tabsOff.split(',').filter(Boolean);
            if (self.settingsAreas.indexOf('install') === -1) {
                // A member's page: nothing of Install is loaded (its routes are
                // the admin's), and the page opens on My account or the tab
                // the address asked for when it is shown here.
                self.loading = false;
                const asked = areasRoot && areasRoot.getAttribute('data-tab');
                await self.onTabChange(asked && self._tabShown(asked) ? asked : 'account');
                return;
            }
            try {
                // Load all settings in parallel
                const [settings, personalities, shortcuts, agentCfg, contextCfg, safetyCfg, appearanceCfg, nonstopCfg] = await Promise.all([
                    self._fetch('/api/settings'),
                    self._fetch('/api/settings/agent/personalities'),
                    self._fetch('/api/settings/shortcuts'),
                    self._fetch('/api/settings/agent'),
                    self._fetch('/api/settings/agent/context'),
                    self._fetch('/api/settings/agent/safety'),
                    self._fetch('/api/settings/appearance'),
                    self._fetch('/api/settings/agent/nonstop'),
                ]);
                if (typeof self.loadFailoverBackup === 'function') self.loadFailoverBackup();

                if (settings) {
                    if (settings.model) Object.assign(self.currentModel, settings.model);
                    if (agentCfg && typeof agentCfg === 'object') {
                        Object.assign(self.agent, agentCfg);
                    } else if (settings.agent) {
                        Object.assign(self.agent, settings.agent);
                    }
                    if (settings.connectors) Object.assign(self.connectors, settings.connectors);
                    if (appearanceCfg) {
                        Object.assign(self.appearance, appearanceCfg);
                        // Only the owner's own choice is shown in the picker
                        // and applied; the server default is not a choice.
                        if (!appearanceCfg.accent_color_chosen) self.appearance.accent_color = '';
                        self._accentLoaded = self.appearance.accent_color || '';
                        delete self.appearance.accent_color_chosen;
                        if (appearanceCfg.accent_color_chosen && typeof self._applyAccentColor === 'function') {
                            self._applyAccentColor(self.appearance.accent_color);
                        }
                        if (appearanceCfg.font_size) {
                            try {
                                const rootEl = document.documentElement;
                                if (rootEl && rootEl._x_dataStack) {
                                    const root = Alpine.$data(rootEl);
                                    if (root) root.fontSize = appearanceCfg.font_size;
                                }
                            } catch (e) { /* ignore font sync */ }
                        }
                    }
                    if (safetyCfg) Object.assign(self.safety, safetyCfg);
                    try {
                        const soul = await self._fetch('/api/commitment/soul/pending');
                        self.soulPending = (soul && soul.pending) || [];
                    } catch (e) {
                        self.soulPending = [];
                    }
                    if (contextCfg) Object.assign(self.context, contextCfg);
                    if (nonstopCfg) Object.assign(self.nonstop, nonstopCfg);
                    const memTenant = settings.memory && settings.memory['memory.tenant_mode'];
                    if (memTenant) self.memoryTenantMode = memTenant;
                }
                if (Array.isArray(personalities)) self.personalities = personalities;
                if (shortcuts && typeof shortcuts === 'object') self.shortcuts = shortcuts;

                const defaults = await self._fetch('/api/settings/models/defaults');
                if (defaults) Object.assign(self.modelDefaults, defaults);

                const saved = await self._fetch('/api/models/saved');
                if (Array.isArray(saved)) self.savedModels = saved;

                // The server's catalog, the one provider list (providers stage 2).
                const catalog = await self._fetch('/api/providers/catalog');
                if (window.ProvidersManager && typeof ProvidersManager.setCatalog === 'function') {
                    ProvidersManager.setCatalog(catalog);
                }

                try {
                    const cfg = await self._fetch('/api/settings/memory/merge-kb');
                    if (cfg) {
                        if (cfg.merge_knowledge_into_chat != null) self.memoryMergeKb = !!cfg.merge_knowledge_into_chat;
                        self.invalidKnowledgeLimit = cfg.max_pages === null;
                        self.knowledgeMaxPages = cfg.max_pages;
                        self.knowledgePageCeiling = cfg.page_ceiling;
                        if (cfg.smart_search != null) self.memorySmartSearch = !!cfg.smart_search;
                        if (cfg.explain_recall != null) self.memoryExplainRecall = !!cfg.explain_recall;
                    }
                } catch (e) { /* optional */ }

                try {
                    const mb = await self._fetch('/api/settings/memory/backends');
                    if (mb && mb.backends) {
                        const b = mb.backends;
                        self.memoryBackends = {
                            mode: b.mode || 'local',
                            embedder: Object.assign({}, self.memoryBackends.embedder, b.embedder || {}),
                            vector: Object.assign({}, self.memoryBackends.vector, b.vector || {}),
                            graph: Object.assign({}, self.memoryBackends.graph, b.graph || {}),
                            state: Object.assign({}, self.memoryBackends.state, b.state || {}),
                            failover: Object.assign({}, self.memoryBackends.failover, b.failover || {}),
                        };
                    }
                    if (mb && mb.capability) {
                        self.memoryBackendsCapability = Object.assign(
                            {}, self.memoryBackendsCapability, mb.capability
                        );
                    }
                    if (mb && mb.state_capability) {
                        self.memoryBackendsStateCap = mb.state_capability;
                    }
                    if (mb && mb.graph_capability) {
                        self.memoryBackendsGraphCap = mb.graph_capability;
                    }
                } catch (e) { /* optional */ }

                // Load unified hub data (the first tab). Do not await
                // voice/STT provider lists here — those can hang and leave
                // the shell on "Loading settings…".
                if (typeof self.loadHubProviders === 'function') {
                    await Promise.all([
                        self.loadHubProviders(),
                        self.loadProviderTidy(),
                        self.loadHubConnectors(),
                        self.loadHubProfiles(),
                        self.loadAdapterRouting(),
                        self.loadModelDetails(),
                    ]);
                    hubLoaded = true;
                }
            } catch (e) {
                console.error('[Settings] Init failed:', e);
            } finally {
                self.loading = false;
            }
            var later = self._loadSecondarySettings;
            if (typeof later === 'function') {
                Promise.resolve(later.call(self)).catch(function (err) {
                    console.error('[Settings] Secondary load failed:', err);
                });
            }

            // Deep-link: /settings?tab=packages (or any valid tab id)
            try {
                const params = new URLSearchParams(window.location.search);
                // Soft navigation runs page scripts BEFORE it pushes the new
                // address, so the address here can still be the page before:
                // a link to /settings?tab=agent from the bell, the Agents page
                // or the Dashboard opened the first tab (2026-11-08). The
                // incoming page carries its own query (data-tab).
                const root = document.getElementById('settings-root');
                let requested = root && root.hasAttribute('data-tab')
                    ? (root.getAttribute('data-tab') || null) : params.get('tab');
                // OAuth round-trip from Backup → Offsite (flag set by
                // connectGoogleDrive/connectOneDrive): the email callback
                // always returns to ?tab=email, but the user was connecting a
                // backup provider — land on the backup tab so the pending
                // auto-select/save in loadOffsiteConfig runs.
                try {
                    if (localStorage.getItem('kazma_offsite_connect_pending')) {
                        requested = 'backup';
                    }
                } catch (e) { /* storage unavailable */ }
                if (requested && requested !== self.tab) {
                    await self.onTabChange(requested, { hubLoaded });
                }
            } catch (e) {
                /* ignore bad query strings */
            }
        },

        async restartServer(opts = {}) {
            const restartNeeded = opts.restartNeeded || (() => this.embedderRestartNeeded());
            const setBusy = opts.setBusy || ((v) => { this.embedderRestarting = v; });
            const title = opts.title || 'Restart server?';
            const message = opts.message || 'The server will restart with the saved embedder config. The page will reconnect automatically. Unsaved chat sessions are persisted.';
            if (!restartNeeded()) {
                showToast(opts.noRestartMsg || _k('settings.core.no_restart_needed_config_already', 'No restart needed — config already matches the running server.'), 'info');
                return;
            }
            const ok = await window.kazmaConfirm({ title, message, danger: true });
            if (!ok) return;
            setBusy(true);
            // Which process answers now: the page reloads when a DIFFERENT
            // one answers. The old process keeps answering for a moment while
            // the guard stops it gracefully, and a fixed 3 s wait reloaded the
            // page onto the server that was about to go away.
            let before = null;
            try {
                const r0 = await fetch('/health/live', { method: 'GET', cache: 'no-store' });
                if (r0.ok) before = ((await r0.json()).build || {}).started_at || null;
            } catch (e) { /* unknown: fall back to the time-based wait */ }
            try {
                const resp = await fetch('/api/settings/system/restart', {
                    method: 'POST',
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                });
                const data = await resp.json();
                if (data.status === 'error') {
                    showToast(window.kazmaErrorText(data, _k('settings.core.restart_failed', 'Restart failed')), 'error');
                    setBusy(false);
                    return;
                }
                showToast(_k('settings.core.restarting_server_the_page_will', 'Restarting server… the page will reload shortly.'), 'info', 5000);
                // Poll the health endpoint until it comes back, then reload.
                const start = Date.now();
                const poll = async () => {
                    try {
                        const r = await fetch('/health/live', { method: 'GET', cache: 'no-store' });
                        if (r.ok) {
                            const started = ((await r.json()).build || {}).started_at || null;
                            const replaced = before !== null
                                ? (started !== null && started !== before)
                                : Date.now() - start > 3000;
                            if (replaced) {
                                window.location.reload();
                                return;
                            }
                        }
                    } catch (e) { /* server down — expected during restart */ }
                    // A graceful reload through the guard: up to a minute to
                    // stop, then the boot.
                    if (Date.now() - start > 180000) {
                        showToast(_k('settings.core.server_did_not_come_back', 'Server did not come back — check the terminal.'), 'error');
                        setBusy(false);
                        return;
                    }
                    setTimeout(poll, 1500);
                };
                setTimeout(poll, 1000);
            } catch (e) {
                showToast(_k('settings.core.restart_request_failed', 'Restart request failed: ') + e.message, 'error');
                setBusy(false);
            }
        },

        async _fetch(url) {
            try {
                var ctrl = typeof AbortController === 'function' ? new AbortController() : null;
                var timer = ctrl ? setTimeout(function () { try { ctrl.abort(); } catch (e) { /* ignore */ } }, 8000) : null;
                const resp = await fetch(url, {
                    credentials: 'same-origin',
                    signal: ctrl ? ctrl.signal : undefined,
                });
                if (timer) clearTimeout(timer);
                // NOTE: the global fetch wrapper (auth-guard.js) now owns the
                // session-expired → /login redirect for 401/403.
                if (resp.status === 401 || resp.status === 403) return null;
                if (!resp.ok) return null;
                return await resp.json();
            } catch (e) {
                return null;
            }
        },

        async _loadSecondarySettings() {
            try {
                const docSettings = await this._fetch('/api/settings/documents');
                if (docSettings && !docSettings.error) {
                    Object.assign(this.documents, docSettings);
                    this._syncWorkerProfileChoice();
                }
            } catch (e) {
                console.error('[Settings] Failed to load document config:', e);
            }
            if (typeof this.loadTurnNotify === 'function') {
                Promise.resolve(this.loadTurnNotify()).catch(function (e) {
                    console.error('[Settings] Failed to load turn notification setting:', e);
                });
            }
            try {
                const voiceSettings = await this._fetch('/api/settings/voice');
                if (voiceSettings) {
                    Object.assign(this.voiceForm, voiceSettings);
                    if (typeof this._syncSttLanguageType === 'function') {
                        this._syncSttLanguageType();
                    }
                }
                const voiceProvs = await this._fetch('/api/voice/providers');
                if (voiceProvs) {
                    if (Array.isArray(voiceProvs.stt)) this.voiceProviders.stt = voiceProvs.stt;
                    if (Array.isArray(voiceProvs.tts)) this.voiceProviders.tts = voiceProvs.tts;
                    // A saved provider its maker stopped, and the one reading instead.
                    if (voiceProvs.tts_instead && typeof voiceProvs.tts_instead === 'object') {
                        this.voiceProviders.tts_instead = voiceProvs.tts_instead;
                    }
                }
                if (typeof this.loadVoiceModels === 'function') {
                    await Promise.all([this.loadVoiceModels(), this.loadSttModels()]);
                }
            } catch (e) {
                console.error('[Settings] Failed to load voice config:', e);
            }
        },

        async onTabChange(newTab, { hubLoaded = false } = {}) {
            // Legacy deep-links → consolidated homes
            var scrollEmbedder = false;
            var subtabParam = '';
            if (newTab === 'connectors' || newTab === 'provider_connectors') {
                this.hubSubtab = 'connectors';
                newTab = 'providers_connectors';
            } else if (newTab === 'models') {
                // Providers & Connectors -> Models (2026-11-08).
                this.hubSubtab = 'models';
                subtabParam = 'models';
                newTab = 'providers_connectors';
            } else if (newTab === 'embedder') {
                scrollEmbedder = true;
                newTab = 'memory';
            }
            // A tab of an area this page does not show is never opened.
            if (!this._tabShown(newTab)) newTab = 'account';
            this.tab = newTab;
            try {
                // Only Settings' own address: before a soft navigation has
                // pushed it, this would rewrite the page the owner came from.
                if (window.location.pathname !== '/settings') throw new Error('not yet on Settings');
                const url = new URL(window.location.href);
                if (newTab && newTab !== 'providers_connectors') {
                    url.searchParams.set('tab', newTab);
                } else if (subtabParam) {
                    url.searchParams.set('tab', subtabParam);
                } else {
                    url.searchParams.delete('tab');
                }
                if (scrollEmbedder) {
                    url.hash = 'memory-embedder-section';
                }
                history.replaceState(null, '', url.pathname + url.search + url.hash);
            } catch (e) {
                /* ignore URL sync errors */
            }
            switch (newTab) {
                case 'providers_connectors':
                    // Models and Connectors deep links select a subtab of the
                    // hub just loaded by init. A second response would replace
                    // the rows and discard edits made while it was in flight.
                    if (hubLoaded) break;
                    await Promise.all([
                        this.loadHubProviders(),
                        this.loadProviderTidy(),
                        this.loadHubConnectors(),
                        this.loadHubProfiles(),
                        this.loadModelDetails(),
                    ]);
                    break;
                case 'models': break; // Loaded on init
                case 'agent': break;
                case 'alerts': await this.loadAlerts(); break;
                case 'memory':
                    await Promise.all([this.loadAboutMe(), this.loadEmbedder(), this.loadTimeTravel(), this.loadCronTimezone()]);
                    if (scrollEmbedder || (window.location.hash || '').includes('embedder')) {
                        setTimeout(function() {
                            var el = document.getElementById('memory-embedder-section');
                            if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
                        }, 80);
                    }
                    break;
                case 'mcp': await this.loadMcpServers(); break;
                case 'skills': await this.loadSkills(); break;
                case 'appearance': break;
                case 'shortcuts': this.shortcutConflicts = this.detectConflicts(); break;
                case 'account': await this.loadAccount(); break;
                case 'people': await this.loadPeople(); this.watchPeople(); break;
                case 'space_data': await this.loadSpaceData(); break;
                case 'tools': await this.loadTools(); break;
                case 'system': await this.loadDiagnostics(); await this.loadLogs(); await this.loadVaultStatus(); await this.loadLogging(); await this.loadSwarmRetention(); await this.loadCheckpointRetention(); await this.loadTurnTimeout(); await this.loadReportUrl(); await this.loadA2a(); await this.loadTurnSpending(); await this.loadChatReasoning(); await this.loadContainerEngine(); await this.loadProxy(); await this.loadRestoreUndo(); break;
                case 'backup': await Promise.all([this.loadBackupList(), this.loadOffsiteConfig(), this.loadBackupFolder(), this.loadEncryptedCloud(), this.syncBackupState()]); break;
                case 'packages': await this.loadPackages(); break;
                case 'import': break;
                case 'voice':
                    await Promise.all([this.loadVoiceModels(), this.loadSttModels()]);
                    break;
                case 'email':
                    await this.loadEmailStatus();
                    break;
                case 'x':
                    await this.loadXStatus();
                    break;
            }
        },
        };
    };
})(typeof window !== "undefined" ? window : globalThis);
