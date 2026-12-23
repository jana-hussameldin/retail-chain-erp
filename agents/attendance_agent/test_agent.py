#!/usr/bin/env python3
"""Tests for the parts of the agent that lose punches when they are wrong.

    python attendance_agent/test_agent.py

Not an Odoo test: this script runs on a branch PC with nothing but its own requirements, so it
uses unittest and touches no database.
"""
import configparser
import itertools
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent  # noqa: E402


class SpoolNaming(unittest.TestCase):
    """A spool file is a batch that has not been sent yet, so one overwriting another is a
    silent data loss: the agent reports success, the terminal has been read past those punches,
    and the watermark moves on. It happened on one branch and cost about 7000 punches.

    The clock is frozen in these tests rather than merely being fast, because the fault was never
    about speed -- it was that a millisecond is not a unique name. Freezing it reproduces the
    worst case exactly and does not depend on how quick the machine running the test is.
    """

    BATCHES = 25

    def setUp(self):
        self._real_time = agent.time.time
        self._real_dir = agent.SPOOL_DIR
        self._tmp = tempfile.TemporaryDirectory()
        agent.SPOOL_DIR = Path(self._tmp.name)
        agent.time.time = lambda: 1757000000.123

    def tearDown(self):
        agent.time.time = self._real_time
        agent.SPOOL_DIR = self._real_dir
        self._tmp.cleanup()

    def _spool_many(self, serial='SN-TEST-1'):
        """Exactly what collect does when a send fails: one file per batch, in a tight loop."""
        return [agent.spool(serial, [{'timestamp': f'2026-09-09T0{i % 10}:00:00+00:00',
                                      'device_user_id': str(i)}])
                for i in range(self.BATCHES)]

    def test_every_batch_becomes_its_own_file(self):
        self._spool_many()

        files = list(Path(agent.SPOOL_DIR).glob('*.json'))

        self.assertEqual(len(files), self.BATCHES,
                         "spool files overwrote each other: batches written "
                         f"{self.BATCHES}, files on disk {len(files)}")

    def test_the_name_keeps_the_clock_and_adds_a_random_tail(self):
        """The millisecond stays -- it is what orders the backlog -- and the uniqueness is a
        uuid4 tail beside it, not instead of it. Asserted on the shape because a future edit
        that drops either half brings the fault back without failing anything else here."""
        path = agent.spool('SN-TEST-1', [{'timestamp': '2026-09-09T06:00:00+00:00'}])

        serial, milliseconds, sequence, tail = path.stem.split('__')
        self.assertEqual(serial, 'SN-TEST-1')
        self.assertEqual(milliseconds, '1757000000123', "the frozen clock is no longer in the name")
        self.assertEqual(len(sequence), 4)
        self.assertEqual(len(tail), 8, "the random tail is not uuid4().hex[:8]")
        self.assertEqual(len(set(tail) - set('0123456789abcdef')), 0, "the tail is not hex")

    def test_no_punch_is_lost(self):
        """The count is the symptom; this is the damage. Every punch handed to spool has to be
        readable back off the disk."""
        self._spool_many()

        recovered = []
        for path in agent.spooled_batches('SN-TEST-1'):
            recovered += json.loads(path.read_text(encoding='utf-8'))['punches']

        self.assertEqual(len(recovered), self.BATCHES)
        self.assertEqual(len({row['device_user_id'] for row in recovered}), self.BATCHES,
                         "some batches were replaced by others before they could be sent")

    def test_the_backlog_is_still_delivered_in_the_order_it_was_written(self):
        """flush_spool walks sorted(spooled_batches) and relies on that order, so a name that is
        unique but unordered would trade one fault for another: a long outage ending with the
        newest punches arriving before the oldest."""
        written = self._spool_many()

        self.assertEqual(agent.spooled_batches('SN-TEST-1'), written)

    def test_a_second_agent_in_the_same_millisecond_collides_with_nothing(self):
        """The sequence number restarts with the process. Two agents started together -- a
        scheduled run and somebody running it by hand -- would share it, so uniqueness cannot
        rest on it alone."""
        first = self._spool_many()
        agent._spool_sequence = itertools.count()   # a second process, same clock
        second = self._spool_many()

        self.assertEqual(len({p.name for p in first + second}), 2 * self.BATCHES)

    def test_files_from_the_old_naming_are_still_picked_up(self):
        """Branch PCs may hold undelivered spool files written by the previous version. They are
        named <serial>__<ms>.json and must not become invisible to the agent that replaces it."""
        old = Path(agent.SPOOL_DIR) / 'SN-TEST-1__1757000000000.json'
        old.write_text(json.dumps({'serial': 'SN-TEST-1', 'punches': [{'timestamp': 'x'}]}),
                       encoding='utf-8')

        self.assertIn(old, agent.spooled_batches('SN-TEST-1'))

    def test_one_serial_never_collects_another_serial_s_files(self):
        self._spool_many('SN-TEST-1')
        self._spool_many('SN-TEST-2')

        self.assertEqual(len(agent.spooled_batches('SN-TEST-1')), self.BATCHES)
        self.assertEqual(len(agent.spooled_batches('SN-TEST-2')), self.BATCHES)


