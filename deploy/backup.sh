#!/usr/bin/env bash
set -euo pipefail
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$HOME/tabi-backups"; mkdir -p "$OUT"
STAMP="$(date +%F)"
python3 -c "import sqlite3,sys; s=sqlite3.connect(sys.argv[1]); d=sqlite3.connect(sys.argv[2]); s.backup(d)" \
  "$APP_DIR/backend/tabi.db" "$OUT/tabi-$STAMP.db"
find "$OUT" -type f -mtime +14 -delete
