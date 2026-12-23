#!/usr/bin/env python3
"""Retail Chain attendance collection agent.

Runs on a PC inside a branch. Reads the ZKTeco terminal over the local network, converts the
timestamps to UTC, and posts them to Odoo over HTTPS.

Why an agent instead of an off-the-shelf connector: the K40 family here is pull-only. There is no
Cloud Server / ADMS page in its firmware to point at a URL, which is what every ready-made module
on the market expects. So the branch reaches out instead of being reached: no fixed IP per branch,
no VPN, and the terminal is never exposed to the internet -- only this script talks to it, from
inside the same LAN.

Three properties this script is built around, in order of importance:

1. It never loses a punch. A batch that cannot be delivered is written to the spool directory and
   retried on the next run, before anything new is read.
2. It never sends the same punch twice on purpose, and it does not matter when it does by accident:
   the server treats a replay as a duplicate rather than an error, so the watermark can be
   conservative without doubling anyone's month.
3. It changes nothing on the terminal but two things, both on purpose:
   - every run starts by switching the terminal back on (enable_device). ZKTeco's own software
     locks the terminal while it reads it, and a session of it that dies half way leaves the
     terminal locked: nobody's scans reach anyone until somebody presses Connect in it.
   - the attendance log is cleared at night once it holds clear_threshold records, and only after
     the server has confirmed it holds every one of them (see clear_if_due). Left alone the log
     fills the terminal's memory, and a full terminal stops recording.
   It never touches the users on the terminal.
"""
from __future__ import annotations

import argparse
import base64
import concurrent.futures
import configparser
import contextlib
import hashlib
import ipaddress
import json
import logging
import logging.handlers
import os
import re
import shutil
import socket
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from itertools import count
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover - python < 3.9
    print("This agent needs Python 3.9 or newer (zoneinfo).", file=sys.stderr)
    raise

try:
    import requests
except ImportError:  # pragma: no cover
    print("Missing dependency: pip install -r requirements.txt", file=sys.stderr)
    raise

try:
    from zk import ZK
except ImportError:  # pragma: no cover
    print("Missing dependency: pip install -r requirements.txt", file=sys.stderr)
    raise

HERE = Path(__file__).resolve().parent
DEFAULT_CONFIG = HERE / 'config.ini'
STATE_DIR = HERE / 'state'
SPOOL_DIR = HERE / 'spool'
LOG_DIR = HERE / 'logs'
LOCK_FILE = HERE / 'agent.lock'

# The release this file is. The server offers a newer one through /update (check_update); the
# number is year.month.day.n so that comparing the parts as numbers orders them.
AGENT_VERSION = '2026.11.19.1'
# The Ed25519 key every update must be signed with (attendance_agent/sign_release.py). The private
# half never reaches the server: a server that was broken into can offer code, but not code the
# branch PCs will run.
UPDATE_PUBLIC_KEY = 'zR4PdOhGjzngnJ7bFBUouou5yW9RjSjDM6UIbRG+Lx0='
# Exit codes the launcher reads: start the agent again at once (an update was installed), or the
# watchdog ended a run that hung.
EXIT_RESTART = 3
EXIT_HUNG = 4

_log = logging.getLogger('retail.agent')
# Patched in the tests, so a terminal that never answers is retried without the real waits.
_sleep = time.sleep


# --------------------------------------------------------------------------- configuration

class Device:
    """One terminal, as described by the config file. No device detail is ever hard-coded here --
    adding a branch is a new [device:...] section and nothing else."""

    # Every option a device section may carry. A misspelling is not ignored, because the one that
    # happened -- "commenkey" for "comm_key" -- left the agent opening the terminal with key 0 and
    # the terminal answering "Unauthenticated", which reads as a wrong key rather than a typo and
    # sends you looking on the server.
    OPTIONS = frozenset({'serial', 'ip', 'port', 'comm_key', 'agent_key',
                         'timezone', 'timeout', 'force_udp', 'clear_threshold', 'clear_hour',
                         'connect_attempts', 'search_network'})

    def __init__(self, section_name: str, cfg: configparser.SectionProxy):
        self.label = section_name.split(':', 1)[1].strip() or section_name

        unknown = sorted(set(cfg) - self.OPTIONS - set(cfg.parser.defaults()))
        if unknown:
            raise ValueError(
                f"[{section_name}] has unknown setting(s): {', '.join(unknown)}. "
                f"Valid settings are: {', '.join(sorted(self.OPTIONS))}"
            )
        self.serial = cfg.get('serial', '').strip()
        self.ip = cfg.get('ip', '').strip()
        self.port = cfg.getint('port', 4370)
        self.comm_key = cfg.getint('comm_key', 0)
        self.agent_key = cfg.get('agent_key', '').strip()
        self.timezone = cfg.get('timezone', 'Africa/Cairo').strip()
        self.timeout = cfg.getint('timeout', 20)
        self.force_udp = cfg.getboolean('force_udp', False)
        # A terminal holds about 100,000 records; the largest branch adds about 60 a day. Clearing
        # at 40,000 keeps reads quick and the memory far from full, which comes to once in about
        # two years there. 0 never clears.
        self.clear_threshold = cfg.getint('clear_threshold', 40000)
        self.clear_hour = cfg.getint('clear_hour', 3)
        # Dar Es-Saada's terminal answered only after «Connect» was pressed five or six times. Each
        # attempt is TCP then UDP; the waits between them are CONNECT_WAITS.
        self.connect_attempts = max(1, cfg.getint('connect_attempts', 4))
        # Look for the terminal on the branch's network when it does not answer at `ip`: a router
        # that hands it a new address (DHCP) otherwise silences the branch until somebody visits.
        self.search_network = cfg.getboolean('search_network', True)
        # What this run found worth telling the server that is not a failure (a new address).
        self.note = None

        missing = [n for n, v in (('serial', self.serial), ('ip', self.ip),
                                  ('agent_key', self.agent_key)) if not v]
        if missing:
            raise ValueError(f"[{section_name}] is missing: {', '.join(missing)}")

    def __str__(self):
        return f"{self.label} ({self.serial} @ {self.ip}:{self.port})"


