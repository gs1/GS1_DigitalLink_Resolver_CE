#!/usr/bin/env bash
# The containers' output kept no longer than LOG_MAX_DAYS days (Documentation/adr/0043-access-logs.md §2.6, residual
# (3) of finding F-025). Docker's json-file driver bounds each container's output by size only (LOG_MAX_SIZE ×
# LOG_MAX_FILES): a quiet installation could keep lines for months, among them nginx's error lines, which name the
# client, and the full access log's while it was on. Once a day this script looks at each of the installation's
# containers: a file of its output whose first line is older than LOG_MAX_DAYS days is removed (an older, rotated file)
# or emptied (the file Docker is writing), so no line outlives the limit by more than a day; lines younger than the
# limit in such a file go with it. LOG_MAX_DAYS (.env, else the environment; 14 by default, as the backups; 0 turns it
# off) is a whole number of days.
#
# Run it from the repository:  sudo scripts/resolver-log-trim.sh
# Scheduled daily by scripts/resolver-log-trim.cron (the installer installs it). Prints one line per file it changes.
set -euo pipefail

RESOLVER_DIR="${RESOLVER_DIR:-$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)}"
DOCKER="${DOCKER:-docker}"
cd "$RESOLVER_DIR"

# setting <name>: the last value of .env, else of the environment, else nothing
setting() {
  local value
  value=$(sed -n "s/^$1=['\"]\{0,1\}\([^'\"]*\)['\"]\{0,1\}$/\1/p" .env 2>/dev/null | tail -1 || true)
  printf '%s' "${value:-${!1:-}}"
}

days=$(setting LOG_MAX_DAYS | tr -d ' ')
days=${days:-14}
if ! [[ $days =~ ^[0-9]{1,4}$ ]]; then
  echo "$(date -Is) LOG_MAX_DAYS: '$days' is not a number of days; 14 used"
  days=14
fi
days=$((10#$days))
if (( days == 0 )); then
  exit 0                                                  # off: the output is bounded by size only
fi
limit=$(( $(date +%s) - days * 86400 ))

# first_time <file>: the time of its first line, in seconds since the epoch (json-file writes "time":"<RFC 3339>"),
# else nothing (an empty file, or one that is not Docker's)
first_time() {
  local stamp
  stamp=$(head -c 65536 "$1" 2>/dev/null | head -n 1 | sed -n 's/.*"time" *: *"\([0-9TZ:.+-]*\)".*/\1/p')
  [[ -n $stamp ]] && date -d "$stamp" +%s 2>/dev/null || true
}

failed=0
while read -r id; do
  [[ -n $id ]] || continue
  read -r name path < <("$DOCKER" inspect --format '{{.Name}} {{.LogPath}}' "$id" 2>/dev/null || true)
  name=${name#/}
  if [[ -z ${path:-} || ! -e $path ]]; then
    continue                                              # another logging driver, or nothing written yet
  fi
  for file in "$path".*; do                               # the rotated files: name.log.1, .2 … (oldest last)
    [[ -f $file && $file =~ \.log\.[0-9]+$ ]] || continue
    first=$(first_time "$file")
    if [[ -n $first ]] && (( first < limit )); then
      if rm -f -- "$file"; then echo "$(date -Is) $name: $(basename "$file") removed (lines older than $days days)"
      else echo "$(date -Is) $name: ERROR $(basename "$file") could not be removed"; failed=1; fi
    fi
  done
  first=$(first_time "$path")
  if [[ -n $first ]] && (( first < limit )); then
    if truncate -s 0 -- "$path"; then echo "$(date -Is) $name: current output emptied (lines older than $days days)"
    else echo "$(date -Is) $name: ERROR the current output could not be emptied"; failed=1; fi
  fi
done < <("$DOCKER" compose ps -a -q 2>/dev/null || true)
exit "$failed"
