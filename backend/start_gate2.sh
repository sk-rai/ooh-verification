#!/bin/sh
set -eu

# Render supplies a PostgreSQL connection URL. Normalize it for SQLAlchemy's
# async engine without printing credentials or running database migrations.
case "${DATABASE_URL:-}" in
    postgres://*) export DATABASE_URL="postgresql+asyncpg://${DATABASE_URL#postgres://}" ;;
    postgresql://*) export DATABASE_URL="postgresql+asyncpg://${DATABASE_URL#postgresql://}" ;;
esac

exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