class DeviceConfig(unittest.TestCase):
    """A device section that is wrong must say so here, not at the terminal.

    Korba's config was written with "commenkey" for "comm_key". configparser
    ignored the line, the agent opened the terminal with key 0, and the terminal answered
    "Unauthenticated" -- which reads as a rejected key and sent the search to the server's .env,
    where nothing was wrong.
    """

    SECTION = """
[device:Test Branch]
serial    = SN-TEST-1
ip        = 192.168.6.201
comm_key  = 123456
agent_key = test-agent-key
"""

    def _device(self, text):
        parser = configparser.ConfigParser()
        parser.read_string(text)
        name = parser.sections()[0]
        return agent.Device(name, parser[name])

    def test_a_correct_section_is_accepted(self):
        self.assertEqual(self._device(self.SECTION).comm_key, 123456)

    def test_a_misspelled_setting_is_refused_by_name(self):
        text = self.SECTION.replace('comm_key  =', 'commenkey =')

        with self.assertRaises(ValueError) as caught:
            self._device(text)
        self.assertIn('commenkey', str(caught.exception))

    def test_the_settings_that_were_always_required_still_are(self):
        text = self.SECTION.replace('agent_key = test-agent-key', '')

        with self.assertRaises(ValueError) as caught:
            self._device(text)
        self.assertIn('agent_key', str(caught.exception))


class ServerConfig(unittest.TestCase):
    """Every request carries a terminal's agent key, so it may only travel to the real server over
    a checked https connection."""

    def _load(self, server):
        text = f"[server]\n{server}\n" + DeviceConfig.SECTION
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'config.ini'
            path.write_text(text, encoding='utf-8')
            return agent.load_config(path)

    def test_https_with_a_checked_certificate_is_accepted(self):
        settings, _devices = self._load('url = https://hr.example\nverify_ssl = true')
        self.assertEqual(settings['url'], 'https://hr.example')

    def test_plain_http_is_refused(self):
        with self.assertRaises(SystemExit) as caught:
            self._load('url = http://hr.example')
        self.assertIn('https://', str(caught.exception))

    def test_an_unchecked_certificate_is_refused(self):
        with self.assertRaises(SystemExit) as caught:
            self._load('url = https://hr.example\nverify_ssl = false')
        self.assertIn('verify_ssl', str(caught.exception))

    def test_a_redirect_is_never_followed(self):
        sent = {}

        def post(url, **kwargs):
            sent.update(kwargs)
            raise ConnectionError('not sent')

        real_post, agent.requests.post = agent.requests.post, post
        try:
            settings, devices = self._load('url = https://hr.example')
            with self.assertRaises(ConnectionError):
                agent.send(settings, devices[0], [])
        finally:
            agent.requests.post = real_post
        self.assertIs(sent['allow_redirects'], False)
        self.assertIs(sent['verify'], True)



class _Record:
    def __init__(self, user_id, timestamp):
        self.user_id, self.timestamp = user_id, timestamp


class _Terminal:
    """A terminal that answers the way the K40 does, and remembers what it was asked to do."""

    def __init__(self, records=(), fail_tcp=False, fail_udp=False):
        self.records = list(records)
        self.fail = {False: fail_tcp, True: fail_udp}
        self.calls = []

    def factory(self, ip, port, timeout, password, force_udp, ommit_ping):
        terminal = self

        class Conn:
            def enable_device(self):
                terminal.calls.append('enable')

            def disable_device(self):
                terminal.calls.append('disable')

            def get_serialnumber(self):
                return 'SN-TEST-1'

            def get_attendance(self):
                return list(terminal.records)

            def read_sizes(self):
                self.rec_cap = 100000

            def get_time(self):
                return None

            def clear_attendance(self):
                terminal.calls.append('clear')
                terminal.records = []

            def disconnect(self):
                terminal.calls.append('disconnect')

        class Zk:
            def connect(self):
                terminal.calls.append('udp' if force_udp else 'tcp')
                if terminal.fail[force_udp]:
                    raise OSError('no answer')
                return Conn()

        return Zk()


