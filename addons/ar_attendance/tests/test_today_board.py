"""Who is in, who is absent, who is still to come and who is off, today.

The dashboards used to answer "in today" from built attendance days, which need a paired check-out
and a rostered shift: they read zero for everybody still at work and for every branch nobody has
rostered. This is answered from the scans and the schedule instead, and "absent" is only ever said
about somebody a schedule says should be here.

is a Monday. Cairo is UTC+3 in September.
"""
from freezegun import freeze_time

from odoo import fields, sql_db
from odoo.tests import tagged

from ..models.retail_attendance_today import REFRESH_LOCK

from .common import RetailAttendanceCase

TEN_IN_CAIRO = '2026-09-21 07:00:00'
SIX_PM_IN_CAIRO = '2026-09-21 15:00:00'
DAY = '2026-09-21'


@tagged('post_install', '-at_install')
class TestTodayBoard(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Board Branch", parent_id=root.id)
        self.other_branch = self._department("Board Other", parent_id=root.id)
        self.head_office = self._department("Board Head Office")

        Policy = self.env['retail.branch.policy']
        self.shift = self._shift('BOARD_MORNING', 8.0, 17.0)
        self.evening = self._shift('BOARD_EVENING', 16.0, 1.0)
        self.admin_shift = self._shift('BOARD_ADMIN', 9.0, 17.0)
        for department in (self.branch, self.other_branch, self.head_office):
            Policy.search([('department_id', '=', department.id)]).unlink()
        Policy.create({'department_id': self.branch.id, 'shift_policy': 'roster'})
        Policy.create({'department_id': self.other_branch.id, 'shift_policy': 'roster'})
        Policy.create({'department_id': self.head_office.id, 'shift_policy': 'fixed',
                       'fixed_shift_type_id': self.admin_shift.id, 'rest_dayofweek': '4'})

        self.device = self._device(department=self.branch, serial_number='BOARD0001')
        self.Roster = self.env['retail.shift.roster']
        self.Employee = self.env['hr.employee']

    # ------------------------------------------------------------ helpers

    def _shift(self, code, hour_from, hour_to):
        return self.env['retail.shift.type'].create({
            'name': code, 'code': '%s_%s' % (code, self.env.uid), 'hour_from': hour_from,
            'hour_to': hour_to, 'shift_family': 'morning', 'effective_date': '2024-01-01'})

    def _person(self, name, department=None, scanned=False, roster=None, enrolled=True):
        """roster: a shift record, 'rest', or None for nothing entered. Enrolled by default: a
        person with no number on any terminal is a case of its own."""
        person = self._employee(name, department_id=(department or self.branch).id, badge=False)
        if scanned or enrolled:
            number = 'B%s' % person.id
            self._enrol(self.device, number, person)
        if scanned:
            self._punch(self.device, number, when='2026-09-21 05:30:00')
        if roster == 'rest':
            self.Roster.create({'employee_id': person.id, 'date': DAY, 'is_rest': True})
        elif roster:
            self.Roster.create({'employee_id': person.id, 'date': DAY, 'shift_type_id': roster.id})
        return person

    def _board(self, **kwargs):
        with freeze_time(kwargs.pop('at', TEN_IN_CAIRO)):
            board = self.Employee._retail_today_board(**kwargs)
        return {key: set(ids) for key, ids in board.items()}

    # ------------------------------------------------------------ official holidays

    def test_head_office_is_off_on_an_official_holiday_not_absent(self):
        """Its fixed shift gives way to the holiday on the judged day, which reads rest; the
        board kept it on the shift, and once a colleague's scan showed the terminal delivering
        everybody else at head office read absent."""
        self.env['resource.calendar.leaves'].create({
            'name': "Board Holiday", 'resource_id': False, 'calendar_id': False,
            'company_id': False, 'time_type': 'leave',
            'date_from': '2026-09-20 21:00:00', 'date_to': '2026-09-21 21:00:00'})
        office = self._person("Board Office On Holiday", department=self.head_office)

        board = self._board(at=SIX_PM_IN_CAIRO)

        self.assertIn(office.id, board['leave'])
        self.assertNotIn(office.id, board['absent'] | board['pending'] | board['late'])

    # ------------------------------------------------------------ the five answers

    def test_somebody_who_scanned_is_present_whatever_the_schedule_says(self):
        unscheduled = self._person("Board Unscheduled", scanned=True)
        on_a_day_off = self._person("Board Off But Here", scanned=True, roster='rest')

        board = self._board()

        self.assertLessEqual({unscheduled.id, on_a_day_off.id}, board['present'])
        self.assertFalse({unscheduled.id, on_a_day_off.id} & (
            board['absent'] | board['later'] | board['leave'] | board['unknown']),
            "a person is in exactly one place")

    def test_last_nights_shift_ending_after_midnight_is_not_today(self):
        """somebody working 8 pm to 2 am. Their scan out after midnight
        belongs to the day the shift started, not to this morning."""
        rostered = self._person("Board Night Rostered", enrolled=True)
        self.Roster.create({'employee_id': rostered.id, 'date': '2026-09-20',
                            'shift_type_id': self.evening.id})
        number = 'B%s' % rostered.id
        self._punch(self.device, number, when='2026-09-20 13:00:00')   # 16:00 Cairo
        self._punch(self.device, number, when='2026-09-20 21:40:00')   # 00:40 Cairo, the 21st

        unrostered = self._person("Board Night Unrostered", enrolled=True)
        number = 'B%s' % unrostered.id
        self._punch(self.device, number, when='2026-09-20 17:00:00')   # 20:00 Cairo
        self._punch(self.device, number, when='2026-09-20 23:00:00')   # 02:00 Cairo, the 21st

        morning = self._person("Board Morning Unrostered", enrolled=True)
        self._punch(self.device, 'B%s' % morning.id, when='2026-09-21 05:00:00')  # 08:00 Cairo

        board = self._board()

        self.assertNotIn(rostered.id, board['present'])
        self.assertNotIn(unrostered.id, board['present'])
        self.assertIn(morning.id, board['present'])
        with freeze_time(TEN_IN_CAIRO):
            self.assertFalse(unrostered._retail_scanned_in_now())

    def test_a_rostered_shift_that_ended_with_no_scan_is_absent(self):
        """The owner's definition: absent once the shift is OVER with no scan and no
        approved leave -- not the moment it starts."""
        person = self._person("Board Absent", roster=self.shift)     # 08:00-17:00

        self.assertIn(person.id, self._board(at=SIX_PM_IN_CAIRO)['absent'])

    def test_a_running_shift_with_no_scan_yet_is_late_not_absent(self):
        person = self._person("Board Not Here Yet", roster=self.shift)   # 08:00, now 10:00

        board = self._board()

        self.assertIn(person.id, board['late'])
        self.assertNotIn(person.id, board['absent'])

    def test_somebody_who_scanned_after_the_grace_period_is_present_and_late(self):
        person = self._person("Board Late Arrival", roster=self.shift)
        number = 'B%s' % person.id
        self._punch(self.device, number, when='2026-09-21 05:45:00')    # 08:45 against 08:00

        board = self._board()

        self.assertIn(person.id, board['present'])
        self.assertIn(person.id, board['late'])

    def test_a_rostered_shift_that_has_not_started_is_due_later(self):
        person = self._person("Board Later", roster=self.evening)    # 16:00, now 10:00

        board = self._board()

        self.assertIn(person.id, board['later'])
        self.assertNotIn(person.id, board['absent'])

    def test_the_shift_is_absent_only_once_the_grace_period_has_passed(self):
        person = self._person("Board Grace", roster=self._shift('BOARD_TEN', 10.0, 19.0))

        # The day's own rule: whole minutes, strictly past the grace. 10:15:59 is still fifteen
        # minutes, which the judged day calls on time, so the board waits for 10:16 as well.
        just_inside = self._board(at='2026-09-21 07:15:59')      # 10:15:59 against 10:00 + 15
        just_past = self._board(at='2026-09-21 07:16:00')
        after_the_shift = self._board(at='2026-09-21 16:00:00')   # 19:00, the shift has ended

        self.assertIn(person.id, just_inside['later'])
        self.assertIn(person.id, just_past['late'])
        self.assertIn(person.id, after_the_shift['absent'])

    def test_a_rest_day_is_a_day_off_and_never_absent(self):
        person = self._person("Board Rest", roster='rest')

        board = self._board()

        self.assertIn(person.id, board['leave'])
        self.assertNotIn(person.id, board['absent'])

    def test_somebody_with_no_number_on_any_terminal_is_unknown_not_absent(self):
        """Scheduled, the shift started, no scan -- but no scan of theirs could ever be recognised."""
        person = self._person("Board Not Enrolled", roster=self.shift, enrolled=False)

        board = self._board()

        self.assertIn(person.id, board['unknown'])
        self.assertNotIn(person.id, board['absent'])

    def test_a_scheduled_shift_still_to_come_is_unknown_too_without_a_number(self):
        person = self._person("Board Not Enrolled Later", roster=self.evening, enrolled=False)

        board = self._board()

        self.assertIn(person.id, board['unknown'])
        self.assertNotIn(person.id, board['later'])

    def test_a_rest_day_is_still_a_day_off_without_a_number(self):
        person = self._person("Board Not Enrolled Rest", roster='rest', enrolled=False)

        self.assertIn(person.id, self._board()['leave'])

    def test_an_inactive_enrolment_does_not_count_as_a_number(self):
        person = self._person("Board Old Number", roster=self.shift)
        self.env['retail.device.enrolment'].search(
            [('employee_id', '=', person.id)]).write({'active': False})

        self.assertIn(person.id, self._board()['unknown'])

    def test_nobody_scheduled_is_unknown_never_absent(self):
        person = self._person("Board Nothing Entered")

        board = self._board()

        self.assertIn(person.id, board['unknown'])
        self.assertNotIn(person.id, board['absent'])

    def test_a_fixed_shift_department_needs_no_roster_row_to_be_scheduled(self):
        person = self._person("Board Head Office Person", department=self.head_office)

        self.assertIn(person.id, self._board()['late'], "09:00 fixed shift, now 10:00")
        self.assertIn(person.id, self._board(at=SIX_PM_IN_CAIRO)['absent'],
                      "the 09:00-17:00 shift is over")
        self.assertIn(person.id, self._board(at='2026-09-21 05:30:00')['later'],
                      "08:30 is before it starts")

    def test_the_weekly_rest_day_of_a_fixed_shift_department_is_a_day_off(self):
        person = self._person("Board Friday Person", department=self.head_office)

        board = self._board(at='2026-09-25 07:00:00')     # a Friday

        self.assertIn(person.id, board['leave'])

    def test_an_archived_employee_is_in_no_list(self):
        person = self._person("Board Gone", roster=self.shift)
        person.active = False

        board = self._board()

        self.assertFalse(person.id in set().union(*board.values()))

    # ------------------------------------------------------------ who may see whom

    def test_the_scope_narrows_the_lists_to_a_branch(self):
        here = self._person("Board Here", roster=self.shift)
        there = self._person("Board There", department=self.other_branch, roster=self.shift)

        board = self._board(at=SIX_PM_IN_CAIRO, scope=[('department_id', '=', self.branch.id)])

        self.assertIn(here.id, board['absent'])
        self.assertNotIn(there.id, board['absent'])

    def test_a_team_leader_is_told_about_their_own_team_only(self):
        leader = self._employee("Board Leader", department_id=self.branch.id, badge=False)
        leader.user_id = self._user_in('ar_hr.group_team_leader', 'rc_board_leader')
        here = self._person("Board Mine", roster=self.shift)
        here.parent_id = leader
        there = self._person("Board Not Mine", roster=self.shift)

        with freeze_time(SIX_PM_IN_CAIRO):
            board = self.Employee.with_user(leader.user_id)._retail_today_board()

        self.assertIn(here.id, board['absent'])
        self.assertNotIn(there.id, set().union(*map(set, board.values())))


@tagged('post_install', '-at_install')
class TestTodayBoardSilentTerminal(RetailAttendanceCase):
    """a terminal that went silent is not everybody it serves being absent."""
    terminals_deliver = False

    def setUp(self):
        super().setUp()
        self.branch = self._department(
            "Board Silent Branch", parent_id=self.env.ref('ar_hr.branches_department').id)
        Policy = self.env['retail.branch.policy']
        Policy.search([('department_id', '=', self.branch.id)]).unlink()
        Policy.create({'department_id': self.branch.id, 'shift_policy': 'roster'})
        shift = self.env['retail.shift.type'].create({
            'name': 'BOARD_SILENT', 'code': 'BOARD_SILENT_%s' % self.env.uid, 'hour_from': 8.0,
            'hour_to': 17.0, 'shift_family': 'morning', 'effective_date': '2024-01-01'})
        self.device = self._device(department=self.branch, serial_number='BOARDSIL1')
        self.person = self._employee("Board Silent Person", department_id=self.branch.id,
                                     badge=False)
        self._enrol(self.device, 'S1', self.person)
        self.env['retail.shift.roster'].create({
            'employee_id': self.person.id, 'date': DAY, 'shift_type_id': shift.id})

    def _board(self, at=SIX_PM_IN_CAIRO):
        with freeze_time(at):
            board = self.env['hr.employee']._retail_today_board()
        return {key: set(ids) for key, ids in board.items()}

    def test_a_silent_terminal_leaves_its_people_pending_not_absent(self):
        """"""
        self.device.sudo().write({'last_seen': '2026-09-21 06:00:00'})   # 09:00, then nothing

        board = self._board()

        self.assertNotIn(self.person.id, board['absent'])
        self.assertNotIn(self.person.id, board['unknown'])
        self.assertIn(self.person.id, board['pending'])

    def test_nobody_on_a_terminal_off_since_yesterday_is_unknown(self):
        """a branch with no roster whose terminal stopped the day before showed
        everybody "unknown" and nobody waiting for the terminal."""
        unrostered = self._employee("Board Unrostered", department_id=self.branch.id, badge=False)
        self._enrol(self.device, 'S2', unrostered)
        self.device.sudo().write({'last_seen': '2026-09-20 10:00:00'})

        board = self._board()

        self.assertIn(unrostered.id, board['pending'])
        self.assertNotIn(unrostered.id, board['unknown'])

    def test_no_roster_on_a_terminal_that_still_sends_is_still_unknown(self):
        unrostered = self._employee("Board Unrostered Live", department_id=self.branch.id,
                                    badge=False)
        self._enrol(self.device, 'S3', unrostered)
        self.device.sudo().write({'last_seen': '2026-09-21 14:30:00'})

        board = self._board()

        self.assertIn(unrostered.id, board['unknown'])
        self.assertNotIn(unrostered.id, board['pending'])

    def test_a_running_shift_waits_for_a_terminal_quiet_for_over_an_hour(self):
        """Their scan may be sitting on it: not "not in yet" until the terminal delivers."""
        self._punch(self.device, 'NOT-ENROLLED-1', when='2026-09-21 05:00:00')
        self.device.sudo().write({'last_seen': '2026-09-21 05:50:00'})   # 08:50, now 10:00

        board = self._board(at=TEN_IN_CAIRO)

        self.assertIn(self.person.id, board['pending'])
        self.assertNotIn(self.person.id, board['late'])

    def test_a_running_shift_is_not_in_yet_once_the_terminal_delivered_lately(self):
        self._punch(self.device, 'NOT-ENROLLED-1', when='2026-09-21 06:40:00')
        self.device.sudo().write({'last_seen': '2026-09-21 06:45:00'})   # 09:45, now 10:00

        board = self._board(at=TEN_IN_CAIRO)

        self.assertIn(self.person.id, board['late'])
        self.assertNotIn(self.person.id, board['pending'])

    def test_a_delivery_from_before_lateness_began_does_not_count(self):
        """Heard at 08:05, before the 08:00 shift was late: still inside the hour at 08:50, but
        nothing it sent could hold a scan that makes them late."""
        self._punch(self.device, 'NOT-ENROLLED-1', when='2026-09-21 05:04:00')
        self.device.sudo().write({'last_seen': '2026-09-21 05:05:00'})   # 08:05

        board = self._board(at='2026-09-21 05:50:00')                    # 08:50

        self.assertIn(self.person.id, board['pending'])

    def test_the_row_says_waiting_and_the_card_opens_it(self):
        self.device.sudo().write({'last_seen': '2026-09-21 06:00:00'})
        Today = self.env['retail.attendance.today']

        with freeze_time(SIX_PM_IN_CAIRO):
            Today._retail_refresh()
            cards = {card['key']: card for card in Today._retail_cards()}
        row = Today.search([('employee_id', '=', self.person.id), ('date', '=', DAY)])

        self.assertEqual(row.status, 'pending')
        self.assertTrue(row.is_pending)
        self.assertFalse(row.is_absent or row.is_late or row.is_unknown)
        self.assertIn(row, Today.search(cards['pending_today']['domain']))

    def test_a_forced_refresh_says_when_another_worker_holds_it(self):
        """Review, the alerts job forced a refresh, but while another worker held it
        nothing was rebuilt and nothing said so; it judged "not arrived" on the old rows."""
        Today = self.env['retail.attendance.today']
        other = sql_db.db_connect(self.env.cr.dbname).cursor()
        try:
            other.execute("SELECT pg_advisory_xact_lock(%s)", [REFRESH_LOCK])
            with freeze_time(TEN_IN_CAIRO):
                held = Today._retail_refresh(force=True, report=True)
        finally:
            other.rollback()
            other.close()
        with freeze_time(TEN_IN_CAIRO):
            free = Today._retail_refresh(force=True, report=True)

        self.assertEqual(held, (fields.Date.to_date(DAY), False))
        self.assertEqual(free, (fields.Date.to_date(DAY), True))
        self.assertTrue(Today.search([('employee_id', '=', self.person.id), ('date', '=', DAY)]))

    def test_a_clean_agent_run_with_nobody_scanning_is_a_delivery(self):
        """the agent reported every quarter of an hour that it had read the
        terminal and delivered everything, yet the last punch was over an hour old, and the whole
        head office read "waiting for the terminal" all morning instead of "not in yet"."""
        self._punch(self.device, 'NOT-ENROLLED-1', when='2026-09-21 05:00:00')
        self.device.sudo().write({'last_seen': '2026-09-21 05:00:00'})   # 08:00, the last scan
        with freeze_time('2026-09-21 06:55:00'):                         # 09:55, nobody scanned
            self.device._record_agent_status({'ok': True, 'records': 10, 'capacity': 100000})

        board = self._board(at=TEN_IN_CAIRO)

        self.assertIn(self.person.id, board['late'])
        self.assertNotIn(self.person.id, board['pending'])

    def test_an_agent_run_that_failed_is_not_a_delivery(self):
        self._punch(self.device, 'NOT-ENROLLED-1', when='2026-09-21 05:00:00')
        self.device.sudo().write({'last_seen': '2026-09-21 05:00:00'})
        with freeze_time('2026-09-21 06:55:00'):
            self.device._record_agent_status({'ok': False, 'error': "terminal not reachable"})

        board = self._board(at=TEN_IN_CAIRO)

        self.assertIn(self.person.id, board['pending'])
        self.assertNotIn(self.person.id, board['late'])

    def test_a_clean_agent_run_after_the_shift_makes_them_absent(self):
        """Once the shift is over and the terminal answered with everything delivered, a person
        with no scan is absent, not waiting."""
        self._punch(self.device, 'NOT-ENROLLED-1', when='2026-09-21 05:00:00')
        self.device.sudo().write({'last_seen': '2026-09-21 05:00:00'})
        with freeze_time('2026-09-21 14:30:00'):                         # 17:30, after 17:00
            self.device._record_agent_status({'ok': True})

        board = self._board()

        self.assertIn(self.person.id, board['absent'])
        self.assertNotIn(self.person.id, board['pending'])

    def test_a_working_terminal_that_saw_others_makes_them_absent(self):
        self._punch(self.device, 'NOT-ENROLLED-1', when='2026-09-21 05:00:00')
        self.device.sudo().write({'last_seen': '2026-09-21 14:30:00'})   # after 17:00's end

        self.assertIn(self.person.id, self._board()['absent'])
