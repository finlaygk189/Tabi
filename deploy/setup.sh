#!/usr/bin/env bash
# Sets Tabi up as a service on the server, next to Yotei, reachable over Tailscale only.
# Run from inside the Tabi folder:  bash deploy/setup.sh
# Safe to run again. Yotei's nightly update runs it when there's a new version.
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${PORT:-5080}"
RUN_USER="$(whoami)"
YOTEI_DIR="${YOTEI_DIR:-$HOME/Yotei}"
ENV="$APP_DIR/.env"

if ! command -v tailscale >/dev/null; then echo "Tailscale isn't installed on this server." >&2; exit 1; fi
TS_IP="$(tailscale ip -4 | head -n1)"
TS_NAME="$(tailscale status --self --json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))' 2>/dev/null || true)"
HOST="${TS_NAME:-$TS_IP}"

touch "$ENV"; chmod 600 "$ENV"

# Password: the same one as Yotei.
if ! grep -q '^TABI_PASSWORD=.' "$ENV"; then
  YP="$(grep '^YOTEI_PASSWORD=' "$YOTEI_DIR/.env" 2>/dev/null | head -n1 | cut -d= -f2- || true)"
  if [ -n "$YP" ]; then
    printf "# Login password (same as Yotei's)\nTABI_PASSWORD=%s\n" "$YP" >> "$ENV"
    echo "Using your Yotei password for Tabi too."
  else
    echo "Choose a password for Tabi."
    while true; do
      read -rsp "Password: " P1; echo; read -rsp "Same again: " P2; echo
      case "$P1" in *"'"*) echo "Please don't use the ' character."; continue ;; esac
      if [ -n "$P1" ] && [ "$P1" = "$P2" ]; then break; fi
      echo "They didn't match (or were empty). Try again."
    done
    printf "TABI_PASSWORD='%s'\n" "$P1" >> "$ENV"
  fi
fi

# Link to Yotei for the savings goal: a shared key.
if [ -f "$YOTEI_DIR/.env" ]; then
  KEY="$(grep '^YOTEI_TOKEN=' "$ENV" | cut -d= -f2- || true)"
  [ -z "$KEY" ] && KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
  sed -i '/^YOTEI_URL=/d; /^YOTEI_TOKEN=/d' "$ENV"
  printf "YOTEI_URL=http://%s:5050\nYOTEI_TOKEN=%s\n" "$TS_IP" "$KEY" >> "$ENV"
  if ! grep -q "^TABI_TOKEN=$KEY\$" "$YOTEI_DIR/.env"; then
    sed -i '/^TABI_TOKEN=/d' "$YOTEI_DIR/.env"
    printf "TABI_TOKEN=%s\n" "$KEY" >> "$YOTEI_DIR/.env"
    sudo systemctl restart yotei 2>/dev/null || true
  fi
  echo "Linked to Yotei (savings goal)."
fi

# Reads receipt photos (English, Chinese and Japanese).
if ! command -v tesseract >/dev/null || ! tesseract --list-langs 2>/dev/null | grep -q chi_sim; then
  echo "Installing the receipt reader (Tesseract)..."
  sudo apt-get install -y -qq tesseract-ocr tesseract-ocr-chi-sim tesseract-ocr-jpn >/dev/null || echo "Couldn't install Tesseract; receipts can still be typed in."
fi

echo "Installing Python packages..."
cd "$APP_DIR/backend"
python3 -m venv .venv
.venv/bin/pip install --quiet --upgrade pip
.venv/bin/pip install --quiet -r requirements.txt
.venv/bin/flask --app app seed

# Your name, so travel mates don't see "Me": take it from Kintore if it's set there, otherwise ask once.
python3 - "$APP_DIR/backend/tabi.db" "$HOME/Kintore/backend/kintore.db" <<'PY'
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1])
if db.execute("SELECT display_name FROM users WHERE id = 1").fetchone()[0] == "Me":
    name = None
    if os.path.exists(sys.argv[2]):
        row = sqlite3.connect(sys.argv[2]).execute("SELECT display_name, username FROM users WHERE id = 1").fetchone()
        if row and row[0] != "Me":
            name = row
    if name:
        db.execute("UPDATE users SET display_name = ?, username = ? WHERE id = 1", name)
        db.commit()
        print(f"Your name in Tabi: {name[0]} (from Kintore).")
    else:
        open(os.path.join(os.path.dirname(sys.argv[1]), ".ask-name"), "w").close()
