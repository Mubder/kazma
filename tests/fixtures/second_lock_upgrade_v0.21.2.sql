-- The schema an install of Kazma v0.21.2 (2026-11-12) has on Postgres: v0.21.2's own store setup
-- (tests/test_pg_app_role._every_store_set_up at that tag) on a fresh postgres:18 database, then
-- pg_dump --schema-only --no-owner --no-privileges, its restrict meta-commands taken out.
-- tests/test_pg_second_lock_arming.py upgrades it to this Kazma and holds it to the second lock's
-- object list (S4-01 step 6, the fifth review).
--
-- PostgreSQL database dump
--


-- Dumped from database version 18.7 (Debian 18.7-1.pgdg13+5)
-- Dumped by pg_dump version 18.7 (Debian 18.7-1.pgdg13+5)

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET transaction_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- Name: kazma_document_audit_guard(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.kazma_document_audit_guard() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'audit events are immutable';
    END IF;
    IF coalesce(current_setting('kazma.document_audit_prune', true), '') <> 'on' THEN
        RAISE EXCEPTION 'audit events may only be pruned by retention';
    END IF;
    RETURN OLD;
END
$$;


SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: checkpoint_blobs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.checkpoint_blobs (
    thread_id text NOT NULL,
    checkpoint_ns text DEFAULT ''::text NOT NULL,
    channel text NOT NULL,
    version text NOT NULL,
    type text NOT NULL,
    blob bytea
);


--
-- Name: checkpoint_migrations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.checkpoint_migrations (
    v integer NOT NULL
);


--
-- Name: checkpoint_writes; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.checkpoint_writes (
    thread_id text NOT NULL,
    checkpoint_ns text DEFAULT ''::text NOT NULL,
    checkpoint_id text NOT NULL,
    task_id text NOT NULL,
    idx integer NOT NULL,
    channel text NOT NULL,
    type text,
    blob bytea NOT NULL,
    task_path text DEFAULT ''::text NOT NULL
);


--
-- Name: checkpoints; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.checkpoints (
    thread_id text NOT NULL,
    checkpoint_ns text DEFAULT ''::text NOT NULL,
    checkpoint_id text NOT NULL,
    parent_checkpoint_id text,
    type text,
    checkpoint jsonb NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL
);


--
-- Name: document_acl; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.document_acl (
    tenant_id text NOT NULL,
    document_id text NOT NULL,
    principal_id text NOT NULL,
    permission text NOT NULL,
    granted_by text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT document_acl_permission_check CHECK ((permission = ANY (ARRAY['read'::text, 'write'::text, 'owner'::text])))
);


--
-- Name: document_artifacts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.document_artifacts (
    id text NOT NULL,
    tenant_id text NOT NULL,
    document_id text NOT NULL,
    version_id text NOT NULL,
    blob_id text NOT NULL,
    artifact_type text NOT NULL,
    metadata_json text DEFAULT '{}'::text NOT NULL,
    created_at timestamp with time zone NOT NULL
);


--
-- Name: document_audit_events; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.document_audit_events (
    id bigint NOT NULL,
    tenant_id text NOT NULL,
    event_type text NOT NULL,
    action text NOT NULL,
    outcome text NOT NULL,
    actor_id text,
    workspace_id text,
    document_id text,
    version_id text,
    job_id text,
    detail_json text DEFAULT '{}'::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: document_audit_events_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.document_audit_events_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: document_audit_events_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.document_audit_events_id_seq OWNED BY public.document_audit_events.id;


--
-- Name: document_blobs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.document_blobs (
    id text NOT NULL,
    tenant_id text NOT NULL,
    sha256 text NOT NULL,
    byte_size integer NOT NULL,
    storage_kind text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT document_blobs_byte_size_check CHECK ((byte_size >= 0)),
    CONSTRAINT document_blobs_storage_kind_check CHECK ((storage_kind = ANY (ARRAY['quarantine'::text, 'originals'::text, 'artifacts'::text])))
);


--
-- Name: document_chunks; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.document_chunks (
    id text NOT NULL,
    tenant_id text NOT NULL,
    library_id text NOT NULL,
    document_id text NOT NULL,
    version_id text NOT NULL,
    source_url text NOT NULL,
    source_sha256 text NOT NULL,
    chunk_index integer NOT NULL,
    chunk_hash text NOT NULL,
    page_start integer NOT NULL,
    page_end integer NOT NULL,
    block_ids_json text NOT NULL,
    block_hashes_json text NOT NULL,
    coordinates_json text NOT NULL,
    provenance_json text NOT NULL,
    metadata_json text NOT NULL,
    index_status text NOT NULL,
    active boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT document_chunks_index_status_check CHECK ((index_status = ANY (ARRAY['indexed'::text, 'failed'::text, 'tombstoned'::text])))
);


--
-- Name: document_intake_mutex; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.document_intake_mutex (
    id integer NOT NULL
);


--
-- Name: document_intake_reservations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.document_intake_reservations (
    token text NOT NULL,
    tenant_id text NOT NULL,
    request_key text NOT NULL,
    request_digest text NOT NULL,
    job_id text NOT NULL,
    byte_size bigint NOT NULL,
    created_epoch double precision NOT NULL,
    active integer DEFAULT 1 NOT NULL,
    publishing integer DEFAULT 0 NOT NULL,
    source_sha256 text DEFAULT ''::text NOT NULL,
    owner text DEFAULT ''::text NOT NULL,
    document_id text DEFAULT ''::text NOT NULL,
    version_id text DEFAULT ''::text NOT NULL,
    created_document integer DEFAULT 0 NOT NULL,
    heartbeat_epoch double precision DEFAULT 0 NOT NULL,
    lease_seconds integer DEFAULT 0 NOT NULL,
    fenced_epoch double precision DEFAULT 0 NOT NULL
);


--
-- Name: document_job_events; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.document_job_events (
    id bigint NOT NULL,
    tenant_id text NOT NULL,
    job_id text NOT NULL,
    event_type text NOT NULL,
    from_state text,
    to_state text NOT NULL,
    from_version integer,
    to_version integer NOT NULL,
    stage text NOT NULL,
    lease_owner text,
    error_code text,
    error_message text,
    created_at timestamp with time zone NOT NULL
);


--
-- Name: document_job_events_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.document_job_events_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: document_job_events_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.document_job_events_id_seq OWNED BY public.document_job_events.id;


--
-- Name: document_jobs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.document_jobs (
    id text NOT NULL,
    tenant_id text NOT NULL,
    workspace_id text NOT NULL,
    document_id text NOT NULL,
    version_id text NOT NULL,
    state text NOT NULL,
    stage text NOT NULL,
    idempotency_key text NOT NULL,
    actor_id text DEFAULT ''::text NOT NULL,
    request_digest text DEFAULT ''::text NOT NULL,
    force_ocr boolean DEFAULT false NOT NULL,
    attempt integer DEFAULT 0 NOT NULL,
    max_attempts integer NOT NULL,
    retry_at timestamp with time zone,
    lease_owner text,
    lease_expires_at timestamp with time zone,
    heartbeat_at timestamp with time zone,
    cancel_requested boolean DEFAULT false NOT NULL,
    error_code text,
    error_message text,
    row_version integer DEFAULT 0 NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL
);


--
-- Name: document_tombstones; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.document_tombstones (
    id text NOT NULL,
    tenant_id text NOT NULL,
    document_id text NOT NULL,
    deleted_by text NOT NULL,
    reason text NOT NULL,
    deleted_at timestamp with time zone NOT NULL
);


--
-- Name: document_versions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.document_versions (
    id text NOT NULL,
    tenant_id text NOT NULL,
    document_id text NOT NULL,
    version_number integer NOT NULL,
    source_blob_id text NOT NULL,
    source_sha256 text NOT NULL,
    original_filename text NOT NULL,
    mime_type text NOT NULL,
    metadata_json text DEFAULT '{}'::text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT document_versions_version_number_check CHECK ((version_number > 0))
);


--
-- Name: documents; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.documents (
    id text NOT NULL,
    tenant_id text NOT NULL,
    owner_id text NOT NULL,
    title text NOT NULL,
    current_version_id text,
    metadata_json text DEFAULT '{}'::text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    deleted_at timestamp with time zone
);


--
-- Name: kazma_beliefs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.kazma_beliefs (
    id text NOT NULL,
    tenant_id text NOT NULL,
    subject text,
    predicate text,
    predicate_type text,
    object text,
    confidence double precision,
    structural_importance integer,
    source_trust_weight double precision,
    valid_from double precision,
    valid_until double precision,
    invalidated_at double precision,
    metadata_json text
);


--
-- Name: kazma_chat_sessions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.kazma_chat_sessions (
    tenant_id text DEFAULT 'default'::text NOT NULL,
    session_id text NOT NULL,
    messages jsonb DEFAULT '[]'::jsonb NOT NULL,
    created_at text DEFAULT ''::text,
    updated_at text DEFAULT ''::text,
    total_cost double precision DEFAULT 0,
    total_tokens integer DEFAULT 0,
    thread_id text DEFAULT ''::text,
    title text DEFAULT ''::text,
    archived boolean DEFAULT false,
    pinned boolean DEFAULT false
);


--
-- Name: kazma_episodes; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.kazma_episodes (
    id text NOT NULL,
    tenant_id text NOT NULL,
    session_id text,
    turn_number integer,
    user_text text,
    assistant_text text,
    summary_text text,
    tier text,
    structural_importance integer,
    created_at double precision,
    metadata_json text
);


--
-- Name: kazma_platform_users; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.kazma_platform_users (
    user_id text NOT NULL,
    username text NOT NULL,
    password_hash text NOT NULL,
    role text DEFAULT 'operator'::text NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now(),
    meta jsonb DEFAULT '{}'::jsonb
);


--
-- Name: kazma_settings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.kazma_settings (
    key text NOT NULL,
    value text NOT NULL,
    category text DEFAULT 'general'::text,
    updated_at timestamp with time zone DEFAULT now()
);


--
-- Name: kazma_swarm_tasks; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.kazma_swarm_tasks (
    id text NOT NULL,
    type text NOT NULL,
    prompt text NOT NULL,
    status text NOT NULL,
    workers jsonb DEFAULT '[]'::jsonb,
    result jsonb,
    context text DEFAULT ''::text,
    metadata jsonb DEFAULT '{}'::jsonb,
    created_at text NOT NULL,
    started_at text,
    completed_at text,
    cost double precision DEFAULT 0,
    tokens integer DEFAULT 0
);


--
-- Name: kazma_web_sessions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.kazma_web_sessions (
    session_hash text NOT NULL,
    payload jsonb NOT NULL,
    expires_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now()
);


--
-- Name: document_audit_events id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_audit_events ALTER COLUMN id SET DEFAULT nextval('public.document_audit_events_id_seq'::regclass);


--
-- Name: document_job_events id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_job_events ALTER COLUMN id SET DEFAULT nextval('public.document_job_events_id_seq'::regclass);


--
-- Name: checkpoint_blobs checkpoint_blobs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.checkpoint_blobs
    ADD CONSTRAINT checkpoint_blobs_pkey PRIMARY KEY (thread_id, checkpoint_ns, channel, version);


--
-- Name: checkpoint_migrations checkpoint_migrations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.checkpoint_migrations
    ADD CONSTRAINT checkpoint_migrations_pkey PRIMARY KEY (v);


--
-- Name: checkpoint_writes checkpoint_writes_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.checkpoint_writes
    ADD CONSTRAINT checkpoint_writes_pkey PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx);


--
-- Name: checkpoints checkpoints_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.checkpoints
    ADD CONSTRAINT checkpoints_pkey PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id);