def load_config(path: Path):
    if not path.exists():
        raise SystemExit(
            f"No config at {path}.\nCopy config.example.ini to config.ini and fill it in."
        )
    parser = configparser.ConfigParser()
    # utf-8-sig, not utf-8: this file gets edited on branch PCs with Notepad, which writes a
    # byte-order mark, and configparser reports that as "File contains no section headers" --
    # an error that points at the first line and says nothing about the real cause.
    parser.read(path, encoding='utf-8-sig')

    if 'server' not in parser:
        raise SystemExit(f"{path} has no [server] section.")
    server = parser['server']
    settings = {
        'url': server.get('url', '').strip().rstrip('/'),
        'timeout': server.getint('timeout', 60),
        'verify_ssl': server.getboolean('verify_ssl', True),
        'batch_size': server.getint('batch_size', 500),
        # How often --loop reads the terminals (it runs on the quarter hours by default).
        'interval_minutes': max(1, server.getint('interval_minutes', 15)),
    }
    if not settings['url']:
        raise SystemExit(f"{path}: [server] url is required.")
    # Every request carries the terminal's agent key. Over plain http, or to a server whose
    # certificate is not checked, anybody on the branch's network path can read it and post punches
    # in that branch's name.
    if urlsplit(settings['url']).scheme.lower() != 'https':
        raise SystemExit(f"{path}: [server] url must start with https://.")
    if not settings['verify_ssl']:
        raise SystemExit(f"{path}: [server] verify_ssl = false is refused; the certificate is "
                         f"always checked.")

    devices = [Device(name, parser[name]) for name in parser.sections()
               if name.startswith('device:')]
    if not devices:
        raise SystemExit(f"{path} defines no [device:...] sections.")
    return settings, devices


# --------------------------------------------------------------------------- watermark + spool

def _state_file(serial: str) -> Path:
    return STATE_DIR / f'{serial}.json'


def read_watermark(serial: str):
    """The newest punch time already accepted by the server, as naive UTC.

    UTC and not the terminal's local clock, because Egypt observes DST again: when the clocks go
    back, local time repeats an hour, so a local watermark can move backwards and re-send an hour
    of punches -- or, with the wrong comparison, skip one. UTC is monotonic and has neither problem.

    Kept per terminal rather than globally: branches come online at different times, and one
    branch being unreachable must not hold back another.
    """
    path = _state_file(serial)
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding='utf-8')).get('last_punch_utc')
        return datetime.fromisoformat(raw) if raw else None
    except (ValueError, OSError) as exc:
        _log.warning("state file %s unreadable (%s); treating as first run", path, exc)
        return None


def write_watermark(serial: str, when: datetime):
    """Move the watermark forward. Never backwards.

    Spool files are delivered oldest first and the live read is sorted, so this should already
    hold; enforcing it means a stray out-of-order batch cannot rewind the mark and cause the next
    run to re-send weeks of punches.
    """
    current = read_watermark(serial)
    if current and when <= current:
        return
    _store_watermark(serial, when)


