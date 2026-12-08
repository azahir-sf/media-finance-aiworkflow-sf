#!/bin/bash
# Mac scheduler for the Media Finance bots.
# Started by macOS (launchd) at fixed times. It asks GitHub to run the bot straight away
# (a manual-style start, which GitHub does not delay), instead of relying on GitHub's own timer.
# The workflow's guard step stops duplicates and wrong-day posts, so extra starts are harmless.
#
# Usage: trigger.sh budget|ipro

set -u
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
REPO="azahir-sf/media-finance-aiworkflow-sf"
LOG="$HOME/Library/Logs/media-finance-scheduler.log"
DOW=$(date -u +%u)   # 1=Mon ... 7=Sun

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') [$1] $2" >> "$LOG"; }

case "${1:-}" in
  budget)
    [[ "$DOW" == "2" || "$DOW" == "4" ]] || { log budget "Not Tue/Thu, skipping"; exit 0; }
    WF="budget-transfer.yml"
    ARGS=(-f send_to=CHANNEL -f mode=live -f quarter=Q4 -f workspace=production -f scheduler=yes)
    ;;
  budget-once)
    # Extra one-off digest on a specific date: trigger.sh budget-once YYYY-MM-DD
    [[ "$(date +%Y-%m-%d)" == "${2:-}" ]] || { log budget-once "Not ${2:-?}, skipping"; exit 0; }
    WF="budget-transfer.yml"
    ARGS=(-f send_to=CHANNEL -f mode=live -f quarter=Q4 -f workspace=production -f scheduler=yes -f any_day=yes)
    ;;
  ipro)
    [[ "$DOW" == "3" ]] || { log ipro "Not Wed, skipping"; exit 0; }
    WF="ipro-sync-reminder.yml"
    ARGS=(-f send_to=CHANNEL -f mode=live -f workspace=production -f scheduler=yes)
    ;;
  *) echo "Usage: $0 budget|ipro"; exit 1 ;;
esac

TOKEN=$(gh auth token --user azahir-sf 2>/dev/null)
[[ -n "$TOKEN" ]] || { log "$1" "ERROR: no GitHub login for azahir-sf (run: gh auth login)"; exit 1; }

# Retry a few times in case the Mac has only just woken up and the network isn't ready
for attempt in 1 2 3 4 5; do
  if out=$(GH_TOKEN="$TOKEN" gh workflow run "$WF" --repo "$REPO" "${ARGS[@]}" 2>&1); then
    log "$1" "Started $WF (attempt $attempt)"
    exit 0
  fi
  log "$1" "Attempt $attempt failed: $out"
  sleep 60
done
log "$1" "ERROR: could not start $WF after 5 attempts"
exit 1