class SelfHealing(unittest.TestCase):
    """The terminal a branch PC left locked, or whose TCP session hung, comes back by itself, and
    its log is emptied only when the server holds every record of it."""

    def setUp(self):
        self.device = DeviceConfig()._device(DeviceConfig.SECTION)
        self.device.clear_threshold = 3
        self._real_zk = agent.ZK
        self._real_post = agent._post
        self._real = (agent._sleep, agent.find_terminal, agent.STATE_DIR, agent.diagnose)
        agent.diagnose = lambda device: 'nothing answers'
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        agent.STATE_DIR = Path(self._tmp.name)
        self.waits = []
        agent._sleep = self.waits.append
        agent.find_terminal = lambda device, now=None: None
        self.posted = []

    def tearDown(self):
        agent.ZK = self._real_zk
        agent._post = self._real_post
        agent._sleep, agent.find_terminal, agent.STATE_DIR, agent.diagnose = self._real
        self._tmp.cleanup()

    def _use(self, terminal, verdict=None):
        agent.ZK = terminal.factory

        def post(settings, device, path, body):
            self.posted.append((path, body))
            return verdict or {'ok': True}
        agent._post = post

    def _records(self, n=3):
        return [_Record(i, agent.datetime(2026, 10, 20, 9, i)) for i in range(1, n + 1)]

    def test_every_connection_switches_the_terminal_back_on(self):
        terminal = _Terminal(self._records())
        self._use(terminal)

        agent.read_terminal(self.device)

        self.assertEqual(terminal.calls[:2], ['tcp', 'enable'])

    def test_a_hanging_tcp_session_is_passed_by_over_udp(self):
        terminal = _Terminal(self._records(), fail_tcp=True)
        self._use(terminal)

        records, _capacity = agent.read_terminal(self.device)

        self.assertEqual(terminal.calls[:3], ['tcp', 'udp', 'enable'])
        self.assertEqual(len(records), 3)

    def test_a_terminal_that_answers_neither_way_is_reported(self):
        terminal = _Terminal(fail_tcp=True, fail_udp=True)
        self._use(terminal)

        with self.assertRaises(ConnectionError):
            agent.collect({'url': 'https://hr.example'}, self.device)

        path, body = self.posted[-1]
        self.assertEqual(path, 'status')
        self.assertFalse(body['ok'])
        self.assertIn('not reachable', body['error'])

    def test_the_digest_counts_each_scan_once(self):
        twice = self._records(2) + self._records(1)
        self.assertEqual(agent.log_digest(twice, self.device)['count'], 2)

    def _clear(self, records, verdict, hour=3):
        terminal = _Terminal(records)
        self._use(terminal, verdict)
        now = agent.datetime(2026, 10, 20, hour, 5)
        return terminal, agent.clear_if_due({}, self.device, records, now=now)

    def test_the_log_is_cleared_at_night_once_the_server_holds_all_of_it(self):
        terminal, cleared = self._clear(self._records(), {'match': True})

        self.assertTrue(cleared)
        self.assertEqual(terminal.calls[-3:], ['clear', 'enable', 'disconnect'])
        self.assertEqual(self.posted[0][0], 'verify')

    def test_nothing_is_cleared_when_the_server_is_missing_a_record(self):
        terminal = _Terminal(self._records())
        self._use(terminal, {'match': False, 'server_count': 2})
        with self.assertRaises(RuntimeError):
            agent.clear_if_due({}, self.device, self._records(),
                               now=agent.datetime(2026, 10, 20, 3, 5))
        self.assertEqual(terminal.calls, [], "the terminal is not even opened")

    def test_nothing_is_cleared_by_day_or_below_the_threshold(self):
        _terminal, by_day = self._clear(self._records(), {'match': True}, hour=11)
        _terminal, small = self._clear(self._records(2), {'match': True})

        self.assertFalse(by_day)
        self.assertFalse(small)
        self.assertEqual(self.posted, [])

    def test_a_scan_made_during_the_check_stops_the_clear(self):
        records = self._records()
        terminal = _Terminal(records + [_Record(9, agent.datetime(2026, 10, 20, 3, 4))])
        self._use(terminal, {'match': True})

        with self.assertRaises(RuntimeError):
            agent.clear_if_due({}, self.device, records, now=agent.datetime(2026, 10, 20, 3, 5))

        self.assertNotIn('clear', terminal.calls)
        self.assertEqual(terminal.calls[-2:], ['enable', 'disconnect'])


