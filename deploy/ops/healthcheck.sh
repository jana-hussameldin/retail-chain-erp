#!/usr/bin/env bash
# Every five minutes from /etc/cron.d/retail: is production answering, is last night's backup
# there, is the disk filling up.
#
# WHAT IT DOES ABOUT IT
# Only one thing is ever acted on: Odoo not answering /web/health three checks running (fifteen
# minutes) gets one container restart, and no more than one an hour. Docker's own restart policy
# covers a crashed process but not a hung one, and a hung Odoo with a live container is the case
# that otherwise waits for somebody to notice in the morning. More than one restart an hour means
# something a restart will not fix, and restarting in a loop would only hide it.
#
# Everything else is written to /var/log/retail/health.log and nothing more: there is no mail
# relay on this host. An external monitor on https://hr.example.com/web/health is what tells
# a person; see deploy/README.md.
set -uo pipefail

CONTAINER=retail-odoo-1
URL=http://127.0.0.1:8071/web/health
FAILS_BEFORE_RESTART=3
STATE=/var/lib/retail
LOG=/var/log/retail/health.log

mkdir -p "$STATE" "$(dirname "$LOG")"
log() { echo "$(date '+%F %T') $*" >> "$LOG"; }
now=$(date +%s)

# A deploy restarts the container on purpose; counting that as an outage would restart it again.
if ! flock -n /run/retail-deploy.lock true; then
    exit 0
fi

if curl -fsS -m 20 "$URL" 2>/dev/null | grep -q '"pass"'; then
    if [[ -s "$STATE/health_failures" ]]; then
        log "recovered after $(cat "$STATE/health_failures") failed check(s)"
    fi
    : > "$STATE/health_failures"
else
    fails=$(( $(cat "$STATE/health_failures" 2>/dev/null || echo 0) + 1 ))
    echo "$fails" > "$STATE/health_failures"
    log "health check failed ($fails in a row)"
    if (( fails >= FAILS_BEFORE_RESTART )); then
        last=$(cat "$STATE/last_auto_restart" 2>/dev/null || echo 0)
        if (( now - last >= 3600 )); then
            log "restarting $CONTAINER"
            docker restart "$CONTAINER" >/dev/null 2>&1 && echo "$now" > "$STATE/last_auto_restart"
            : > "$STATE/health_failures"
        else
            log "not restarting again within the hour; this needs a person"
        fi
    fi
fi

# fail2ban follows the container's log file, which a recreation moves (retail-fail2ban-log.sh).
# Silent unless the link had to change.
fail2ban_note=$(/root/retail/bin/retail-fail2ban-log.sh 2>&1)
if [[ -n "$fail2ban_note" ]]; then
    log "$fail2ban_note"
fi

# Checked once an hour rather than every five minutes, so the log says it once and not twelve times.
if (( $(date +%M) < 5 )); then
    last_backup=$(cat "$STATE/last_backup_ok" 2>/dev/null || echo 0)
    if (( now - last_backup > 26 * 3600 )); then
        log "WARNING no successful backup in the last 26 hours"
    fi
    # A missing off-site copy is as loud as a missing local one, and so is one that was never set
    # up: the marker used to be checked only once it existed, so a server where it never ran said
    # nothing at all.
    if [[ ! -e "$STATE/last_offsite_ok" ]]; then
        log "WARNING no off-site backup has ever succeeded (see backup.log)"
    else
        last_offsite=$(cat "$STATE/last_offsite_ok" 2>/dev/null || echo 0)
        if (( now - last_offsite > 26 * 3600 )); then
            log "WARNING no off-site backup in the last 26 hours"
        fi
    fi
    used=$(df --output=pcent / | tail -1 | tr -dc '0-9')
    if (( used >= 85 )); then
        log "WARNING disk ${used}% full"
    fi
fi
