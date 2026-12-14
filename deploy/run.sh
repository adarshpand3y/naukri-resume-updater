#!/usr/bin/env bash
# Runs the updater on a virtual display. Used by cron and by hand:
#   bash deploy/run.sh                 same as: update
#   bash deploy/run.sh update --now
#   bash deploy/run.sh check
set -euo pipefail
umask 077
cd "$(dirname "${BASH_SOURCE[0]}")/.."
if [[ $# -eq 0 ]]; then set -- update; fi

# flock stops two runs overlapping; timeout ends a run that hangs.
exec flock -n data/run.lock timeout 90m xvfb-run -a .venv/bin/python naukri_updater.py "$@"