--
-- Name: document_acl document_acl_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_acl
    ADD CONSTRAINT document_acl_pkey PRIMARY KEY (tenant_id, document_id, principal_id);


--
-- Name: document_artifacts document_artifacts_id_tenant_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_artifacts
    ADD CONSTRAINT document_artifacts_id_tenant_id_key UNIQUE (id, tenant_id);


--
-- Name: document_artifacts document_artifacts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_artifacts
    ADD CONSTRAINT document_artifacts_pkey PRIMARY KEY (id);


--
-- Name: document_artifacts document_artifacts_tenant_id_version_id_artifact_type_blob__key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_artifacts
    ADD CONSTRAINT document_artifacts_tenant_id_version_id_artifact_type_blob__key UNIQUE (tenant_id, version_id, artifact_type, blob_id);


--
-- Name: document_audit_events document_audit_events_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_audit_events
    ADD CONSTRAINT document_audit_events_pkey PRIMARY KEY (id);


--
-- Name: document_blobs document_blobs_id_tenant_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_blobs
    ADD CONSTRAINT document_blobs_id_tenant_id_key UNIQUE (id, tenant_id);


--
-- Name: document_blobs document_blobs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_blobs
    ADD CONSTRAINT document_blobs_pkey PRIMARY KEY (id);


