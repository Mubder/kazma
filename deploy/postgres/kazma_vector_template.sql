-- Give Spaces' second lock a template with pgvector in it (S4-01 step 6),
-- on a server whose Kazma keeps memory's vectors in pgvector.
--
-- The second lock compares each of its tables with the same table Kazma
-- makes in a scratch database of its own (kazma_core/db/reference_schema.py).
-- pgvector is not a trusted extension: only a superuser can make it in a
-- database, and Kazma's login (kazma_app, deploy/postgres/kazma_app_role.sql)
-- is not one. Without this template the second lock says that pgvector's
-- table cannot be compared, and never lets a second person in.
--
-- What it does, safe to run again:
--   * refuses to run as a role that is not a superuser, and refuses a
--     database kazma_vector_template that a role that is not a superuser
--     owns (a login with CREATEDB alone can make one first; Kazma uses only
--     a superuser's, and says so of any other);
--   * makes the database kazma_vector_template from template0, a template
--     (any login that may create databases may copy it) that no one may
--     connect to, owned by the superuser running this;
--   * makes pgvector's extension in it, and nothing else.
-- Kazma reads what a copy of it holds before using it, and refuses a copy
-- with anything but template0's objects and pgvector's, or without pgvector.
--
-- Run it with psql as the superuser, after CREATE EXTENSION vector in
-- Kazma's own database (the Docker setup):
--   docker exec -i kazma-db-win psql -U kazma -d postgres -v ON_ERROR_STOP=1 < deploy/postgres/kazma_vector_template.sql
-- After a pgvector upgrade, run it again (it updates the extension).
-- To take it away (also the way out of a refusal below, as the superuser):
--   ALTER DATABASE kazma_vector_template IS_TEMPLATE false;
--   DROP DATABASE kazma_vector_template;
-- docs/docs/ops/postgres-and-saas.md ("pgvector and Spaces' second lock").
-- Gate: tests/test_pg_second_lock_arming.py runs this file.

DO $$
BEGIN
    IF NOT (SELECT r.rolsuper FROM pg_catalog.pg_roles r WHERE r.rolname OPERATOR(pg_catalog.=) CURRENT_USER) THEN
        RAISE EXCEPTION 'kazma_vector_template.sql must run as a superuser: % is not one (only a superuser makes pgvector, and Kazma uses only a template a superuser owns)', CURRENT_USER;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_database d JOIN pg_catalog.pg_roles r ON r.oid OPERATOR(pg_catalog.=) d.datdba
               WHERE d.datname OPERATOR(pg_catalog.=) 'kazma_vector_template' AND NOT r.rolsuper) THEN
        RAISE EXCEPTION 'kazma_vector_template exists and its owner is not a superuser: Kazma never uses it. As the superuser, drop it (ALTER DATABASE kazma_vector_template IS_TEMPLATE false; DROP DATABASE kazma_vector_template) and run this again';
    END IF;
END
$$;

SELECT 'CREATE DATABASE kazma_vector_template TEMPLATE template0 IS_TEMPLATE true'
WHERE NOT EXISTS (SELECT 1 FROM pg_catalog.pg_database WHERE datname = 'kazma_vector_template')
\gexec

ALTER DATABASE kazma_vector_template IS_TEMPLATE true;
ALTER DATABASE kazma_vector_template ALLOW_CONNECTIONS true;

\connect kazma_vector_template

CREATE EXTENSION IF NOT EXISTS vector SCHEMA public;
ALTER EXTENSION vector UPDATE;

\connect postgres

ALTER DATABASE kazma_vector_template ALLOW_CONNECTIONS false;
