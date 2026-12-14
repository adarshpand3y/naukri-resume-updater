#!/usr/bin/env bash
# Removes the updater's schedule, login, data and Python packages from this machine.
# Run as the user who installed it: bash deploy/uninstall.sh
set -euo pipefail

SUDO="sudo"
if [[ $EUID -eq 0 ]]; then SUDO=""; fi

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BROWSERS="$HOME/.cache/ms-playwright"
cd "$APP_DIR"
if [[ ! -f naukri_updater.py ]]; then
  echo "This does not look like the updater's folder: $APP_DIR" >&2
  exit 1
fi

echo "This permanently deletes:"
echo "  - this user's cron lines that run $APP_DIR/deploy/run.sh"
echo "  - $APP_DIR/.env (Naukri email and password)"
echo "  - $APP_DIR/data (saved login, logs, screenshots and any resume in it)"
echo "  - $APP_DIR/.venv (Python packages)"
read -r -p "Continue? [y/N] " answer
if [[ ! "$answer" =~ ^[Yy]$ ]]; then echo "Nothing was changed."; exit 0; fi

# Remove the schedule first, so no run can start halfway through.
if command -v crontab >/dev/null; then
  current="$(crontab -l 2>/dev/null || true)"
  if grep -qF "$APP_DIR/deploy/run.sh" <<<"$current"; then
    remaining="$(grep -vF "$APP_DIR/deploy/run.sh" <<<"$current" || true)"
    if [[ -n "$remaining" ]]; then crontab - <<<"$remaining"; else crontab -r; fi
    echo "Removed the cron lines."
  else
    echo "No cron lines found for this user."
  fi
fi

# Left over from versions that used a systemd timer.
if [[ -f /etc/systemd/system/naukri-updater.timer ]]; then
  $SUDO systemctl disable --now naukri-updater.timer
  $SUDO rm -f /etc/systemd/system/naukri-updater.service /etc/systemd/system/naukri-updater.timer
  $SUDO systemctl daemon-reload
  echo "Removed the old systemd timer."
fi

if [[ -f data/run.lock ]] && ! flock -n data/run.lock true; then
  echo "An update is running now. Its schedule is gone; run this again when it finishes." >&2
  exit 1
fi

rm -rf .env data .venv __pycache__ tests/__pycache__ .pytest_cache
echo "Removed the login, data and Python packages."

if [[ -d "$BROWSERS" ]]; then
  read -r -p "Also delete Playwright's browsers in $BROWSERS? Say no if another project uses them. [y/N] " answer
  if [[ "$answer" =~ ^[Yy]$ ]]; then rm -rf "$BROWSERS"; echo "Removed the browsers."; fi
fi

echo
echo "Done. To delete the code as well:"
echo "  cd ~ && rm -rf $APP_DIR"
echo "System packages (Xvfb, cron and libraries) were kept, as other programs may use them."
