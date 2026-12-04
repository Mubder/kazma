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
--   * makes the database kazma_vector_template from template0, a template
--     (any login that may create databases may copy it) that no one may
--     connect to, owned by the superuser running this;
--   * makes pgvector's extension in it, and nothing else.
-- Kazma reads what a copy of it holds before using it, and refuses a copy
-- with anything but template0's objects and pgvector's.
--
-- Run it with psql as the superuser, after CREATE EXTENSION vector in
-- Kazma's own database (the Docker setup):
--   docker exec -i kazma-db-win psql -U kazma -d postgres -v ON_ERROR_STOP=1 < deploy/postgres/kazma_vector_template.sql
-- After a pgvector upgrade, run it again (it updates the extension).
-- To take it away:
--   ALTER DATABASE kazma_vector_template IS_TEMPLATE false;
--   DROP DATABASE kazma_vector_template;
-- docs/docs/ops/postgres-and-saas.md ("pgvector and Spaces' second lock").
-- Gate: tests/test_pg_second_lock_arming.py runs this file.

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