PY
if [ -f "$APP_DIR/backend/.ask-name" ]; then
  rm -f "$APP_DIR/backend/.ask-name"
  if [ -t 0 ]; then
    read -rp "Your first name (what travel mates see): " NAME
    if [ -n "$NAME" ]; then
      python3 -c 'import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.execute("UPDATE users SET display_name=? WHERE id=1",(sys.argv[2][:30],)); c.commit()' "$APP_DIR/backend/tabi.db" "$NAME"
    fi
  else
    echo "Set your name in Tabi › Settings › You, so travel mates don't see \"Me\"."
  fi
fi

echo "Creating the tabi service..."
sudo tee /etc/systemd/system/tabi.service >/dev/null <<UNIT
[Unit]
Description=Tabi trip planner
After=network-online.target tailscaled.service
Wants=network-online.target

[Service]
User=$RUN_USER
WorkingDirectory=$APP_DIR/backend
ExecStart=$APP_DIR/backend/.venv/bin/gunicorn --workers 1 --threads 4 --bind $TS_IP:$PORT app:app
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now tabi
sudo systemctl restart tabi

echo "Setting up nightly backups (03:50) and phone reminders (every 10 minutes)..."
LINE="50 3 * * * bash $APP_DIR/deploy/backup.sh >/dev/null 2>&1"
REMIND="*/10 * * * * cd $APP_DIR/backend && .venv/bin/flask --app app remind >/dev/null 2>&1"
EXISTING="$(crontab -l 2>/dev/null | grep -v "$APP_DIR/deploy/backup.sh" | grep -v "$APP_DIR/backend && .venv/bin/flask --app app remind" || true)"
printf '%s\n%s\n%s\n' "$EXISTING" "$LINE" "$REMIND" | sed '/^$/d' | crontab -

# Your phone reminders go to the same ntfy topic as Yotei's, unless you've set one in Tabi already.
if [ -f "$HOME/Yotei/backend/yotei.db" ]; then
  python3 - "$APP_DIR/backend/tabi.db" "$HOME/Yotei/backend/yotei.db" <<'PY' || true
import sqlite3, sys
row = sqlite3.connect(sys.argv[2]).execute("SELECT value FROM settings WHERE key = 'ntfy_topic'").fetchone()
if row and row[0]:
    db = sqlite3.connect(sys.argv[1])
    if not db.execute("SELECT value FROM user_settings WHERE user_id = 1 AND key = 'ntfy_topic' AND value != ''").fetchone():
        db.execute("INSERT INTO user_settings (user_id, key, value) VALUES (1, 'ntfy_topic', ?) "
                   "ON CONFLICT(user_id, key) DO UPDATE SET value = excluded.value", (row[0],))
        db.commit()
        print("Tabi's reminders for you use Yotei's ntfy topic.")
PY
fi

# Add (or correct) Tabi's tile on the hub.
if [ -f "$HOME/hub/apps.json" ]; then
  python3 - "$HOME/hub/apps.json" "http://$HOST:$PORT" "https://$HOST:8446" <<'PY'
import json, sys
p = sys.argv[1]; apps = json.load(open(p))
tile = next((a for a in apps if a.get("name") == "Tabi"), None)
if tile is None:
    tile = {"name": "Tabi", "description": "Trips: plans, places, bookings, costs", "icon": "旅", "color": "#0F766E"}
    apps.append(tile)
tile["url"], tile["https_url"] = sys.argv[2], sys.argv[3]
json.dump(apps, open(p, "w"), indent=2, ensure_ascii=False)
PY
  echo "Tabi is on the hub."
fi

sleep 2
HTTPS_URL=""
if [ -n "$TS_NAME" ] && sudo tailscale serve --bg --https=8446 "http://$TS_IP:$PORT" >/dev/null 2>&1; then HTTPS_URL="https://$TS_NAME:8446"; fi

if systemctl is-active --quiet tabi; then
  echo
  echo "Tabi is running. Open:"
  [ -n "$HTTPS_URL" ] && echo "  $HTTPS_URL   (secure, recommended: works with no signal)"
  echo "  http://$HOST:$PORT"
else
  echo "Tabi didn't start. See why with: sudo journalctl -u tabi -n 50" >&2
  exit 1
fi
