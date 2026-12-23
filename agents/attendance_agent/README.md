# Retail Chain attendance agent

Reads a ZKTeco terminal over the branch LAN and posts the punches to Odoo over HTTPS.

## Why this exists

The terminals here are the ZKTeco K40 family and IT confirmed they are **pull-only** — there is no
Cloud Server / ADMS page in their firmware to point at a URL. Every ready-made attendance connector
is built the other way round, waiting for the device to call in, so none of them can work with this
hardware.

So the branch reaches out instead of being reached. A PC inside the branch runs this script, talks
to the terminal on the local network, and posts to `hr.example.com`. That means:

- **no fixed IP per branch and no VPN** — the branch only makes outbound HTTPS
- **the terminal is never exposed to the internet** — only this script, from inside the same LAN
- **a branch losing its line loses nothing** — undelivered batches are spooled and retried

## Install on a branch PC

```powershell
copy config.example.ini config.ini
notepad config.ini                    # fill in serial, ip, comm_key, agent_key
python agent.py --dry-run             # reads the terminal, sends nothing
install_agent.cmd                     # double-click: packages, the task, and a check that it runs
```

`config.ini` holds two live secrets. It is git-ignored; on the branch PC keep it readable only by
the account that runs the task.

## How it keeps running

The scheduled task starts `launcher.py` as SYSTEM at startup, at logon, on waking from sleep and
every 15 minutes as a backstop. The launcher keeps `agent.py --loop` running; the loop reads the
terminals on the quarter hours by the wall clock. Nothing depends on the PC being on at midnight
(the old task's repeats did, and branches that switch the PC off at night went silent for days).

On its own, the agent:

* tries a terminal that does not answer four times, TCP and UDP each, 5 s, 15 s and 30 s apart
  (`connect_attempts`), the way somebody pressing «Connect» again and again does;
* looks for the terminal on the branch's network when it no longer answers at its address -- the
  host with the configured serial, never another -- at most once an hour, and remembers where it
  found it (`search_network = false` turns this off);
* ends a run stuck for 20 minutes; the launcher starts it again;
* tells the server its release, the terminal's address and anything it noticed, every run.

## Updates without a visit

Every quarter hour the agent asks the server for a newer release. The server hands out the
`agent.py` shipped in `ar_attendance/data/attendance_agent` with its signature; the agent installs
it only when the signature verifies against the public key it carries (`UPDATE_PUBLIC_KEY`), keeps
the file it replaced as `agent.py.prev`, and the launcher puts that back if the new one fails to
start three times in a row.

To release: raise `AGENT_VERSION`, then on the machine that holds the release key

```powershell
python sign_release.py C:\path\to\attendance-agent-signing.key
```

and commit both copies. CI fails while the server's copy differs from `agent.py` or its signature
does not hold. The release key never goes into the repository or onto the server.

Agents older than 2026.11.19.1 cannot update themselves: each branch PC needs this folder copied
over it once (keeping its `config.ini`) and `install_agent.cmd` run as administrator.

## Adding a branch

Add a `[device:Label]` section to `config.ini`. Nothing else — no code change, no new file. One
agent can serve several terminals; a terminal that is unreachable is logged and skipped without
holding up the others.

The **agent key** is issued per terminal and lives in `.env` on the server. Odoo prints the exact
environment variable name on the device form, in the *Collection Agent* box — read it from there
rather than deriving it, and the two can never disagree.

## The two secrets are not interchangeable

| | opens | lives in |
|---|---|---|
| `comm_key` | the **terminal** | `config.ini` here, and `.env` on the server |
| `agent_key` | **Odoo** | `config.ini` here, and `.env` on the server |

They are deliberately different. Anyone who can walk up to a terminal can read its comm key off it;
that must not also let them write into the attendance record. The endpoint rejects a comm key.

## What it will not do

- **It changes two things on the terminal, and nothing else.**
  - **Switching it on.** Every run switches the terminal on (`enable_device`). ZKTeco's own software
    locks it while reading, and a session of it that dies half way leaves it locked until someone
    presses Connect. If TCP does not answer, UDP is tried.
  - **Clearing its log.** The log is cleared at `clear_hour` once it holds `clear_threshold`
    records, and only after the server confirms, by count and hash, that it holds every one. The
    terminal is locked for those few seconds, re-read to make sure nothing new came in, and always
    switched back on.
  - Users on the terminal are never touched.
- **It reports every run.** Punches or not, the server hears how the terminal answered. A branch
  cut off for half an hour in working hours is reported to HR, and again when it is back.
- **It never guesses.** These terminals report `255` — "no direction given" — for most scans. Where
  an older record does carry a real in/out code it is passed through; the rest are sent as
  `unknown` for the pairing step to work out, rather than invented here.
- **It refuses to send if the serial disagrees.** The serial is read from the terminal on connect
  and checked against `config.ini`. Two branches with swapped configs would otherwise file each
  other's attendance, and the record rules would then show each manager the wrong staff.

## Time

The terminals run on **Cairo local time**. Odoo stores punches in **UTC**. The conversion happens
here, at the branch, where the terminal's timezone is actually known.

Egypt observes DST again as of 2023, so a fixed `+02:00` or `+03:00` would be an hour wrong for
half the year. `tzdata` is in `requirements.txt` because Windows has no system tz database behind
`zoneinfo` — without it `ZoneInfo('Africa/Cairo')` raises.

The watermark in `state/` is kept in **UTC** for the same reason: when the clocks go back, local
time repeats an hour, and a local watermark would either re-send that hour or skip it.
The repeated hour itself is resolved from the log's order (`utc_times`): once local time goes
backwards inside it, the scans that follow are the second pass, at UTC+2. A scan the order cannot
place (23:05 then 23:40 never goes backwards) is sent at UTC+3 and named in the log as a warning.

Every run sends the last hour before the watermark again, and the server counts what it already
holds as duplicates: a terminal clock that ran ahead and was set right would otherwise leave the
real scans of the next few minutes under the watermark, never sent.

## Files

```
config.ini        real settings and secrets      (git-ignored)
state/<serial>.json   last punch already accepted, in UTC   (git-ignored)
spool/*.json      batches that could not be delivered yet   (git-ignored)
logs/agent.log    every connection and every send, rotated  (git-ignored)
```

## When something looks wrong

```powershell
python agent.py --dry-run --verbose     # what would be sent, and from when
type logs\agent.log                     # every attempt, with timestamps
dir spool                               # anything here means delivery is failing
```

An empty `spool/` and a `state/` file whose timestamp keeps moving is a healthy agent.

A **BOM** is the one trap worth knowing: files written by PowerShell's `Set-Content -Encoding utf8`
and by Notepad start with an invisible byte-order mark. Pasted into a key, it makes the key
silently wrong; the agent reads its own config as `utf-8-sig` and the server strips it from `.env`
values, but if a key is rejected for no visible reason, that is the first thing to check.
