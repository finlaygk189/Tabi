#!/usr/bin/env bash
# Updates Tabi on its own (used when Yotei isn't on this server; otherwise Yotei's update.sh does everything).
set -uo pipefail
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
echo "=== Update started $(date '+%Y-%m-%d %H:%M') ==="
OLD="$(git -C "$APP_DIR" rev-parse HEAD)"
if git -C "$APP_DIR" pull --ff-only -q; then
  if [ "$OLD" != "$(git -C "$APP_DIR" rev-parse HEAD)" ]; then
    echo "Tabi: new version $(git -C "$APP_DIR" log -1 --format='%h %s')"
    bash "$APP_DIR/deploy/setup.sh" </dev/null | tail -n 2
  else
    echo "Tabi is up to date."
  fi
else
  echo "Tabi: couldn't update."
fi
echo "=== Done $(date '+%H:%M') ==="
