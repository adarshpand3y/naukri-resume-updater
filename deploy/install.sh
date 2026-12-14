#!/usr/bin/env bash
# Installs the updater on Debian/Ubuntu and prints the cron lines to schedule it.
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

echo
echo "Installed. Test it:"
echo "  bash $APP_DIR/deploy/run.sh check"
echo "  bash $APP_DIR/deploy/run.sh update --now"
echo
echo "Then run 'crontab -e' and add these lines (08:50 and 14:00 IST every day):"
for INDIA_TIME in 08:50 14:00; do
  # Cron uses this server's own timezone, so convert from India time.
  CRON_TIME="$(date -d "$INDIA_TIME +0530" '+%-M %-H')"
  echo "$CRON_TIME * * * bash $APP_DIR/deploy/run.sh > $APP_DIR/data/cron.log 2>&1"
done
