#!/bin/bash
# Runs once, automatically, right after Patroni initializes the cluster on
# the very first node to bootstrap (see bootstrap.post_bootstrap in
# patroni.yml). Patroni passes a libpq connection string to the newly
# created superuser as the first argument.
#
# Four things happen here, all idempotent even though this is only meant
# to run once per cluster lifetime:
#
# 1. Create the replication role explicitly. Patroni does NOT create this
#    role automatically from PATRONI_REPLICATION_USERNAME/PASSWORD — those
#    variables are only used for connecting/authenticating as that role,
#    not for creating it. Without this step, replicas fail pg_basebackup
#    with "role does not exist" and can end up bootstrapping their own,
#    independent (and incompatible) cluster instead of joining this one —
#    the real root cause behind a whole class of "system ID mismatch"
#    failures seen during development.
# 2. Create the application database (POSTGRES_DB) — Patroni's initdb only
#    creates the default 'postgres' database, unlike the official postgres
#    image's entrypoint, which reads POSTGRES_DB itself.
# 3. Create pgbouncer_auth (PgBouncer's auth_query technical role) and two
#    demo roles (analytics_readonly, etl_writer) for Issue #9's
#    role-based access verification.
# 4. Create the auth_query lookup function PgBouncer uses to authenticate
#    any role without a static userlist.txt entry per role, and grant
#    default privileges so tables created later (via `make migrate`)
#    automatically pick up the right access for the demo roles.
set -euo pipefail

CONNSTR="$1"
APP_DB="${POSTGRES_DB:-postgres_pitch}"
# Admin (superuser) name. Patroni does NOT pass PATRONI_* variables into
# the post_bootstrap subprocess, so PATRONI_SUPERUSER_USERNAME is empty
# here. docker-compose.yml therefore also exports a plain POSTGRES_USER.
# If that is ever missing, ask the server itself: $1 is a libpq connection
# string to the freshly created superuser, so current_user is the admin.
ADMIN_USER="${POSTGRES_USER:-}"
if [ -z "$ADMIN_USER" ]; then
  ADMIN_USER="$(psql "$CONNSTR" -Atqc 'select current_user' 2>/dev/null || true)"
fi
if [ -z "$ADMIN_USER" ]; then
  echo "post_bootstrap.sh: no admin username found (checked POSTGRES_USER and current_user via psql)" >&2
  exit 1
fi
# Prefer the plain (non-PATRONI_-prefixed) vars, which are reliably passed
# to this script; fall back to the PATRONI_-prefixed ones in case that
# ever changes. See the comment on these vars in docker-compose.yml.
REPL_USER="${POSTGRES_REPLICATION_USER:-${PATRONI_REPLICATION_USERNAME:-replicator}}"
REPL_PASSWORD="${POSTGRES_REPLICATION_PASSWORD:-${PATRONI_REPLICATION_PASSWORD:-}}"

if [ -z "$REPL_PASSWORD" ]; then
  echo "post_bootstrap.sh: no replication password found in environment" \
       "(checked POSTGRES_REPLICATION_PASSWORD and PATRONI_REPLICATION_PASSWORD)" >&2
  exit 1
fi

# Direct bash interpolation, not psql's `:'var'` substitution — that
# turned out not to work reliably inside a DO $$ ... $$ block (observed:
# psql sent the literal text ":'repl_user'" to the server instead of
# substituting it, causing a syntax error). This assumes REPL_USER/
# REPL_PASSWORD contain no single quotes — true for this project (see
# .env.example), but worth knowing if that ever changes.
psql "$CONNSTR" -v ON_ERROR_STOP=1 <<SQL
DO \$\$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '${REPL_USER}') THEN
    CREATE ROLE ${REPL_USER} WITH REPLICATION LOGIN ENCRYPTED PASSWORD '${REPL_PASSWORD}';
  END IF;
END
\$\$;
SQL

psql "$CONNSTR" -v ON_ERROR_STOP=1 <<SQL
SELECT 'CREATE DATABASE ${APP_DB}'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = '${APP_DB}')\gexec
SQL

# --- PgBouncer auth_query role -------------------------------------------
# PgBouncer authenticates real users via auth_query (a lookup function),
# not a static userlist.txt entry per role — that would mean hand-adding
# an entry every time a new role is created. pgbouncer_auth is the one
# technical role PgBouncer itself connects as to run that lookup; it has
# no access to data, only EXECUTE on the lookup function below.
PGBOUNCER_AUTH_USER="${PGBOUNCER_AUTH_USER:-pgbouncer_auth}"
PGBOUNCER_AUTH_PASSWORD="${PGBOUNCER_AUTH_PASSWORD:-}"

# --- Demo roles for Iteration 1 role-based access verification ----------
# analytics_readonly: SELECT only. etl_writer: SELECT/INSERT/UPDATE, no
# DELETE, TRUNCATE or DDL. SELECT is needed to upsert: ON CONFLICT with a
# conflict target, RETURNING and UPDATE ... WHERE all read the table.
# Deliberately lightweight — the full security posture (SCRAM, pg_hba
# hardening, least-privilege audit, pgAudit) is tracked separately in
# Iteration 5.
ANALYTICS_READONLY_PASSWORD="${ANALYTICS_READONLY_PASSWORD:-}"
ETL_WRITER_PASSWORD="${ETL_WRITER_PASSWORD:-}"

