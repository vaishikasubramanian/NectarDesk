#!/bin/sh
set -e

echo "Applying Alembic database migrations..."
alembic -c /app/alembic.ini upgrade head

if [ "${RUN_SEED_ON_STARTUP:-false}" = "true" ]; then
  echo "Running idempotent demo seed (RUN_SEED_ON_STARTUP=true)..."
  python -m scripts.seed
fi

echo "Starting NectarDesk backend (single Uvicorn worker for in-process scheduler)..."
exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
