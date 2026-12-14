#!/usr/bin/env bash
# Installs the updater on Debian/Ubuntu and prints the cron line to schedule it.
# Run from any folder, as the user whose crontab will run it: bash deploy/install.sh
set -euo pipefail

# Root needs no sudo, and minimal servers may not have it.
SUDO="sudo"
if [[ $EUID -eq 0 ]]; then SUDO=""; fi

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ "$APP_DIR" =~ [[:space:]%] ]]; then
  echo "Please use a folder path without spaces or % signs: $APP_DIR" >&2
  exit 1
fi
cd "$APP_DIR"

$SUDO apt-get update
# libatomic1 is needed by the Node.js that Playwright bundles.
$SUDO apt-get install -y python3-venv xvfb xauth cron libatomic1

python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/playwright install --with-deps chromium

mkdir -p data
chmod 700 data
if [[ -f data/session.json ]]; then chmod 600 data/session.json; fi
if [[ ! -f .env ]]; then cp .env.example .env; fi
chmod 600 .env  # holds the Naukri password

$SUDO systemctl enable --now cron

# 08:50 in India, written in this server's own timezone, which is what cron uses.
CRON_TIME="$(date -d '08:50 +0530' '+%-M %-H')"

echo
echo "Installed. Test it:"
echo "  bash $APP_DIR/deploy/run.sh check"
echo "  bash $APP_DIR/deploy/run.sh update --now"
echo
echo "Then run 'crontab -e' and add this line (08:50 IST every day):"
echo "$CRON_TIME * * * bash $APP_DIR/deploy/run.sh > $APP_DIR/data/cron.log 2>&1"
