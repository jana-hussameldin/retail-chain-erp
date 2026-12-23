#!/usr/bin/env bash
# Backs up the production database and its filestore, proves the backup can be read, and prunes
# old nightly copies. Installed to /root/retail/bin by the deploy, run nightly by
# /etc/cron.d/retail, and called by every production deploy before it changes anything.
#
#   retail-backup.sh            nightly: /root/backups/daily/<stamp>, the newest 14 are kept
#   retail-backup.sh <label>    one-off: /root/backups/<stamp>-<label>, never pruned
#
# A BACKUP THAT WAS NEVER READ IS A HOPE
# pg_dump can exit 0 and write a file pg_restore cannot open -- a full disk mid-write does it.
# Every dump is listed back with pg_restore and every archive is tested with gzip before the run
# counts as good, and only then is last_ok stamped for the health check to watch.
#
# BOTH HALVES, OR NEITHER
# The dump holds the rows and the filestore holds the bytes behind every attachment. A restore of
# only the dump gives a database whose photos and documents all point at nothing.
#
# THE COMPETITOR PRICES TOO (review 2026-11-01, DC-1)
# retail_market has held the collected competitor prices since 2026-10-25, and past days'
# prices cannot be fetched again. The nightly dumps it beside the HR database, read back and
# checksummed the same way, so it goes off-site with the rest. A deploy's copy leaves it out: no
# deploy touches that database, and its dump would only lengthen the freeze. A server where it was
# never set up is skipped without a word.
#
# A FAILED RUN LEAVES NOTHING THAT LOOKS LIKE A BACKUP (DC-5)
# Its directory is removed on the way out, and pruning counts only directories with SHA256SUMS,
# which a run writes last. Before, a few failed nights pushed good copies out of the 14 kept, and
# refresh_staging.sh could take a truncated dump for the newest.
set -Eeuo pipefail

DB=retail_staging
MARKET_DB=retail_market
DB_CONTAINER=retail-db-1
ODOO_CONTAINER=retail-odoo-1
ROOT=/root/backups
KEEP_DAILY=14
STATE=/var/lib/retail
LOGDIR=/var/log/retail

label="${1:-}"
stamp=$(date +%Y%m%d-%H%M%S)
if [[ -z "$label" ]]; then
    dest="$ROOT/daily/$stamp"
else
    [[ "$label" =~ ^[A-Za-z0-9._-]+$ ]] || { echo "bad label: $label" >&2; exit 64; }
    dest="$ROOT/$stamp-$label"
fi

mkdir -p "$STATE" "$LOGDIR" "$dest"
chmod 700 "$ROOT"
exec >> "$LOGDIR/backup.log" 2> >(tee -a "$LOGDIR/backup.log" >&2)
log() { echo "$(date '+%F %T') [${label:-daily}] $*"; }
complete=
trap 'log "FAILED at line $LINENO"' ERR
remove_partial() {
    local status=$?
    if [[ -z "$complete" && "$dest" == "$ROOT"/?* ]]; then
        rm -rf -- "$dest"
        log "incomplete; removed $dest"
    fi
    exit "$status"
}
trap remove_partial EXIT

# THE NIGHTLY GIVES WAY TO A DEPLOY (DC-4)
# pg_dump holds a share lock on every table to its end, and a production -u needs exclusive ones:
# the two can stall or deadlock each other, and a failed deploy's restore kills the dump anyway.
# So the nightly waits for a running deploy to finish -- an hour at most, then that night is
# skipped, loudly; the health check warns once no good backup is 26 hours old. Its own lock is
# taken before the deploy lock is let go, so a deploy that starts next waits for this backup in
# its take_backup instead of upgrading under it. A labelled run is a deploy's own backup, called
# with the deploy lock already held: taking it again here would wait on itself.
if [[ -z "$label" ]]; then
    exec 9>/run/retail-deploy.lock
    flock -w 3600 9 || { log "SKIPPED: a deploy held the deploy lock for an hour; no backup tonight"; exit 1; }
fi
exec 8>/run/retail-backup.lock
flock -w 900 8 || { log "another backup held the lock for 15 minutes"; exit 1; }
if [[ -z "$label" ]]; then
    flock -u 9
    exec 9>&-
fi

log "start -> $dest"
docker exec "$DB_CONTAINER" pg_dump -U odoo -Fc -Z6 "$DB" > "$dest/$DB.dump"
docker exec "$ODOO_CONTAINER" tar -cz -C /var/lib/odoo/filestore "$DB" > "$dest/filestore.tar.gz"

tables=$(docker exec -i "$DB_CONTAINER" pg_restore -l < "$dest/$DB.dump" | grep -c "TABLE DATA" || true)
[[ "$tables" -gt 100 ]] || { log "dump lists only $tables tables"; exit 1; }
gzip -t "$dest/filestore.tar.gz"
sums=("$DB.dump" filestore.tar.gz)