class RepeatedHour(unittest.TestCase):
    """When Egypt's clocks go back, Thursday 23:00-23:59 local
    happens twice: first at UTC+3, then at UTC+2. Every scan of the second pass was converted at
    +3, landed an hour early, fell under the watermark the first pass had moved, and was dropped."""

    def setUp(self):
        self.device = DeviceConfig()._device(DeviceConfig.SECTION)

    @staticmethod
    def _at(hour, minute, day=29, user=1):
        return _Record(user, agent.datetime(2026, 10, day, hour, minute))

    def _sent(self, records, watermark=None):
        return [(row['device_user_id'], row['timestamp'])
                for row in agent.to_payload(records, self.device, watermark)]

    def test_a_scan_after_the_change_is_sent_at_utc_plus_2(self):
        records = [self._at(23, 30, user=1), self._at(23, 10, user=2)]

        sent = self._sent(records, watermark=agent.datetime(2026, 10, 29, 20, 45))

        self.assertEqual(sent, [('2', '2026-10-29 21:10:00')])

    def test_the_first_pass_stays_at_utc_plus_3(self):
        records = [self._at(23, 10, user=1), self._at(23, 50, user=2),
                   self._at(23, 5, user=3), self._at(23, 40, user=4)]

        self.assertEqual(self._sent(records), [
            ('1', '2026-10-29 20:10:00'), ('2', '2026-10-29 20:50:00'),
            ('3', '2026-10-29 21:05:00'), ('4', '2026-10-29 21:40:00'),
        ])

    def test_times_outside_the_repeated_hour_are_unchanged(self):
        records = [self._at(22, 30, user=1), self._at(23, 30, user=2), self._at(23, 10, user=3),
                   self._at(0, 30, day=30, user=4), self._at(9, 0, day=20, user=5)]

        sent = dict(self._sent(records))

        self.assertEqual(sent['1'], '2026-10-29 19:30:00')
        self.assertEqual(sent['4'], '2026-10-29 22:30:00')
        self.assertEqual(sent['5'], '2026-10-20 06:00:00')

    def test_last_year_s_repeated_hour_does_not_carry_into_this_one(self):
        records = [_Record(1, agent.datetime(2025, 10, 30, 23, 40)),
                   _Record(2, agent.datetime(2025, 10, 30, 23, 20)),
                   self._at(23, 15, user=3)]

        sent = dict(self._sent(records))

        self.assertEqual(sent['2'], '2025-10-30 21:20:00')
        self.assertEqual(sent['3'], '2026-10-29 20:15:00')

    def test_a_scan_the_order_cannot_place_is_reported(self):
        """23:05 then 23:40 never goes backwards, so the log cannot say whether 23:40 was the
        first pass or the second. It is sent at +3 as before, and said so."""
        records = [self._at(23, 5, user=1), self._at(23, 40, user=2)]
        real_now = agent._utcnow
        agent._utcnow = lambda: agent.datetime(2026, 10, 30, 6, 0)
        try:
            with self.assertLogs('retail.agent', 'WARNING') as logs:
                sent = self._sent(records)
        finally:
            agent._utcnow = real_now

        self.assertEqual(sent, [('1', '2026-10-29 20:05:00'), ('2', '2026-10-29 20:40:00')])
        self.assertIn('23:40', " ".join(logs.output))

    def test_a_scan_read_before_the_change_is_not_reported(self):
        records = [self._at(23, 5, user=1), self._at(23, 40, user=2)]
        real_now = agent._utcnow
        agent._utcnow = lambda: agent.datetime(2026, 10, 29, 20, 50)
        try:
            with self.assertNoLogs('retail.agent', 'WARNING'):
                self._sent(records)
        finally:
            agent._utcnow = real_now

    def test_the_digest_counts_both_passes_at_their_own_utc_second(self):
        """The server stores the second pass at its real UTC time, so the digest used to clear the
        terminal must agree, or the log would never be found complete again."""
        records = [self._at(23, 10, user=1), self._at(23, 30, user=2), self._at(23, 10, user=1)]

        summary = agent.log_digest(records, self.device)

        self.assertEqual(summary['count'], 3)
        self.assertEqual(summary['last'], '2026-10-29 21:10:00')


