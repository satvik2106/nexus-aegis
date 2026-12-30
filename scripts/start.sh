#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
python scripts/setup_env.py
docker compose up --build -d --wait
echo 'Web: http://localhost:3000   API docs: http://localhost:8000/api/docs   Mail: http://localhost:58025'