# An assignment, not a test inside `if`: a psql that fails must fail the night under set -e, not
# read as "no such database" and skip the prices without a word.
market=
if [[ -z "$label" ]]; then
    market=$(docker exec "$DB_CONTAINER" psql -U odoo -d postgres -Atc \
        "select 1 from pg_database where datname = '$MARKET_DB'")
fi
if [[ "$market" == 1 ]]; then
    docker exec "$DB_CONTAINER" pg_dump -U odoo -Fc -Z6 "$MARKET_DB" > "$dest/$MARKET_DB.dump"
    market_tables=$(docker exec -i "$DB_CONTAINER" pg_restore -l < "$dest/$MARKET_DB.dump" | grep -c "TABLE DATA" || true)
    [[ "$market_tables" -gt 0 ]] || { log "$MARKET_DB dump lists no tables"; exit 1; }
    sums+=("$MARKET_DB.dump")
    log "$MARKET_DB: $market_tables tables"
fi

(cd "$dest" && sha256sum "${sums[@]}" > SHA256SUMS)
chmod 600 "$dest"/*
complete=yes

log "ok: $(du -sh "$dest" | cut -f1), $tables tables"
date +%s > "$STATE/last_backup_ok"
echo "backup: $dest ($tables tables)" >&2

if [[ -z "$label" ]]; then
    # Only this run's lock holder prunes, so a directory without SHA256SUMS is a dead run's, never
    # one still being written.
    for old in "$ROOT"/daily/*/; do
        [[ -d "$old" && ! -e "$old/SHA256SUMS" ]] || continue
        rm -rf "$old"
        log "pruned incomplete $old"
    done
    { ls -1d "$ROOT"/daily/*/ 2>/dev/null || true; } | sort | head -n -"$KEEP_DAILY" | while read -r old; do
        rm -rf "$old"
        log "pruned $old"
    done
    # The one-off copies every production deploy takes, and the code snapshots beside them, were
    # never pruned: a deploy a day, on a disk shared with other systems. Older than 30 days go,
    # but the newest 10 of each always stay, however old.
    for pattern in "$ROOT/*-pre-deploy-*" "$ROOT/deploys/*"; do
        # shellcheck disable=SC2086
        { ls -1d $pattern 2>/dev/null || true; } | sort | head -n -10 | while read -r old; do
            if [[ -n "$(find "$old" -maxdepth 0 -mtime +30)" ]]; then
                rm -rf "$old"
                log "pruned $old"
            fi
        done
    done
fi

# OFF THE SERVER (owner, 2026-09-30, security review)
# A copy that lives only on the machine it protects dies with it -- a stolen disk, a failed
# server, ransomware. The nightly copy is also encrypted (AES-256, a passphrase kept outside the
# repository, which the owner holds too) and sent to the company's Google Drive, where the last
# 30 are kept. Only nightly runs go off-site; a failure here is logged and leaves the local copy,
# already proven readable above, as good as it was.
OFFSITE_REMOTE=${OFFSITE_REMOTE:-gdrive:Retail-Backups}
PASSFILE=/root/.config/retail/backup-passphrase
KEEP_OFFSITE_DAYS=30
offsite() {
    # Chained with && on purpose: inside `offsite || ...` bash suspends set -e, so each step has
    # to stop the next one itself, or a failed upload would still be stamped as done.
    local sealed="$ROOT/offsite-$stamp.tar.gpg" status
    tar -C "$dest" -c . | gpg --batch --yes --pinentry-mode loopback --symmetric \
        --cipher-algo AES256 --passphrase-file "$PASSFILE" -o "$sealed" \
    && rclone copyto "$sealed" "$OFFSITE_REMOTE/$stamp.tar.gpg" \
    && rclone delete --min-age "${KEEP_OFFSITE_DAYS}d" "$OFFSITE_REMOTE" \
    && date +%s > "$STATE/last_offsite_ok" \
    && log "off-site ok: $OFFSITE_REMOTE/$stamp.tar.gpg"
    status=$?
    rm -f "$sealed"
    return $status
}
if [[ -z "$label" ]]; then
    # Said every night rather than skipped in silence: a server where it was never set up looked
    # exactly like one where it works. The health check warns as well.
    if ! command -v rclone > /dev/null; then
        log "off-site not configured: rclone is not installed"
    elif [[ ! -s "$PASSFILE" ]]; then
        log "off-site not configured: no passphrase in $PASSFILE"
    elif ! rclone listremotes 2>/dev/null | grep -q "^${OFFSITE_REMOTE%%:*}:"; then
        log "off-site not configured: rclone has no remote ${OFFSITE_REMOTE%%:*}"
    else
        offsite || log "off-site FAILED; the local copy in $dest is intact"
    fi
fi
