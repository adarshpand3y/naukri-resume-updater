#!/usr/bin/env bash
# Runs the updater on a virtual display. Used by cron and by hand:
#   bash deploy/run.sh                 same as: update
#   bash deploy/run.sh update --now
#   bash deploy/run.sh check
set -euo pipefail
umask 077
cd "$(dirname "${BASH_SOURCE[0]}")/.."
mkdir -p data
if [[ $# -eq 0 ]]; then set -- update; fi

# timeout ends a run that hangs. From a terminal it needs --foreground: otherwise it moves
# the run into the background, where Linux pauses programs that use the terminal.
TIMEOUT=(timeout 90m)
if [[ -t 0 ]]; then TIMEOUT=(timeout --foreground 90m); fi

# flock stops two runs overlapping.
status=0
flock -n -E 75 data/run.lock "${TIMEOUT[@]}" xvfb-run -a .venv/bin/python naukri_updater.py "$@" || status=$?
case $status in
  75) echo "Another run is still in progress, so this one was skipped." >&2 ;;
  124) echo "The run took longer than 90 minutes and was stopped." >&2 ;;
esac
exit "$status"