def _store_watermark(serial: str, when):
    """Write the watermark as given, forwards or back. Only write_watermark and
    heal_watermark call this; everything else goes through write_watermark."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    if when is None:
        _state_file(serial).unlink(missing_ok=True)
        return
    tmp = _state_file(serial).with_suffix('.tmp')
    # Written via a temporary file and replaced, so a power cut mid-write cannot leave a truncated
    # watermark behind -- which would mean either re-sending everything or, worse, skipping.
    tmp.write_text(json.dumps({
        'last_punch_utc': when.isoformat(),
        'updated_at': datetime.now(timezone.utc).isoformat(),
    }), encoding='utf-8')
    tmp.replace(_state_file(serial))


# A terminal whose clock runs ahead stamps its punches in the future. The server stores such a punch
# -- quarantined when it is more than a day ahead -- and answers with a normal verdict, so the
# watermark used to jump to that future time. Once the clock was put right, every real punch was
# older than the watermark and to_payload dropped it as already sent: the branch went silent with
# "nothing new" and an ok status. So the watermark never goes past the server's clock plus this
# margin, and one found further ahead than WATERMARK_AHEAD_LIMIT is healed by a replay.
WATERMARK_CLOCK_MARGIN = timedelta(minutes=10)
WATERMARK_AHEAD_LIMIT = timedelta(hours=1)
# A clock that ran ahead and is set right leaves the watermark up to the margin above the real scans
# that follow: they were dropped as already sent. Every run sends this last stretch again, well past
# the margin, and the server counts what it holds as duplicates.
RESEND_WINDOW = timedelta(hours=1)


def _utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def watermark_after(batch: list, verdict) -> datetime:
    """Where the watermark may move once the server has dealt with ``batch``.

    The batch's newest time, but never later than the server's own clock (the ``server_time`` of
    its verdict, the PC's clock when an older server leaves it out) plus WATERMARK_CLOCK_MARGIN.
    A future-dated punch then stays above the watermark and is offered again on each run, which
    costs one duplicate the server ignores -- and the real punches behind it still go through.
    """
    newest = max(_naive_utc(datetime.fromisoformat(row['timestamp'])) for row in batch)
    try:
        now = _naive_utc(datetime.fromisoformat((verdict or {}).get('server_time') or ''))
    except (TypeError, ValueError):
        now = _utcnow()
    return min(newest, now + WATERMARK_CLOCK_MARGIN)


def _naive_utc(when: datetime) -> datetime:
    """Batches and the server both speak naive UTC; an aware time is brought to it."""
    return when.astimezone(timezone.utc).replace(tzinfo=None) if when.tzinfo else when


def heal_watermark(device, now=None):
    """Forget a watermark that stands in the future, so the punches it hides are sent again.

    A watermark set before watermark_after existed -- or by anything else that went past the
    clock -- would otherwise filter out every real punch until the calendar caught up with it.
    Forgetting it re-sends the terminal's whole log once; the server counts what it already holds
    as duplicates, which is cheaper than guessing where the real punches stopped. The PC's clock is
    the judge here: one far enough off to matter cannot reach the server over HTTPS anyway.
    """
    watermark = read_watermark(device.serial)
    now = now or _utcnow()
    if watermark and watermark > now + WATERMARK_AHEAD_LIMIT:
        _log.error("%s: watermark %s is ahead of the clock (%s UTC), probably from a terminal "
                   "whose clock ran ahead; sending the terminal's log again", device.label,
                   watermark, now.replace(microsecond=0))
        _store_watermark(device.serial, None)
        return None
    return watermark


# Every spool file used to be named for the millisecond it was written in, and the loop that
# spools a failed run writes one file per batch as fast as the disk allows. Twenty files inside
# the same millisecond meant one file: each write silently replaced the one before it. It cost
# about 7000 punches on one branch, and nothing reported an error -- the agent had written what
# it was asked to write, and the terminal had already been read past them.
#
# The name now carries three parts, one question each:
#   the millisecond orders backlogs across runs, because flush_spool delivers oldest first
#   the sequence keeps that order inside a single run, where the millisecond repeats
#   the random tail is unique whatever the clock does, and whatever else is running
_spool_sequence = count()


def spool(serial: str, batch: list):
    SPOOL_DIR.mkdir(parents=True, exist_ok=True)
    path = SPOOL_DIR / (f'{serial}__{int(time.time() * 1000)}'
                        f'__{next(_spool_sequence):04d}__{uuid4().hex[:8]}.json')
    # 'x' and not write_text: if a name ever repeated anyway, refusing to write is right and
    # overwriting is the fault this replaced. A batch that disappears before it is sent is the
    # one failure this agent exists to prevent.
    with path.open('x', encoding='utf-8') as handle:
        json.dump({'serial': serial, 'punches': batch}, handle, ensure_ascii=False)
    _log.warning("spooled %s punches for %s -> %s", len(batch), serial, path.name)
    return path


def spooled_batches(serial: str):
    if not SPOOL_DIR.exists():
        return []
    return sorted(SPOOL_DIR.glob(f'{serial}__*.json'))


# --------------------------------------------------------------------------- the terminal

# Seconds between connection attempts: the first retry soon, then longer, the way a person
# pressing «Connect» again and again gives the terminal time between presses.
CONNECT_WAITS = (5, 15, 30)


def connect(device: Device, attempts=None):
    """An open, switched-on connection to the terminal, by TCP or UDP.

    A terminal whose TCP session ZKTeco's software left hanging often still answers on UDP, and
    one that does not answer one way is tried the other. A terminal that answers neither is tried
    again, `attempts` times in all, with CONNECT_WAITS between: Dar Es-Saada's needed «Connect»
    pressed five or six times before it answered, and one try of each kind
    left that branch silent until somebody visited. Whichever way it opens, the terminal is
    switched back on first thing: a lock left behind by the vendor software is lifted here, every
    run, without anybody remoting into the branch.
    """
    attempts = attempts or device.connect_attempts
    errors = []
    for attempt in range(attempts):
        if attempt:
            _sleep(CONNECT_WAITS[min(attempt, len(CONNECT_WAITS)) - 1])
        for udp in (device.force_udp, not device.force_udp):
            zk = ZK(device.ip, port=device.port, timeout=device.timeout,
                    password=device.comm_key, force_udp=udp, ommit_ping=True)
            try:
                _log.info("connecting to %s over %s (attempt %s of %s)", device,
                          'UDP' if udp else 'TCP', attempt + 1, attempts)
                conn = zk.connect()
            except Exception as exc:  # noqa: BLE001 -- the other transport is tried next
                errors.append(f"{'UDP' if udp else 'TCP'}: {exc}")
                continue
            try:
                conn.enable_device()
            except Exception as exc:  # noqa: BLE001 -- reading still works on most firmware
                _log.warning("%s: could not switch the terminal on: %s", device.label, exc)
            if attempt:
                _log.info("%s: answered on attempt %s", device.label, attempt + 1)
            return conn
    raise ConnectionError(f"terminal not reachable at {device.ip} after {attempts} attempt(s) ("
                          + "; ".join(errors[-2:]) + ")")


# --------------------------------------------------------------------------- finding it again

def _address_file(serial: str) -> Path:
    return STATE_DIR / f'{serial}.address.json'


def _read_address_state(serial: str) -> dict:
    try:
        state = json.loads(_address_file(serial).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def _write_address_state(serial: str, **values):
    state = dict(_read_address_state(serial), **values)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = _address_file(serial).with_suffix('.tmp')
    tmp.write_text(json.dumps(state), encoding='utf-8')
    os.replace(tmp, _address_file(serial))


# A search touches every address of the branch's network; once an hour is plenty for a terminal
# that is off, and the run in between still tries the address it knows.
SEARCH_EVERY = timedelta(hours=1)
PROBE_TIMEOUT = 0.5


def _networks(device: Device):
    """The /24 networks worth searching: the terminal's own and every private one this PC is on."""
    networks = set()
    with contextlib.suppress(ValueError):
        networks.add(ipaddress.ip_network(f'{device.ip}/24', strict=False))
    with contextlib.suppress(OSError):
        for address in socket.gethostbyname_ex(socket.gethostname())[2]:
            with contextlib.suppress(ValueError):
                ip = ipaddress.ip_address(address)
                if ip.version == 4 and ip.is_private and not ip.is_loopback:
                    networks.add(ipaddress.ip_network(f'{address}/24', strict=False))
    return sorted(networks)


def _port_open(address: str, port: int) -> bool:
    try:
        with socket.create_connection((address, port), timeout=PROBE_TIMEOUT):
            return True
    except OSError:
        return False


def find_terminal(device: Device, now=None):
    """The address where the terminal with this serial answers now, or None.

    Every host of the networks above with the ZK port open is asked its serial; only the one with
    the configured serial is taken, so another terminal or any other device on the network is
    never read in this one's name. At most once per SEARCH_EVERY.
    """
    now = now or _utcnow()
    state = _read_address_state(device.serial)
    last = state.get('searched')
    with contextlib.suppress(TypeError, ValueError):
        if last and now - datetime.fromisoformat(last) < SEARCH_EVERY:
            return None
    _write_address_state(device.serial, searched=now.isoformat())

    networks = _networks(device)
    hosts = [str(host) for network in networks for host in network.hosts()]
    _log.info("%s: looking for the terminal on %s", device.label,
              ", ".join(str(n) for n in networks) or "no network")
    with concurrent.futures.ThreadPoolExecutor(max_workers=64) as pool:
        open_hosts = [host for host, is_open in zip(
            hosts, pool.map(lambda host: _port_open(host, device.port), hosts)) if is_open]
    for host in open_hosts:
        conn = None
        try:
            conn = ZK(host, port=device.port, timeout=min(device.timeout, 10),
                      password=device.comm_key, force_udp=False, ommit_ping=True).connect()
            serial = conn.get_serialnumber()
        except Exception:  # noqa: BLE001 -- not a terminal, or not ours
            continue
        finally:
            if conn:
                with contextlib.suppress(Exception):
                    conn.disconnect()
        if serial == device.serial:
            _log.warning("%s: terminal found at %s (config says %s)", device.label, host,
                         device.ip)
            return host
    return None


# The vendor's own programs on the branch PC. after the line drops, the terminal is heard again only
# once somebody presses «Connect» in ZKTeco's software -- a program that keeps the terminal's one
# connection open would explain it, and naming it in the report says so without a visit.
VENDOR_PROGRAMS = re.compile(r'zk|att2000|biotime|timetec|ingress', re.I)


def _answers_ping(address: str) -> bool:
    import subprocess
    count = '-n' if os.name == 'nt' else '-c'
    wait = ['-w', '1000'] if os.name == 'nt' else ['-W', '1']
    try:
        return subprocess.run(['ping', count, '1', *wait, address], capture_output=True,
                              timeout=10, check=False).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _vendor_programs():
    if os.name != 'nt':
        return []
    import subprocess
    try:
        listing = subprocess.run(['tasklist', '/FO', 'CSV', '/NH'], capture_output=True,
                                 text=True, timeout=30, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    names = {line.split('","')[0].strip('"') for line in listing.splitlines() if line}
    return sorted(name for name in names if VENDOR_PROGRAMS.search(name))


def diagnose(device: Device) -> str:
    """Why the terminal did not answer, as far as this PC can tell, for the server to show."""
    vendor = _vendor_programs()
    held = f" ({', '.join(vendor)} is running on this PC)" if vendor else ""
    if _port_open(device.ip, device.port):
        return ("the terminal is on the network but did not answer the agent: another program "
                f"may be holding its connection{held}")
    if _answers_ping(device.ip):
        return (f"something answers at {device.ip} but not on port {device.port}: the address "
                f"may now belong to another device{held}")
    return (f"nothing answers at {device.ip}: the terminal is off, unplugged, or the router gave "
            f"it another address{held}")


def open_terminal(device: Device):
    """connect, at the address the terminal last answered at, else the configured one, else
    wherever it is now on the branch's network (and that address is remembered)."""
    configured = device.ip
    known = _read_address_state(device.serial).get('address')
    if known and known != configured:
        device.ip = known
        try:
            return connect(device, attempts=1)
        except ConnectionError:
            device.ip = configured
    try:
        conn = connect(device)
        if known:
            _write_address_state(device.serial, address=None)
        return conn
    except ConnectionError as failure:
        found = find_terminal(device) if device.search_network else None
        if not found:
            raise ConnectionError(f"{failure}; {diagnose(device)}") from None
        device.ip = found
        try:
            conn = connect(device, attempts=2)
        except ConnectionError:
            device.ip = configured
            raise ConnectionError(f"{failure}; {diagnose(device)}") from None
        _write_address_state(device.serial, address=found)
        device.note = f"terminal answered at {found}, not at {configured} in config.ini"
        return conn


def read_terminal(device: Device):
    """Every attendance record the terminal is holding, and how full its memory is.

    The ZK protocol has no "give me records since X", so the whole log comes back every time and
    the filtering happens here. On this hardware that is a few thousand rows and takes seconds.
    """
    conn = None
    try:
        conn = open_terminal(device)
        serial = conn.get_serialnumber()
        if serial != device.serial:
            # Refusing here rather than posting is the point: two terminals whose config was
            # swapped would file each branch's punches under the other branch, and the record
            # rules would then show each manager the wrong staff.
            raise RuntimeError(
                f"terminal at {device.ip} reports serial {serial!r}, config says "
                f"{device.serial!r} -- refusing to send"
            )
        records = conn.get_attendance() or []
        capacity = 0
        with contextlib.suppress(Exception):
            conn.read_sizes()
            capacity = int(getattr(conn, 'rec_cap', 0) or 0)
        _log.info("%s: %s records on device (capacity %s), clock reads %s",
                  device.label, len(records), capacity or '?', conn.get_time())
        return records, capacity
    finally:
        if conn:
            try:
                conn.disconnect()
            except Exception as exc:  # noqa: BLE001
                _log.warning("%s: disconnect failed: %s", device.label, exc)


def _direction(punch_code):
    """What the terminal said about direction, if it said anything.

    This terminal reports 255 -- "no direction given" -- for every recent scan, but its older
    records carry real 0/1 codes, so the log is mixed. Passing the codes through where they exist
    costs nothing and gives the pairing step something to work with; inventing a direction for the
    255s would be a guess dressed up as data.
    """
    return {0: 'in', 1: 'out'}.get(punch_code, 'unknown')


def utc_times(records, tz, undecided=None):
    """Each record's local time as naive UTC, in the order the records came.

    The terminal's clock carries no offset, and when Egypt's clocks go back an hour of local time
    happens twice. Taken alone a scan in that hour is ambiguous; in the log it is not, because the
    log is in the order the scans happened: once local time goes backwards inside the repeated
    hour, everything after it in that hour is the second pass, at the later offset (fold=1).

    Unless it never goes backwards: 23:05 then 23:40 may be one pass or both, and nothing in the
    log tells which. Such a scan stays at the first pass; ``undecided``, when given, collects the
    index of each one so the caller can say so.
    """
    times = []
    latest = None
    second_pass = False
    for record in records:
        local = record.timestamp
        first, second = local.replace(tzinfo=tz), local.replace(tzinfo=tz, fold=1)
        # A larger offset at fold=0 marks the repeated hour; the spring gap is the other way round.
        if first.utcoffset() > second.utcoffset():
            if latest is not None and latest.date() != local.date():
                latest, second_pass = None, False
            if latest is not None and local < latest:
                second_pass = True
            latest = local if latest is None else max(latest, local)
            aware = second if second_pass else first
            if not second_pass and undecided is not None:
                undecided.append(len(times))
        else:
            latest, second_pass = None, False
            aware = first
        times.append(aware.astimezone(timezone.utc).replace(tzinfo=None))
    return times


def to_payload(records, device: Device, watermark):
    """Filter to what is new, and convert the terminal's local clock to UTC.

    The terminals here run on Cairo local time. Storing that verbatim would put every punch three
    hours out in summer and two in winter, in a way no report would flag -- so the conversion
    happens at the branch, where the terminal's timezone is actually known, and Odoo only ever
    receives UTC.
    """
    fresh = []
    tz = ZoneInfo(device.timezone)
    undecided = []
    times = utc_times(records, tz, undecided)
    now = _utcnow()
    for index in undecided:
        local = records[index].timestamp
        # Only a scan whose second pass has already happened could have been it.
        if watermark and times[index] <= watermark:
            continue
        if local.replace(tzinfo=tz, fold=1).astimezone(timezone.utc).replace(tzinfo=None) <= now:
            _log.warning("%s: number %s scanned at %s local, in the hour the clocks repeat; sent "
                         "as the first pass of that hour -- check it by hand if it was the second",
                         device.label, str(records[index].user_id).strip(),
                         local.strftime('%Y-%m-%d %H:%M'))
    for record, utc in zip(records, times):
        local = record.timestamp
        # Compared in UTC: a local watermark would move backwards in the hour that repeats.
        if watermark and utc <= watermark:
            continue
        fresh.append({
            'device_user_id': str(record.user_id).strip(),
            'timestamp': utc.strftime('%Y-%m-%d %H:%M:%S'),
            'punch_type': _direction(getattr(record, 'punch', None)),
            'device_local_time': local.strftime('%Y-%m-%d %H:%M:%S'),
            'status': getattr(record, 'status', None),
            'punch': getattr(record, 'punch', None),
        })
    fresh.sort(key=lambda r: r['timestamp'])
    return fresh


# --------------------------------------------------------------------------- the server

def send(settings, device: Device, batch: list):
    """Post one batch. Returns the server's verdict, or raises so the caller can spool."""
    response = requests.post(
        f"{settings['url']}/retail/attendance/agent/v1/punches",
        data=json.dumps({'serial': device.serial, 'punches': batch}),
        headers={
            'Content-Type': 'application/json',
            'X-Retail-Agent-Key': device.agent_key,
        },
        timeout=settings['timeout'],
        verify=settings['verify_ssl'],
        # A redirect would re-send the agent key to wherever it points. The endpoint never
        # redirects, so a 3xx is an error like any other and the batch is spooled.
        allow_redirects=False,
    )
    if response.status_code != 200:
        raise RuntimeError(f"server returned {response.status_code}: {response.text[:300]}")
    return response.json()


def _post(settings, device: Device, path: str, body: dict):
    response = requests.post(
        f"{settings['url']}/retail/attendance/agent/v1/{path}",
        data=json.dumps(dict(body, serial=device.serial)),
        headers={'Content-Type': 'application/json',
                 'X-Retail-Agent-Key': device.agent_key},
        timeout=settings['timeout'], verify=settings['verify_ssl'], allow_redirects=False,
    )
    if response.status_code != 200:
        raise RuntimeError(f"server returned {response.status_code}: {response.text[:300]}")
    return response.json()


def report_status(settings, device: Device, error=None, records=None, capacity=None,
                  cleared=False):
    """Tell the server this agent ran, and how the terminal answered.

    Sent on every run, punches or not: the server's "nothing for half an hour" alert is about this
    report, so a branch with nobody scanning is not mistaken for a branch that is cut off. A report
    that cannot be delivered is only logged; the punches are what must not be lost.
    """
    body = {'ok': not error, 'error': (str(error) or type(error).__name__)[:300] if error else None,
            'records': records, 'capacity': capacity, 'cleared': cleared,
            'agent_version': AGENT_VERSION, 'terminal_ip': device.ip,
            'note': (device.note or '')[:300] or None}
    try:
        _post(settings, device, 'status', body)
    except Exception as exc:  # noqa: BLE001
        _log.warning("%s: status not delivered: %s", device.label, exc)


def log_digest(records, device: Device):
    """The terminal's log as the server stores it -- one (number, UTC second) each -- counted and
    hashed, so the server can say whether it holds exactly these and nothing is missing."""
    keys = sorted({
        f"{str(r.user_id).strip()}|{utc.strftime('%Y-%m-%d %H:%M:%S')}"
        for r, utc in zip(records, utc_times(records, ZoneInfo(device.timezone)))})
    digest = hashlib.sha256("\n".join(keys).encode('utf-8')).hexdigest()
    times = [key.split('|')[1] for key in keys]
    return {'count': len(keys), 'first': min(times) if times else None,
            'last': max(times) if times else None, 'digest': digest}


def clear_if_due(settings, device: Device, records, now=None):
    """Empty the terminal's log once it is big enough, at night, and only when safe.

    Safe means: the server has confirmed that it holds every record on the terminal, counted and
    hashed; and the log was not added to while that was being checked -- the terminal is locked
    for those seconds, re-read, and switched back on whatever happens. Anything short of that and
    nothing is cleared; the server is told why.
    """
    if not device.clear_threshold or len(records) < device.clear_threshold:
        return False
    now = now or datetime.now(ZoneInfo(device.timezone))
    if now.hour != device.clear_hour:
        return False
    summary = log_digest(records, device)
    verdict = _post(settings, device, 'verify', summary)
    if not verdict.get('match'):
        raise RuntimeError(f"log not cleared: the server holds {verdict.get('server_count')} of "
                           f"these {summary['count']} records")
    conn = connect(device)
    try:
        conn.disable_device()
        again = conn.get_attendance() or []
        if log_digest(again, device) != summary:
            raise RuntimeError("log not cleared: the terminal recorded new scans meanwhile")
        conn.clear_attendance()
        _log.info("%s: %s records confirmed by the server and cleared from the terminal",
                  device.label, summary['count'])
        return True
    finally:
        with contextlib.suppress(Exception):
            conn.enable_device()
        with contextlib.suppress(Exception):
            conn.disconnect()


def flush_spool(settings, device: Device):
    """Deliver anything left over from a previous run, oldest first.

    Done before reading the terminal, so a backlog drains in order and a long outage does not end
    with the newest punches arriving before the oldest.
    """
    delivered = 0
    for path in spooled_batches(device.serial):
        try:
            batch = json.loads(path.read_text(encoding='utf-8')).get('punches', [])
        except (ValueError, OSError) as exc:
            _log.error("spool file %s unreadable (%s); leaving it in place", path.name, exc)
            continue
        try:
            verdict = send(settings, device, batch)
        except Exception as exc:  # noqa: BLE001
            _log.warning("%s: spool %s still undeliverable: %s", device.label, path.name, exc)
            return delivered, False
        _log.info("%s: spool %s delivered (%s accepted, %s duplicate, %s quarantined)",
                  device.label, path.name, verdict['accepted'], verdict['duplicates'],
                  verdict['quarantined'])
        # Advance over what was just delivered. Without this the read that follows re-sends the
        # whole backlog for the server to reject as duplicates -- harmless, but it turns every
        # recovery into a full re-upload.
        if batch:
            write_watermark(device.serial, watermark_after(batch, verdict))
        path.unlink(missing_ok=True)
        delivered += len(batch)
    return delivered, True


# --------------------------------------------------------------------------- per device

def collect(settings, device: Device, dry_run=False):
    """One run for one terminal: deliver, report how it went, and clear the log when it is due."""
    try:
        records, capacity = read_terminal(device)
    except Exception as exc:
        if not dry_run:
            report_status(settings, device, error=exc)
        raise
    delivered = deliver(settings, device, records, dry_run=dry_run)
    if dry_run:
        return delivered
    cleared = False
    if delivered:
        try:
            cleared = clear_if_due(settings, device, records)
        except Exception as exc:  # noqa: BLE001 -- the punches are delivered; report and go on
            _log.error("%s: %s", device.label, exc)
            report_status(settings, device, error=exc, records=len(records), capacity=capacity)
            return delivered
    report_status(settings, device,
                  error=None if delivered else "punches could not be delivered; kept to retry",
                  records=0 if cleared else len(records), capacity=capacity, cleared=cleared)
    return delivered


def deliver(settings, device: Device, records, dry_run=False):
    _, spool_clear = flush_spool(settings, device)
    if not spool_clear:
        _log.warning("%s: backlog not delivered, not sending new punches this run", device.label)
        return False

    watermark = heal_watermark(device)
    batch_all = to_payload(records, device, watermark and watermark - RESEND_WINDOW)

    if not batch_all:
        _log.info("%s: nothing new since %s", device.label, watermark or 'the beginning')
        return True

    _log.info("%s: %s punches to send, the last hour's again among them (from %s to %s local)",
              device.label, len(batch_all),
              batch_all[0]['device_local_time'], batch_all[-1]['device_local_time'])

    if dry_run:
        _log.info("%s: dry run, sending nothing", device.label)
        for row in batch_all[:5]:
            _log.info("    would send %s", row)
        return True

    size = settings['batch_size']
    for start in range(0, len(batch_all), size):
        chunk = batch_all[start:start + size]
        try:
            verdict = send(settings, device, chunk)
        except Exception as exc:  # noqa: BLE001
            _log.error("%s: send failed (%s); spooling the rest", device.label, exc)
            for remainder in range(start, len(batch_all), size):
                spool(device.serial, batch_all[remainder:remainder + size])
            return False

        _log.info("%s: batch %s-%s -> %s accepted, %s duplicate, %s quarantined, %s rejected",
                  device.label, start + 1, start + len(chunk), verdict['accepted'],
                  verdict['duplicates'], verdict['quarantined'], len(verdict['rejected']))
        for bad in verdict['rejected']:
            _log.error("%s: record %s rejected: %s", device.label, bad['index'], bad['reason'])

        # The watermark moves over everything the server has dealt with, including the records it
        # quarantined or rejected. Holding it back for a punch the server will never accept would
        # jam this branch on the same bad record for ever. It stops at the server's clock, though:
        # a punch stamped in the future must not carry it past real punches still to come.
        write_watermark(device.serial, watermark_after(chunk, verdict))
    return True


# --------------------------------------------------------------------------- entry point

@contextlib.contextmanager
def single_instance():
    """Refuse to run while another copy is running.

    Two triggers feed this script -- one when the machine is opened, one every fifteen minutes --
    and they can fire within a second of each other after a restart. Two copies reading the same
    terminal at once is not merely wasteful: they would both read the same punches, both advance
    the same watermark file, and the loser of that race could move the watermark backwards over
    punches the winner had not delivered yet.

    An OS-level lock on an open handle rather than a "is this file present" check, because the
    lock is released by the operating system when the process ends -- including when it is killed
    or the machine loses power. A plain marker file left behind by a crash would block every run
    afterwards until somebody noticed and deleted it.

    On Windows the lock is one byte at a fixed offset, far past what the file holds. It was the byte at the end of the file,
    and the end moves with what the file says: a second copy locked a different byte, "won", and
    crashed writing over the first copy's -- every quarter of an hour, for as long as a copy that
    hung was alive. Past the text, the holder's pid and start time can be read by the others.

    A holder older than STALE_LOCK_MINUTES has hung -- a run takes seconds -- and is ended, so one
    stuck process cannot silence the branch until somebody remotes in.
    """
    handle = open(LOCK_FILE, 'a+b')
    try:
        if not _try_lock(handle):
            holder = _lock_holder()
            if not (holder and _end_stale_holder(*holder)) or not _try_lock(handle, wait=10):
                _log.info("another run is already in progress; leaving it to finish")
                yield False
                return

        held = _Held(handle)
        held.beat()
        try:
            yield held
        finally:
            if os.name == 'nt':
                import msvcrt
                handle.seek(LOCK_OFFSET)
                with contextlib.suppress(OSError):
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    finally:
        handle.close()


class _Held:
    """The run lock, held. beat writes "pid now" over the file's text, so a --loop that holds it
    for days is judged stale by its last beat and not by when it started: a loop that stopped
    beating has hung, and the next start ends it."""

    def __init__(self, handle):
        self.handle = handle

    def __bool__(self):
        return True

    def beat(self):
        self.handle.seek(0)
        self.handle.truncate()
        self.handle.write((str(os.getpid()) + ' ' + datetime.now(timezone.utc).isoformat()).encode())
        self.handle.flush()


# Where the Windows lock sits: a fixed byte, far past the "pid time" the file holds.
LOCK_OFFSET = 1 << 20
# A run takes seconds, or a few minutes after a long outage; a holder older than this has hung.
STALE_LOCK_MINUTES = 60


def _try_lock(handle, wait=0):
    """Take the run lock on `handle`; True when taken. Retries for up to `wait` seconds."""
    deadline = time.monotonic() + wait
    while True:
        try:
            if os.name == 'nt':
                import msvcrt
                handle.seek(LOCK_OFFSET)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(1)


def _lock_holder():
    """(pid, started) of the run holding the lock, as it wrote them, or None."""
    try:
        pid, started = LOCK_FILE.read_text(encoding='ascii').split()[:2]
        return int(pid), datetime.fromisoformat(started)
    except (OSError, ValueError):
        return None


def _end_stale_holder(pid, started):
    """End the run holding the lock when it has held it past STALE_LOCK_MINUTES. True if ended."""
    age = datetime.now(timezone.utc) - started
    if pid == os.getpid() or age.total_seconds() < STALE_LOCK_MINUTES * 60:
        return False
    if not _is_python(pid):
        return False
    _log.warning("run %s has held the lock since %s (%s minutes): it has hung; ending it",
                 pid, started.isoformat(), int(age.total_seconds() // 60))
    try:
        if os.name == 'nt':
            import subprocess
            subprocess.run(['taskkill', '/PID', str(pid), '/F'], capture_output=True, timeout=30,
                           check=False)
        else:
            import signal
            os.kill(pid, signal.SIGKILL)
    except Exception as exc:  # noqa: BLE001 -- a lock still held is reported as busy
        _log.error("could not end run %s: %s", pid, exc)
        return False
    return True


def _is_python(pid):
    """Whether `pid` is a Python process: never end anything else that happens to reuse it."""
    try:
        if os.name == 'nt':
            import subprocess
            listing = subprocess.run(['tasklist', '/FI', f'PID eq {pid}', '/FO', 'CSV', '/NH'],
                                     capture_output=True, text=True, timeout=30, check=False)
            return 'python' in listing.stdout.lower()
        return 'python' in Path(f'/proc/{pid}/cmdline').read_bytes().decode(errors='ignore').lower()
    except Exception:  # noqa: BLE001
        return False


def setup_logging(verbose=False):
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    _log.setLevel(logging.DEBUG if verbose else logging.INFO)
    fmt = logging.Formatter('%(asctime)s  %(levelname)-7s  %(message)s', '%Y-%m-%d %H:%M:%S')

    rotating = logging.handlers.RotatingFileHandler(
        LOG_DIR / 'agent.log', maxBytes=2_000_000, backupCount=10, encoding='utf-8')
    rotating.setFormatter(fmt)
    _log.addHandler(rotating)

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    _log.addHandler(console)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Collect punches from ZKTeco terminals.")
    parser.add_argument('--config', type=Path, default=DEFAULT_CONFIG)
    parser.add_argument('--device', help="Only this [device:LABEL], for testing one branch.")
    parser.add_argument('--dry-run', action='store_true',
                        help="Read the terminal and report, but send nothing.")
    parser.add_argument('--verbose', action='store_true')
    parser.add_argument('--loop', action='store_true',
                        help="Keep running: read the terminals every [server] interval_minutes.")
    args = parser.parse_args(argv)
    if args.loop and args.dry_run:
        parser.error("--loop and --dry-run do not go together")

    setup_logging(args.verbose)
    settings, devices = load_config(args.config)

    if args.device:
        devices = [d for d in devices if d.label == args.device]
        if not devices:
            _log.error("no [device:%s] in %s", args.device, args.config)
            return 2

    with single_instance() as acquired:
        if not acquired:
            # Not a failure. The other copy is doing the work, and exiting 0 keeps Task Scheduler's
            # history readable instead of filling it with errors every time the two triggers meet.
            return 0
        if args.loop:
            return run_forever(settings, devices, acquired)
        failures = run_once(settings, devices, dry_run=args.dry_run)
        return 1 if failures else 0


def run_once(settings, devices, dry_run=False):
    """One read of every terminal; the number that failed."""
    _log.info("=== run start: agent %s, %s device(s), server %s ===", AGENT_VERSION,
              len(devices), settings['url'])
    failures = 0
    for device in devices:
        device.note = None
        try:
            if not collect(settings, device, dry_run=dry_run):
                failures += 1
        except Exception as exc:  # noqa: BLE001 -- one branch must not stop the others
            _log.error("%s: %s: %s", device.label, type(exc).__name__, exc)
            failures += 1
    _log.info("=== run end: %s of %s device(s) failed ===", failures, len(devices))
    return failures


# A run takes seconds, a few minutes after a long outage or a network search; one past this has
# hung (a socket that never times out), and the process ends so the launcher starts it afresh.
WATCHDOG_MINUTES = 20


class Watchdog:
    """Ends the process when a run is still going WATCHDOG_MINUTES after it started."""

    def __init__(self, minutes=WATCHDOG_MINUTES, on_hang=None):
        self.seconds = minutes * 60
        self.on_hang = on_hang or self._end
        self._timer = None

    @staticmethod
    def _end():
        _log.error("a run has hung for %s minutes; ending the agent so it starts afresh",
                   WATCHDOG_MINUTES)
        logging.shutdown()
        os._exit(EXIT_HUNG)

    def __enter__(self):
        self._timer = threading.Timer(self.seconds, self.on_hang)
        self._timer.daemon = True
        self._timer.start()
        return self

    def __exit__(self, *exc):
        self._timer.cancel()
        return False


def next_run(now, interval_minutes):
    """The next whole interval on the wall clock (the quarter hours for 15)."""
    step = interval_minutes * 60
    seconds = now.hour * 3600 + now.minute * 60 + now.second
    wait = step - seconds % step
    return now.replace(microsecond=0) + timedelta(seconds=wait)


def run_forever(settings, devices, held, cycles=None, clock=None):
    """--loop: read every terminal on each interval, for as long as the machine is on.

    The scheduled task now only has to start this once (at boot, at logon, on waking) and the
    launcher restarts it if it ever ends. The task used to start one run every fifteen minutes
    from a daily trigger at midnight, and Windows starts none of those repeats on a day whose
    midnight the PC spent switched off or asleep -- so a branch that closes its PC at night
    delivered once at logon, or not at all, for days. Waiting by the wall clock, in short steps, also means a
    PC that slept through a run catches up the moment it wakes.
    """
    clock = clock or (lambda: datetime.now())
    done = 0
    while cycles is None or done < cycles:
        held.beat()
        with Watchdog():
            run_once(settings, devices)
        done += 1
        if check_update(settings, devices[0]):
            return EXIT_RESTART
        due = next_run(clock(), settings['interval_minutes'])
        while (cycles is None or done < cycles) and clock() < due:
            held.beat()
            _sleep(min(30, max(1, (due - clock()).total_seconds())))
    return 0


# --------------------------------------------------------------------------- updating itself

def _version_key(version):
    try:
        return tuple(int(part) for part in str(version).split('.'))
    except ValueError:
        return ()


def verify_signature(data: bytes, signature: bytes) -> bool:
    """Whether `data` was signed with the release key whose public half is UPDATE_PUBLIC_KEY."""
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:
        _log.warning("update refused: the cryptography package is not installed "
                     "(pip install -r requirements.txt)")
        return False
    try:
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(UPDATE_PUBLIC_KEY))
        key.verify(signature, data)
        return True
    except (InvalidSignature, ValueError):
        return False


def check_update(settings, device, target=None):
    """Install the release the server offers when it is newer and signed; True when installed.

    The server sends the whole agent.py and its signature. It is taken only if the signature is
    the release key's, it says it is the version offered, that version is newer than this one,
    and it compiles. The file it replaces is kept as agent.py.prev, which the launcher puts back
    if the new one will not start.
    """
    target = Path(target or __file__)
    try:
        offer = _post(settings, device, 'update', {'version': AGENT_VERSION})
    except Exception as exc:  # noqa: BLE001 -- no update this time; the punches matter more
        _log.info("no update check: %s", exc)
        return False
    if not offer.get('update'):
        return False
    version, source = offer.get('version'), offer.get('source')
    if not (isinstance(source, str) and _version_key(version) > _version_key(AGENT_VERSION)):
        return False
    try:
        signature = base64.b64decode(offer.get('signature') or '')
    except ValueError:
        signature = b''
    data = source.encode('utf-8')
    if not verify_signature(data, signature):
        _log.error("update %s refused: its signature is not the release key's", version)
        return False
    if f"AGENT_VERSION = '{version}'" not in source:
        _log.error("update %s refused: the file says it is another version", version)
        return False
    try:
        compile(source, str(target), 'exec')
    except SyntaxError as exc:
        _log.error("update %s refused: it does not compile (%s)", version, exc)
        return False
    fresh = target.with_name(target.name + '.new')
    fresh.write_bytes(data)
    shutil.copy2(target, target.with_name(target.name + '.prev'))
    os.replace(fresh, target)
    _log.warning("agent updated from %s to %s; starting again", AGENT_VERSION, version)
    return True


if __name__ == '__main__':
    sys.exit(main())