class FutureClock(unittest.TestCase):
    """A terminal whose clock ran ahead posts a punch stamped in the future.
    The server keeps it and answers with a normal verdict; the watermark used to jump to that
    future time, and every real punch after the clock was put right was dropped as already sent
    -- with "nothing new" in the log and an ok status to the server."""

    SERVER_TIME = '2026-10-20T07:00:00'

    def setUp(self):
        self.device = DeviceConfig()._device(DeviceConfig.SECTION)
        self._tmp = tempfile.TemporaryDirectory()
        self._real = (agent.STATE_DIR, agent.SPOOL_DIR, agent.send, agent._utcnow)
        agent.STATE_DIR = Path(self._tmp.name) / 'state'
        agent.SPOOL_DIR = Path(self._tmp.name) / 'spool'
        agent._utcnow = lambda: datetime(2026, 10, 20, 7, 0)
        self.sent = []

        def send(settings, device, batch):
            self.sent.append([row['timestamp'] for row in batch])
            return {'accepted': len(batch), 'duplicates': 0, 'quarantined': 0, 'rejected': [],
                    'server_time': self.SERVER_TIME}
        agent.send = send

    def tearDown(self):
        agent.STATE_DIR, agent.SPOOL_DIR, agent.send, agent._utcnow = self._real
        self._tmp.cleanup()

    def _deliver(self, records):
        self.sent = []
        self.assertTrue(agent.deliver({'batch_size': 500}, self.device, records))
        return [stamp for batch in self.sent for stamp in batch]

    # Cairo is UTC+3: 09:00 local is 06:00 UTC.
    REAL = _Record(1, datetime(2026, 10, 20, 9, 0))
    YEAR_AHEAD = _Record(2, datetime(2027, 10, 20, 11, 0))
    LATER = _Record(3, datetime(2026, 10, 20, 10, 30))

    def test_a_punch_a_year_ahead_does_not_hide_the_next_real_one(self):
        self._deliver([self.REAL, self.YEAR_AHEAD])

        self.assertEqual(agent.read_watermark(self.device.serial),
                         datetime(2026, 10, 20, 7, 10),
                         "the watermark went past the server's clock")
        sent = self._deliver([self.REAL, self.YEAR_AHEAD, self.LATER])
        self.assertIn('2026-10-20 07:30:00', sent, "the real punch after it was dropped")

    def test_a_watermark_left_in_the_future_is_healed(self):
        agent.write_watermark(self.device.serial, datetime(2027, 10, 20, 8, 0))

        with self.assertLogs('retail.agent', 'ERROR'):
            sent = self._deliver([self.REAL, self.LATER])

        self.assertEqual(sent, ['2026-10-20 06:00:00', '2026-10-20 07:30:00'])

    def test_a_spooled_punch_a_year_ahead_is_capped_too(self):
        agent.spool(self.device.serial, [{'device_user_id': '2',
                                          'timestamp': '2027-10-20 08:00:00'}])

        _delivered, clear = agent.flush_spool({}, self.device)

        self.assertTrue(clear)
        self.assertEqual(agent.read_watermark(self.device.serial),
                         datetime(2026, 10, 20, 7, 10))

    def test_an_older_server_without_its_clock_falls_back_to_the_pc(self):
        self.SERVER_TIME = None

        self._deliver([self.REAL, self.YEAR_AHEAD])

        self.assertEqual(agent.read_watermark(self.device.serial),
                         datetime(2026, 10, 20, 7, 10))


class ClockSetBack(FutureClock):
    """A terminal an hour fast is set right. The last run, an hour ahead, left
    the watermark at the server's clock plus ten minutes, and the real scans of the minutes after
    the correction were under it: dropped as already sent, with "nothing new" in the log."""

    def test_a_scan_just_after_the_clock_is_set_back_is_sent(self):
        # 10:30 local on a clock an hour fast is 07:30 UTC, past the server's 07:00: the
        # watermark stops at 07:10.
        self._deliver([_Record(1, datetime(2026, 10, 20, 10, 30))])
        self.assertEqual(agent.read_watermark(self.device.serial), datetime(2026, 10, 20, 7, 10))

        # Set right at 07:02 UTC; somebody scans at 07:05 UTC, 10:05 local.
        sent = self._deliver([_Record(1, datetime(2026, 10, 20, 10, 30)),
                              _Record(2, datetime(2026, 10, 20, 10, 5))])

        self.assertIn('2026-10-20 07:05:00', sent, "the scan after the correction was dropped")

    def test_older_scans_are_not_sent_again(self):
        self._deliver([self.REAL, self.LATER])

        sent = self._deliver([self.REAL, self.LATER])

        self.assertNotIn('2026-10-20 06:00:00', sent)


class RunLock(unittest.TestCase):
    """One run at a time, and a run that hung does not silence the branch."""

    HOLDER = (
        "import sys, time\n"
        "from pathlib import Path\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "import agent\n"
        "agent.LOCK_FILE = Path(sys.argv[2])\n"
        "with agent.single_instance() as ok:\n"
        "    print('held' if ok else 'busy', flush=True)\n"
        "    time.sleep(120)\n"
    )

    def setUp(self):
        # ignore_cleanup_errors: a venv's python.exe on Windows is a launcher, and the interpreter
        # it started may still be letting go of the file when the launcher has already exited.
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._real_lock = agent.LOCK_FILE
        agent.LOCK_FILE = Path(self._tmp.name) / 'agent.lock'
        # A lock file already holding an earlier run's "pid time", as on every branch PC: its
        # length is what moved the old lock's byte.
        agent.LOCK_FILE.write_text('4321 2026-10-20T10:00:00+00:00', encoding='ascii')
        import subprocess
        self.holder = subprocess.Popen(
            [sys.executable, '-c', self.HOLDER, str(Path(agent.__file__).parent),
             str(agent.LOCK_FILE)], stdout=subprocess.PIPE, text=True)
        self.assertEqual(self.holder.stdout.readline().strip(), 'held')

    def tearDown(self):
        if self.holder.poll() is None:
            self.holder.kill()
        self.holder.wait(timeout=30)
        self.holder.stdout.close()
        agent.LOCK_FILE = self._real_lock
        self._tmp.cleanup()

    def test_a_second_run_leaves_the_first_one_to_finish(self):
        with agent.single_instance() as acquired:
            self.assertFalse(acquired)
        self.assertIsNone(self.holder.poll(), "a run that is not stale is left alone")

    def test_a_run_holding_the_lock_past_the_hour_is_ended(self):
        from datetime import timedelta
        started = datetime.now(timezone.utc) - timedelta(minutes=agent.STALE_LOCK_MINUTES + 30)
        agent.LOCK_FILE.write_text(f'{self.holder.pid} {started.isoformat()}', encoding='ascii')

        with agent.single_instance() as acquired:
            self.assertTrue(acquired)
        self.assertIsNotNone(self.holder.wait(timeout=30), "the hung run was ended")