--
-- Name: document_blobs document_blobs_tenant_id_sha256_storage_kind_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_blobs
    ADD CONSTRAINT document_blobs_tenant_id_sha256_storage_kind_key UNIQUE (tenant_id, sha256, storage_kind);


--
-- Name: document_chunks document_chunks_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_chunks
    ADD CONSTRAINT document_chunks_pkey PRIMARY KEY (tenant_id, library_id, id);


--
-- Name: document_chunks document_chunks_tenant_id_library_id_version_id_chunk_index_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_chunks
    ADD CONSTRAINT document_chunks_tenant_id_library_id_version_id_chunk_index_key UNIQUE (tenant_id, library_id, version_id, chunk_index);


--
-- Name: document_intake_mutex document_intake_mutex_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_intake_mutex
    ADD CONSTRAINT document_intake_mutex_pkey PRIMARY KEY (id);


--
-- Name: document_intake_reservations document_intake_reservations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_intake_reservations
    ADD CONSTRAINT document_intake_reservations_pkey PRIMARY KEY (token);


--
-- Name: document_job_events document_job_events_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_job_events
    ADD CONSTRAINT document_job_events_pkey PRIMARY KEY (id);


--
-- Name: document_job_events document_job_events_unique; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_job_events
    ADD CONSTRAINT document_job_events_unique UNIQUE (tenant_id, job_id, to_version);