for pair in "PGBOUNCER_AUTH_PASSWORD:$PGBOUNCER_AUTH_PASSWORD" \
            "ANALYTICS_READONLY_PASSWORD:$ANALYTICS_READONLY_PASSWORD" \
            "ETL_WRITER_PASSWORD:$ETL_WRITER_PASSWORD"; do
  name="${pair%%:*}"
  value="${pair#*:}"
  if [ -z "$value" ]; then
    echo "post_bootstrap.sh: $name is not set in the environment" >&2
    exit 1
  fi
done

# pgbouncer_auth is stored with an MD5 password secret on purpose (all
# other roles use PostgreSQL's default, SCRAM-SHA-256). PgBouncer logs in
# to PostgreSQL as this role using whatever the edoburu image writes into
# userlist.txt from DB_USER/DB_PASSWORD (plaintext or an MD5 hash) — an
# MD5 hash can only authenticate against an MD5 secret, while a SCRAM
# secret needs plaintext or a SCRAM verifier. An MD5-stored secret works
# in both cases. Known trade-off for this one technical role that has no
# data access; revisit together with the rest of auth in Iteration 5
# (Security), e.g. by generating a SCRAM verifier into userlist.txt.
psql "$CONNSTR" -v ON_ERROR_STOP=1 <<SQL
SET password_encryption = 'md5';
DO \$\$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '${PGBOUNCER_AUTH_USER}') THEN
    CREATE ROLE ${PGBOUNCER_AUTH_USER} WITH LOGIN ENCRYPTED PASSWORD '${PGBOUNCER_AUTH_PASSWORD}';
  END IF;
END
\$\$;
SQL

psql "$CONNSTR" -v ON_ERROR_STOP=1 <<SQL
DO \$\$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'analytics_readonly') THEN
    CREATE ROLE analytics_readonly WITH LOGIN ENCRYPTED PASSWORD '${ANALYTICS_READONLY_PASSWORD}';
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'etl_writer') THEN
    CREATE ROLE etl_writer WITH LOGIN ENCRYPTED PASSWORD '${ETL_WRITER_PASSWORD}';
  END IF;
END
\$\$;
SQL

# Everything below is scoped to the application database specifically
# (the lookup function and grants only make sense there). Connect with
# the same $CONNSTR Patroni gave us (works regardless of whether it's a
# keyword/value string or a URI), then switch database with psql's own
# \c meta-command — reuses the same host/port/user/password, just
# changes dbname, so it works no matter what format $CONNSTR is in.
#
# NOTE: an earlier version of this script tried to build a second
# connection string by appending "dbname=${APP_DB}" as text onto
# $CONNSTR. That silently didn't work — Patroni's connstring here isn't
# guaranteed to be in the keyword/value form that trick assumes — so the
# function below ended up created in the wrong database, and PgBouncer's
# auth_query failed with "function public.user_lookup(unknown) does not
# exist" even though the role itself authenticated fine. \c avoids the
# guesswork entirely.
psql "$CONNSTR" -v ON_ERROR_STOP=1 <<SQL
\c ${APP_DB}

-- Standard PgBouncer auth_query pattern: a SECURITY DEFINER function so
-- PgBouncer can look up any role's password hash without being a
-- superuser itself, and without needing a static userlist.txt entry for
-- every application role. See:
-- https://www.pgbouncer.org/config.html#auth_query
CREATE OR REPLACE FUNCTION public.user_lookup(in i_username text, out uname text, out phash text)
RETURNS record AS \$\$
BEGIN
    SELECT usename, passwd FROM pg_catalog.pg_shadow
    WHERE usename = i_username INTO uname, phash;
    RETURN;
END;
\$\$ LANGUAGE plpgsql SECURITY DEFINER;

REVOKE ALL ON FUNCTION public.user_lookup(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.user_lookup(text) TO ${PGBOUNCER_AUTH_USER};

-- Applied via ALTER DEFAULT PRIVILEGES, not GRANT ... ON ALL TABLES,
-- because at this point in the bootstrap process the schema hasn't been
-- applied yet (see \`make migrate\` in the Makefile / db/migrations/).
-- This way, whatever tables the schema migration creates afterwards
-- automatically pick up the right grants without re-running anything.
ALTER DEFAULT PRIVILEGES FOR ROLE ${ADMIN_USER} IN SCHEMA public
  GRANT SELECT ON TABLES TO analytics_readonly;
ALTER DEFAULT PRIVILEGES FOR ROLE ${ADMIN_USER} IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE ON TABLES TO etl_writer;
-- INSERT into a table with a SERIAL/BIGSERIAL column (most of ours) also
-- needs USAGE on the backing sequence, or it fails with "permission
-- denied for sequence" even though INSERT on the table itself is granted.
ALTER DEFAULT PRIVILEGES FOR ROLE ${ADMIN_USER} IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO etl_writer;

-- Also grant on anything that might already exist, for idempotency if
-- this is ever re-run manually during troubleshooting after the schema
-- is already applied.
GRANT SELECT ON ALL TABLES IN SCHEMA public TO analytics_readonly;
GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO etl_writer;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO etl_writer;
SQL