class _Flaky(_Terminal):
    """A terminal that answers neither way for its first `silent` attempts, at the addresses in
    `answers_at` only."""

    def __init__(self, records=(), silent=0, answers_at=None, serial='SN-TEST-1'):
        super().__init__(records)
        self.silent, self.answers_at, self.serial, self.tried = silent, answers_at, serial, []

    def factory(self, ip, port, timeout, password, force_udp, ommit_ping):
        inner = super().factory(ip, port, timeout, password, force_udp, ommit_ping)
        terminal = self

        class Zk:
            def connect(self):
                terminal.tried.append(ip)
                if terminal.answers_at is not None and ip not in terminal.answers_at:
                    raise OSError('timed out')
                if terminal.silent:
                    terminal.silent -= 0.5        # one attempt is TCP and UDP
                    raise OSError('timed out')
                conn = inner.connect()
                conn.get_serialnumber = lambda: terminal.serial
                return conn
        return Zk()


class Recovery(SelfHealing):
    """The agent gets the terminal back by itself: again and again with waits, at a new address
    when the router moved it, and it says so to the server."""

    def setUp(self):
        super().setUp()
        self._real_deliver = agent.deliver
        agent.deliver = lambda settings, device, records, dry_run=False: True

    def tearDown(self):
        agent.deliver = self._real_deliver
        super().tearDown()

    def test_a_terminal_that_answers_on_the_third_attempt_is_read(self):
        terminal = _Flaky(self._records(), silent=2)
        self._use(terminal)

        records, _capacity = agent.read_terminal(self.device)

        self.assertEqual(len(records), 3)
        self.assertEqual(self.waits, [5, 15])

    def test_a_terminal_that_never_answers_is_given_up_after_every_attempt(self):
        terminal = _Flaky(silent=99)
        self._use(terminal)

        with self.assertRaises(ConnectionError) as failure:
            agent.read_terminal(self.device)

        self.assertEqual(len(terminal.tried), 2 * self.device.connect_attempts)
        self.assertIn(f"after {self.device.connect_attempts} attempt(s)", str(failure.exception))
        self.assertEqual(self.waits, [5, 15, 30])

    def test_a_terminal_the_router_moved_is_found_and_remembered(self):
        terminal = _Flaky(self._records(), answers_at={'192.168.1.77'})
        self._use(terminal)
        configured = self.device.ip
        agent.find_terminal = lambda device, now=None: '192.168.1.77'

        agent.collect({'url': 'https://hr.example'}, self.device)

        path, body = self.posted[-1]
        self.assertEqual((path, body['ok'], body['terminal_ip']), ('status', True, '192.168.1.77'))
        self.assertIn(configured, body['note'])

        # Next run goes straight to the address it was found at.
        again = DeviceConfig()._device(DeviceConfig.SECTION)
        terminal.tried.clear()
        agent.read_terminal(again)
        self.assertEqual(terminal.tried[0], '192.168.1.77')

    def test_the_status_says_the_release(self):
        self._use(_Terminal(self._records()))

        agent.collect({'url': 'https://hr.example'}, self.device)

        self.assertEqual(self.posted[-1][1]['agent_version'], agent.AGENT_VERSION)


class Diagnosis(unittest.TestCase):
    """What the server is told when the terminal does not answer: enough to know whether to look
    at the cable, the router, or the vendor's program on the PC."""

    def setUp(self):
        self._real = (agent._port_open, agent._answers_ping, agent._vendor_programs)
        self.device = DeviceConfig()._device(DeviceConfig.SECTION)

    def tearDown(self):
        agent._port_open, agent._answers_ping, agent._vendor_programs = self._real

    def _say(self, port=False, ping=False, vendor=()):
        agent._port_open = lambda address, port_: port
        agent._answers_ping = lambda address: ping
        agent._vendor_programs = lambda: list(vendor)
        return agent.diagnose(self.device)

    def test_a_terminal_on_the_network_that_will_not_talk_names_the_vendor_program(self):
        said = self._say(port=True, vendor=['ZKTime.exe'])
        self.assertIn('another program', said)
        self.assertIn('ZKTime.exe', said)

    def test_an_address_taken_by_something_else_is_told_apart(self):
        self.assertIn('another device', self._say(ping=True))

    def test_nothing_at_the_address_points_at_power_cable_or_router(self):
        self.assertIn('nothing answers', self._say())

    def test_the_vendor_s_programs_are_recognised_by_name(self):
        for name in ('ZKTime.exe', 'att2000.exe', 'ZKBioTime.exe', 'Ingress.exe'):
            self.assertRegex(name, agent.VENDOR_PROGRAMS)
        self.assertNotRegex('chrome.exe', agent.VENDOR_PROGRAMS)


