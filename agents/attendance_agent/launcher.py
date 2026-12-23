"""Keeps the attendance agent running on the branch PC, and undoes an update that will not start.

The scheduled task starts this file (install_scheduled_task.ps1); this file starts
`agent.py --loop` and starts it again whenever it ends:

* at once when the agent installed an update (exit code EXIT_RESTART);
* after a short wait for anything else -- the watchdog ending a run that hung, a crash, a PC that
  lost its network -- so no branch waits for somebody to visit;
* and when the agent has failed to stay up three times in a row within a couple of minutes each and
  an earlier version is kept beside it (agent.py.prev, left by the update), that version is put
  back: a bad release costs a branch a few minutes, not a visit.

This file is never replaced by an update, so whatever an update does, something on the PC can
still start the agent and take the update back.
"""
from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
AGENT = HERE / 'agent.py'
PREVIOUS = HERE / 'agent.py.prev'
LOG = HERE / 'logs' / 'launcher.log'
LOCK = HERE / 'launcher.lock'

EXIT_RESTART = 3          # agent.EXIT_RESTART: an update was installed
QUICK_SECONDS = 120       # an agent that ends sooner than this did not really start
ROLL_BACK_AFTER = 3       # quick failures in a row before the previous version is put back
LOCK_OFFSET = 1 << 20


def log(message):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        if LOG.exists() and LOG.stat().st_size > 2_000_000:
            os.replace(LOG, LOG.with_suffix('.log.1'))
        with open(LOG, 'a', encoding='utf-8') as out:
            out.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {message}\n")


@contextlib.contextmanager
def only_one():
    """True for the first launcher on the PC, False for any other: the task starts this at boot,
    at logon, on waking and every quarter hour, and only one may supervise the agent."""
    handle = open(LOCK, 'a+b')
    try:
        try:
            if os.name == 'nt':
                import msvcrt
                handle.seek(LOCK_OFFSET)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True
    finally:
        handle.close()


def supervise(start=None, wait=time.sleep, clock=time.monotonic, rounds=None):
    """Start the agent again and again; put the previous version back after repeated quick
    failures. `start` returns the agent's exit code (patched in the tests)."""
    start = start or (lambda: subprocess.call([sys.executable, str(AGENT), '--loop'], cwd=HERE))
    quick = 0
    done = 0
    while rounds is None or done < rounds:
        done += 1
        began = clock()
        code = start()
        lasted = clock() - began
        if code == EXIT_RESTART:
            log("the agent installed an update; starting the new version")
            quick = 0
            continue
        # Exit 0 is the agent finding another copy already reading the terminals: not a failure,
        # and never a reason to take an update back.
        quick = quick + 1 if code != 0 and lasted < QUICK_SECONDS else 0
        log(f"the agent ended with code {code} after {int(lasted)}s")
        if quick >= ROLL_BACK_AFTER and PREVIOUS.exists():
            os.replace(PREVIOUS, AGENT)
            log("the agent failed to start three times in a row: the previous version is back")
            quick = 0
        wait(min(300, 30 * max(1, quick)))
    return quick


def main():
    with only_one() as first:
        if not first:
            return 0
        log("launcher started")
        supervise()
    return 0


if __name__ == '__main__':
    sys.exit(main())
