#!/bin/sh
# Start AgriGuardian in a Hugging Face Space container.
set -e
mkdir -p /tmp/agriguardian/uploads/analyses /tmp/agriguardian/uploads/drone /tmp/agriguardian/uploads/soil
if [ -n "$SUPABASE_SECRET_KEY" ]; then export AGRIGUARDIAN_STORAGE=supabase; else export AGRIGUARDIAN_STORAGE=local; fi
if [ -n "$DATABASE_URL" ]; then
  # Additive migrations only (see database/migrations); a failure stops the start so nothing runs half-migrated.
  alembic upgrade head
else
  echo "DATABASE_URL is not set yet: add it under Space Settings -> Variables and secrets. Starting without a database."
fi
exec uvicorn backend.app.space_app:app --host 0.0.0.0 --port 7860 --proxy-headers --forwarded-allow-ips='*'