class Search(unittest.TestCase):
    """Only the terminal with the configured serial is taken, and the network is searched at most
    once an hour."""

    def setUp(self):
        self._real = (agent.ZK, agent._networks, agent._port_open, agent.STATE_DIR)
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        agent.STATE_DIR = Path(self._tmp.name)
        agent._networks = lambda device: [agent.ipaddress.ip_network('10.9.9.0/29')]
        agent._port_open = lambda address, port: address in ('10.9.9.2', '10.9.9.5')
        serials = {'10.9.9.2': 'ANOTHER-BRANCH', '10.9.9.5': 'SN-TEST-1'}

        def factory(ip, port, timeout, password, force_udp, ommit_ping):
            class Conn:
                def get_serialnumber(self):
                    return serials[ip]

                def disconnect(self):
                    pass

            class Zk:
                def connect(self):
                    return Conn()
            return Zk()
        agent.ZK = factory
        self.device = DeviceConfig()._device(DeviceConfig.SECTION)

    def tearDown(self):
        agent.ZK, agent._networks, agent._port_open, agent.STATE_DIR = self._real
        self._tmp.cleanup()

    def test_the_terminal_with_this_serial_is_found_and_no_other(self):
        self.assertEqual(agent.find_terminal(self.device), '10.9.9.5')

    def test_the_network_is_not_searched_twice_within_the_hour(self):
        now = agent._utcnow()
        agent.find_terminal(self.device, now=now)

        self.assertIsNone(agent.find_terminal(self.device, now=now + agent.timedelta(minutes=20)))
        self.assertEqual(agent.find_terminal(self.device, now=now + agent.timedelta(minutes=61)),
                         '10.9.9.5')


class Loop(unittest.TestCase):
    """--loop reads on the quarter hours by the wall clock and a run that hangs is ended."""

    def test_the_next_run_is_on_the_next_quarter_hour(self):
        self.assertEqual(agent.next_run(datetime(2026, 11, 19, 10, 7, 30), 15),
                         datetime(2026, 11, 19, 10, 15))
        self.assertEqual(agent.next_run(datetime(2026, 11, 19, 10, 15), 15),
                         datetime(2026, 11, 19, 10, 30))
        self.assertEqual(agent.next_run(datetime(2026, 11, 19, 23, 50), 15),
                         datetime(2026, 11, 20, 0, 0))

    def test_every_cycle_beats_and_reads_until_told_to_stop(self):
        beats, runs = [], []

        class Held:
            def beat(self):
                beats.append(1)
        real = (agent.run_once, agent.check_update, agent._sleep)
        agent.run_once = lambda settings, devices, dry_run=False: runs.append(1) or 0
        agent.check_update = lambda settings, device: False
        agent._sleep = lambda seconds: None
        try:
            ticks = iter(datetime(2026, 11, 19, 10, m) for m in (1, 14, 16, 29, 31))
            code = agent.run_forever({'interval_minutes': 15}, [object()], Held(), cycles=2,
                                     clock=lambda: next(ticks))
        finally:
            agent.run_once, agent.check_update, agent._sleep = real
        self.assertEqual((code, len(runs)), (0, 2))
        self.assertGreaterEqual(len(beats), 2)

    def test_an_installed_update_ends_the_loop_for_the_launcher(self):
        real = (agent.run_once, agent.check_update)
        agent.run_once = lambda settings, devices, dry_run=False: 0
        agent.check_update = lambda settings, device: True
        try:
            code = agent.run_forever({'interval_minutes': 15}, [object()],
                                     type('H', (), {'beat': lambda self: None})())
        finally:
            agent.run_once, agent.check_update = real
        self.assertEqual(code, agent.EXIT_RESTART)

    def test_a_run_past_the_watchdog_is_ended(self):
        import threading
        fired = threading.Event()
        with agent.Watchdog(minutes=0.001, on_hang=fired.set):
            self.assertTrue(fired.wait(5))

    def test_a_run_inside_the_watchdog_is_left_alone(self):
        import threading
        fired = threading.Event()
        with agent.Watchdog(minutes=1, on_hang=fired.set):
            pass
        self.assertFalse(fired.wait(0.2))