--
-- Name: document_jobs document_jobs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_jobs
    ADD CONSTRAINT document_jobs_pkey PRIMARY KEY (id);


--
-- Name: document_jobs document_jobs_tenant_idem; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_jobs
    ADD CONSTRAINT document_jobs_tenant_idem UNIQUE (tenant_id, idempotency_key);


--
-- Name: document_tombstones document_tombstones_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_tombstones
    ADD CONSTRAINT document_tombstones_pkey PRIMARY KEY (id);


--
-- Name: document_tombstones document_tombstones_tenant_id_document_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_tombstones
    ADD CONSTRAINT document_tombstones_tenant_id_document_id_key UNIQUE (tenant_id, document_id);


--
-- Name: document_versions document_versions_id_tenant_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_versions
    ADD CONSTRAINT document_versions_id_tenant_id_key UNIQUE (id, tenant_id);


--
-- Name: document_versions document_versions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_versions
    ADD CONSTRAINT document_versions_pkey PRIMARY KEY (id);


--
-- Name: document_versions document_versions_tenant_id_document_id_source_sha256_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_versions
    ADD CONSTRAINT document_versions_tenant_id_document_id_source_sha256_key UNIQUE (tenant_id, document_id, source_sha256);


--
-- Name: document_versions document_versions_tenant_id_document_id_version_number_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_versions
    ADD CONSTRAINT document_versions_tenant_id_document_id_version_number_key UNIQUE (tenant_id, document_id, version_number);


--
-- Name: documents documents_id_tenant_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.documents
    ADD CONSTRAINT documents_id_tenant_id_key UNIQUE (id, tenant_id);


--
-- Name: documents documents_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.documents
    ADD CONSTRAINT documents_pkey PRIMARY KEY (id);


--
-- Name: kazma_beliefs kazma_beliefs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kazma_beliefs
    ADD CONSTRAINT kazma_beliefs_pkey PRIMARY KEY (id);


