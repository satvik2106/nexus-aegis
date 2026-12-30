#!/bin/sh
# Runs once, on an empty data volume.
set -eu
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v app_password="$APP_DB_PASSWORD" <<'SQL'
CREATE ROLE nexus_app LOGIN PASSWORD :'app_password' NOSUPERUSER NOCREATEDB NOCREATEROLE;
CREATE EXTENSION IF NOT EXISTS vector;
CREATE DATABASE nexus_test;
SQL
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d nexus_test -c 'CREATE EXTENSION IF NOT EXISTS vector'
