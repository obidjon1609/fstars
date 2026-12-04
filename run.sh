#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
mkdir -p logs database
source venv/bin/activate
ulimit -v 307200
while true; do
    python3 main.py >> logs/stdout.log 2>&1 || true
    sleep 3
done