--
-- Name: kazma_chat_sessions kazma_chat_sessions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kazma_chat_sessions
    ADD CONSTRAINT kazma_chat_sessions_pkey PRIMARY KEY (tenant_id, session_id);


--
-- Name: kazma_episodes kazma_episodes_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kazma_episodes
    ADD CONSTRAINT kazma_episodes_pkey PRIMARY KEY (id);


--
-- Name: kazma_platform_users kazma_platform_users_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kazma_platform_users
    ADD CONSTRAINT kazma_platform_users_pkey PRIMARY KEY (user_id);


--
-- Name: kazma_platform_users kazma_platform_users_username_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kazma_platform_users
    ADD CONSTRAINT kazma_platform_users_username_key UNIQUE (username);


--
-- Name: kazma_settings kazma_settings_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kazma_settings
    ADD CONSTRAINT kazma_settings_pkey PRIMARY KEY (key);


--
-- Name: kazma_swarm_tasks kazma_swarm_tasks_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kazma_swarm_tasks
    ADD CONSTRAINT kazma_swarm_tasks_pkey PRIMARY KEY (id);


--
-- Name: kazma_web_sessions kazma_web_sessions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kazma_web_sessions
    ADD CONSTRAINT kazma_web_sessions_pkey PRIMARY KEY (session_hash);


--
-- Name: checkpoint_blobs_thread_id_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX checkpoint_blobs_thread_id_idx ON public.checkpoint_blobs USING btree (thread_id);


--
-- Name: checkpoint_writes_thread_id_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX checkpoint_writes_thread_id_idx ON public.checkpoint_writes USING btree (thread_id);


--
-- Name: checkpoints_thread_id_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX checkpoints_thread_id_idx ON public.checkpoints USING btree (thread_id);


--
-- Name: idx_chat_sessions_updated; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_chat_sessions_updated ON public.kazma_chat_sessions USING btree (updated_at);


--
-- Name: idx_document_intake_request; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX idx_document_intake_request ON public.document_intake_reservations USING btree (tenant_id, request_key) WHERE (active = 1);


--
-- Name: idx_document_intake_window; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_document_intake_window ON public.document_intake_reservations USING btree (tenant_id, created_epoch);


--
-- Name: idx_kazma_bel_tenant; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_kazma_bel_tenant ON public.kazma_beliefs USING btree (tenant_id);


--
-- Name: idx_kazma_ep_tenant; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_kazma_ep_tenant ON public.kazma_episodes USING btree (tenant_id);


--
-- Name: idx_pg_audit_tenant_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_pg_audit_tenant_id ON public.document_audit_events USING btree (tenant_id, id DESC);


--
-- Name: idx_pg_blobs_tenant_sha; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_pg_blobs_tenant_sha ON public.document_blobs USING btree (tenant_id, sha256);


--
-- Name: idx_pg_document_job_events; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_pg_document_job_events ON public.document_job_events USING btree (tenant_id, job_id, id);


--
-- Name: idx_pg_document_jobs_claim; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_pg_document_jobs_claim ON public.document_jobs USING btree (state, retry_at, lease_expires_at, created_at);


--
-- Name: idx_pg_document_jobs_tenant; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_pg_document_jobs_tenant ON public.document_jobs USING btree (tenant_id, document_id, version_id);


--
-- Name: idx_pg_documents_tenant_updated; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_pg_documents_tenant_updated ON public.documents USING btree (tenant_id, updated_at);


--
-- Name: idx_pg_versions_tenant_document; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_pg_versions_tenant_document ON public.document_versions USING btree (tenant_id, document_id, version_number);


--
-- Name: idx_swarm_tasks_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_swarm_tasks_status ON public.kazma_swarm_tasks USING btree (status);


--
-- Name: idx_web_sessions_exp; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_web_sessions_exp ON public.kazma_web_sessions USING btree (expires_at);


--
-- Name: document_audit_events document_audit_guard; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER document_audit_guard BEFORE DELETE OR UPDATE ON public.document_audit_events FOR EACH ROW EXECUTE FUNCTION public.kazma_document_audit_guard();


--
-- PostgreSQL database dump complete
--


