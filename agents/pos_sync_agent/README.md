# Retail Chain True5 sales agent

Mirrors the sales in a restored copy of the True5 database (SQL Server) into `retail_sales`, a
PostgreSQL database of its own, one day of one store at a time. The plan, the data dictionary and
every rule the queries follow are in [`docs/reference/27-true5-sales.md`](../docs/reference/27-true5-sales.md).

## How a run proves itself

1. **Controls on True5** (`checks.py`). Closed shifts equal True5's own `PS_TOTAL_SALES`, lines
   equal their invoice, payments equal the net, every document has a shift, store and items. One
   failure and nothing is written -- except a few invoices (up to `MAX_HELD`, 20) whose lines or
   payments do not add up to their net: those are named in the run's message (invoice number,
   month/STH_ID, store, net and what it was checked against), only their days and stores are held
   back as the mirror has them, and everything else is written. The run's checks keep each held
   invoice with its day, and Smart Sales names those branch days on its update band, so a short
   total is not read as the real one. A later backup in which True5 is corrected writes the held days. More invoices than that is True5 recording things another way,
   and stops the run as before.
2. **A digest per day and store**, read from True5 and compared with the one stored last time;
   only the days that differ are fetched again. A day no longer in True5 is deleted, but not a
   month whose tables are missing from the backup, nor more than seven day/store pairs at once
   across the chain: that run is refused until a person has looked and runs `sync --accept-removals`.
3. **Each day is replaced in one transaction**, and committed only if the digest of what is now in
   PostgreSQL equals the digest that was read, and the summaries add up to the movements.
4. **Then the stock side, the same way:** receipts, purchase returns, transfers and stock adjustments (stock-in and stock-out notes, count and value settlements) by day and store
   behind their own digest; True5's balances and prices replaced whole and committed only if the
   row count and the sum of the balances equal what was read; one line of stock history per day.

## Run it on a developer machine

```powershell
cd pos_sync_agent
pip install -r requirements.txt
copy config.example.ini config.ini     # the defaults match a machine set up with local\setup.ps1
python agent.py check                 # the controls on True5; writes nothing
python agent.py sync --dry-run        # plus the list of days that would be written
python agent.py sync                  # first run loads every day
python agent.py sync                  # second run on the same backup: 0 changed
python agent.py verify                # retail_sales on its own, against True5's shift totals
python agent.py explain               # the screens' query shapes timed, each must be under a second
```

`explain` cannot run the screens' own SQL -- Odoo builds it -- so it times a copy of each one's
shape: the summary tables, the price of the day behind the discounts and the lines drill, the
margin and department drills, what runs out and what sells together. It also fails a plan that
reads a CTE again for every row, the shape that once took a drill past the 20 s timeout. A screen
query that changes shape is changed in `_SCREEN_QUERIES` too.

A sync that finds another agent command running exits 75, so the scheduled task tries it again
instead of recording the backup as synced.

## Automatic runs on the server

`watch\watch.ps1` runs every 30 minutes from a scheduled task. When a new `true5_backup_*.bak` has
arrived in `[restore] backup_dir` and has finished copying, it restores it over `[source] database`
(`true5_snapshot`, set read-only afterwards) and runs `agent.py sync`. A run with nothing new does
nothing; a failed sync is retried on the next run without restoring again; nothing in the backup
folder is ever changed. It refuses to restore over a database called `true5`, checks the disk has
room before touching the snapshot, and warns in `logs\watch.log` when no backup has arrived for
`stale_hours`.

```powershell
# once, as administrator, on the machine that receives the backups
icacls "E:\BackupNew" /grant 'NT SERVICE\MSSQL$SQLEXPRESS:(OI)(CI)RX'   # SQL Server must read the backups
powershell -ExecutionPolicy Bypass -File watch\watch.ps1                # one run by hand, watch it work
powershell -ExecutionPolicy Bypass -File watch\install_task.ps1         # then every 30 minutes
powershell -ExecutionPolicy Bypass -File watch\test_watch.ps1           # its tests, no SQL Server needed
```

When `retail_sales` lives on the Odoo server, uncomment `[tunnel]` in `config.ini` and point
`dsn` at the tunnel's local end. `watch\tunnel.ps1` keeps the SSH tunnel open (reconnecting after
30 s, backing off to every 5 minutes so fail2ban is not provoked; `logs\tunnel.log`), and a sync is
not started while the tunnel is down -- the run is retried later. `install_task.ps1` installs both
tasks when the section is there.

## Schema changes before production

Until the agent runs in production, a change to the tables is applied by dropping `retail_sales`
and syncing again (three minutes for five months): every row comes back from True5 and is proven on
the way in, so nothing is lost. A migration path replaces this before the first production run.
The competitors' prices that [`market_agent/`](../market_agent/README.md) keeps in the same database
(`market_*`) are not in True5: dump them before dropping it.

## Tests

```
python pos_sync_agent/test_agent.py
```

True5 is replaced by rows built in the test; `retail_sales` is a real PostgreSQL database,
because the risks are in what PostgreSQL does with the rows. Set `TRUE5_TEST_DSN` if the local
socket is not where PostgreSQL is (Windows: `host=localhost user=odoo password=odoo dbname=postgres`).
Without it the database tests are skipped when no PostgreSQL answers; with it they fail instead.
CI runs them on every push (`agent` job in `.github/workflows/ci.yml`), with `TRUE5_TEST_DSN` set.