class Update(unittest.TestCase):
    """A newer release is installed only when signed with the release key and it says what it is."""

    def setUp(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        self.key = Ed25519PrivateKey.generate()
        public = self.key.public_key().public_bytes(serialization.Encoding.Raw,
                                                    serialization.PublicFormat.Raw)
        self._real = (agent.UPDATE_PUBLIC_KEY, agent._post)
        agent.UPDATE_PUBLIC_KEY = agent.base64.b64encode(public).decode()
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.target = Path(self._tmp.name) / 'agent.py'
        self.target.write_text("AGENT_VERSION = 'old'\n", encoding='utf-8')
        self.version = '2099.1.1.1'
        self.source = f"AGENT_VERSION = '{self.version}'\nprint('new')\n"

    def tearDown(self):
        agent.UPDATE_PUBLIC_KEY, agent._post = self._real
        self._tmp.cleanup()

    def _offer(self, source=None, version=None, signature=None):
        source = self.source if source is None else source
        signature = signature or self.key.sign(source.encode('utf-8'))
        agent._post = lambda settings, device, path, body: {
            'update': True, 'version': version or self.version, 'source': source,
            'signature': agent.base64.b64encode(signature).decode()}
        return agent.check_update({}, None, target=self.target)

    def test_a_signed_newer_release_is_installed_and_the_old_one_kept(self):
        self.assertTrue(self._offer())
        self.assertEqual(self.target.read_text(encoding='utf-8'), self.source)
        self.assertEqual((self.target.parent / 'agent.py.prev').read_text(encoding='utf-8'),
                         "AGENT_VERSION = 'old'\n")

    def test_a_release_signed_with_another_key_is_refused(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        other = Ed25519PrivateKey.generate().sign(self.source.encode('utf-8'))
        self.assertFalse(self._offer(signature=other))
        self.assertEqual(self.target.read_text(encoding='utf-8'), "AGENT_VERSION = 'old'\n")

    def test_a_file_that_says_another_version_is_refused(self):
        self.assertFalse(self._offer(version='2099.2.2.2'))

    def test_an_older_release_is_not_installed(self):
        older = "AGENT_VERSION = '2000.1.1.1'\n"
        self.assertFalse(self._offer(source=older, version='2000.1.1.1'))

    def test_a_release_that_does_not_compile_is_refused(self):
        broken = f"AGENT_VERSION = '{self.version}'\ndef (:\n"
        self.assertFalse(self._offer(source=broken))


class ShippedRelease(unittest.TestCase):
    """The copy the server hands out is this agent.py, signed with the key this agent.py carries:
    release with sign_release.py, never by editing either copy alone."""

    def test_the_server_s_copy_is_this_file_and_its_signature_holds(self):
        here = Path(agent.__file__).resolve().parent
        shipped = here.parents[1] / 'addons' / 'ar_attendance' / 'data' / 'attendance_agent'
        data = (here / 'agent.py').read_bytes()
        self.assertEqual((shipped / 'agent.py').read_bytes(), data,
                         "run attendance_agent/sign_release.py after changing agent.py")
        signature = agent.base64.b64decode((shipped / 'agent.py.sig').read_text().strip())
        self.assertTrue(agent.verify_signature(data, signature))


class Launcher(unittest.TestCase):
    """The launcher starts the agent again, at once after an update, and takes back an update that
    will not start."""

    def setUp(self):
        import launcher
        self.launcher = launcher
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        folder = Path(self._tmp.name)
        self._real = (launcher.AGENT, launcher.PREVIOUS, launcher.LOG)
        launcher.AGENT, launcher.PREVIOUS, launcher.LOG = (
            folder / 'agent.py', folder / 'agent.py.prev', folder / 'launcher.log')
        launcher.AGENT.write_text('new', encoding='utf-8')
        launcher.PREVIOUS.write_text('old', encoding='utf-8')
        self.waits = []

    def tearDown(self):
        self.launcher.AGENT, self.launcher.PREVIOUS, self.launcher.LOG = self._real
        self._tmp.cleanup()

    def _run(self, codes):
        codes = iter(codes)
        ticks = itertools.count(0, 10)        # each start lasts 10 s: a quick failure
        return self.launcher.supervise(start=lambda: next(codes), wait=self.waits.append,
                                       clock=lambda: next(ticks), rounds=len(self._codes))

    def test_an_update_that_will_not_start_is_taken_back(self):
        self._codes = [1, 1, 1]
        self._run(self._codes)
        self.assertEqual(self.launcher.AGENT.read_text(encoding='utf-8'), 'old')
        self.assertFalse(self.launcher.PREVIOUS.exists())

    def test_another_copy_running_is_never_a_reason_to_take_it_back(self):
        self._codes = [0, 0, 0]
        self._run(self._codes)
        self.assertEqual(self.launcher.AGENT.read_text(encoding='utf-8'), 'new')

    def test_an_installed_update_is_started_without_waiting(self):
        self._codes = [3]
        self._run(self._codes)
        self.assertEqual(self.waits, [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
