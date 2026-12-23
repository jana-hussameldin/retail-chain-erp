"""The official errand: a full day needs no scan at all, and a
half day only excuses the end of it the errand actually covers. Either way, nothing is deducted
for the day it covers."""
from datetime import datetime
from zoneinfo import ZoneInfo

from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import RetailAttendanceCase


def _today_in_cairo():
    """The same "today" _retail_today_details reads -- the branch's own wall clock, not the
    test runner's, which can disagree with it close to midnight."""
    return datetime.now(ZoneInfo('Africa/Cairo')).date()


@tagged('post_install', '-at_install')
class TestAttendanceMission(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Mission Branch")
        self.device = self._device(department=self.branch, serial_number='MISSION0001')
        self.employee = self._employee(name="Mission Subject", badge=False)
        self.employee.department_id = self.branch
        self._enrol(self.device, 'M1', self.employee)

        self.shift = self.env['retail.shift.type'].create({
            'name': 'Mission 09-17', 'code': 'MISSION_%s' % self.employee.id,
            'shift_family': 'fixed', 'hour_from': 9.0, 'hour_to': 17.0,
            'effective_date': '2024-01-01',
        })
        self.env['retail.branch.policy'].search(
            [('department_id', '=', self.branch.id)]).unlink()
        self.policy = self.env['retail.branch.policy'].create({
            'department_id': self.branch.id, 'shift_policy': 'fixed',
            'fixed_shift_type_id': self.shift.id, 'rest_dayofweek': '4',
        })
        self.Mission = self.env['retail.attendance.mission']
        self.Day = self.env['retail.attendance.day']

    def _day(self, day_str):
        return self.Day.search([('employee_id', '=', self.employee.id), ('date', '=', day_str)])

    def _punch(self, day_str, when):
        self.env['retail.attendance.punch'].create({
            'device_id': self.device.id, 'device_user_id': 'M1',
            'punch_time': '%s %s' % (day_str, when)})

    # ------------------------------------------------------------------ full day

    def test_full_day_mission_needs_no_punch_and_deducts_nothing(self):
        self.Mission.create({
            'employee_id': self.employee.id, 'date_from': '2026-09-02', 'date_to': '2026-09-02',
            'mission_type': 'full', 'destination': "Supplier warehouse", 'reason': "Stock pickup"})

        self.Day._cron_build_days(employee_ids=self.employee.ids)

        day = self._day('2026-09-02')
        self.assertEqual(day.state, 'mission')
        self.assertEqual(day.deduction_days, 0.0)
        self.assertFalse(day.missing_punch)

    def test_full_day_mission_overrides_what_would_otherwise_be_an_absence(self):
        """is a Wednesday: rostered, no scan, would ordinarily be a 1.5 day absence."""
        self.env['retail.shift.roster'].create({
            'employee_id': self.employee.id, 'date': '2026-09-02',
            'shift_type_id': self.shift.id, 'is_rest': False})
        self.Mission.create({
            'employee_id': self.employee.id, 'date_from': '2026-09-02', 'date_to': '2026-09-02',
            'mission_type': 'full', 'destination': "Head office", 'reason': "Meeting"})

        self.Day._cron_build_days(employee_ids=self.employee.ids)

        day = self._day('2026-09-02')
        self.assertEqual(day.state, 'mission')
        self.assertEqual(day.deduction_days, 0.0)

    # ------------------------------------------------------------------ half day

    def test_half_day_mission_first_half_with_one_punch_deducts_nothing(self):
        """Only the return scan at the end of the day -- no pair forms, which the engine would
        otherwise call a forgotten punch."""
        self.Mission.create({
            'employee_id': self.employee.id, 'date_from': '2026-09-02', 'date_to': '2026-09-02',
            'mission_type': 'half', 'half_period': 'first_half',
            'destination': "Bank", 'reason': "Deposit"})
        self._punch('2026-09-02', '14:00:00')

        self.Day._cron_build_days(employee_ids=self.employee.ids)

        day = self._day('2026-09-02')
        self.assertEqual(day.state, 'mission')
        self.assertEqual(day.deduction_days, 0.0)
        self.assertFalse(day.missing_punch)

    def test_half_day_mission_second_half_with_one_punch_deducts_nothing(self):
        """Only the morning check-in -- the employee leaves for the errand and does not return."""
        self.Mission.create({
            'employee_id': self.employee.id, 'date_from': '2026-09-02', 'date_to': '2026-09-02',
            'mission_type': 'half', 'half_period': 'second_half',
            'destination': "Tax office", 'reason': "Filing"})
        self._punch('2026-09-02', '06:00:00')

        self.Day._cron_build_days(employee_ids=self.employee.ids)

        day = self._day('2026-09-02')
        self.assertEqual(day.state, 'mission')
        self.assertEqual(day.deduction_days, 0.0)
        self.assertFalse(day.missing_punch)

    def test_half_day_mission_first_half_excuses_late_arrival_but_not_early_departure(self):
        self.Mission.create({
            'employee_id': self.employee.id, 'date_from': '2026-09-02', 'date_to': '2026-09-02',
            'mission_type': 'half', 'half_period': 'first_half',
            'destination': "Bank", 'reason': "Deposit"})
        # Returns at 12:00 (three hours "late" against the 09:00 shift, excused) and leaves at
        # 13:00, well over an hour before the 17:00 end -- a real early departure of its own.
        self._punch('2026-09-02', '09:00:00')
        self._punch('2026-09-02', '10:00:00')
        self.env['retail.attendance.punch']._cron_build_attendances(
            employee_ids=self.employee.ids)

        self.Day._cron_build_days(employee_ids=self.employee.ids)

        day = self._day('2026-09-02')
        self.assertEqual(day.late_minutes, 180, "still recorded, just not weighed")
        self.assertGreater(day.early_leave_minutes, 60)
        self.assertEqual(day.excess_minutes, 0, "the excused lateness counts for nothing")
        self.assertEqual(day.motammem_minutes, day.early_leave_minutes,
                         "the early departure is charged as time not worked")

    def test_half_day_mission_second_half_excuses_early_departure_but_not_late_arrival(self):
        self.Mission.create({
            'employee_id': self.employee.id, 'date_from': '2026-09-02', 'date_to': '2026-09-02',
            'mission_type': 'half', 'half_period': 'second_half',
            'destination': "Tax office", 'reason': "Filing"})
        # Arrives 06:20 UTC (09:20 local, 20 minutes late -- a real lateness) then leaves for the
        # errand at 08:00 UTC (11:00 local), well before the 17:00 end.
        self._punch('2026-09-02', '06:20:00')
        self._punch('2026-09-02', '08:00:00')
        self.env['retail.attendance.punch']._cron_build_attendances(
            employee_ids=self.employee.ids)

        self.Day._cron_build_days(employee_ids=self.employee.ids)

        day = self._day('2026-09-02')
        self.assertEqual(day.late_minutes, 20)
        self.assertGreater(day.early_leave_minutes, 60)
        self.assertEqual(day.excess_minutes, day.late_minutes,
                         "only the late arrival should count towards the escalation")

    def test_mission_stays_visible_on_a_day_that_otherwise_reads_ok(self):
        self.Mission.create({
            'employee_id': self.employee.id, 'date_from': '2026-09-02', 'date_to': '2026-09-02',
            'mission_type': 'half', 'half_period': 'second_half',
            'destination': "Tax office", 'reason': "Filing"})
        self._punch('2026-09-02', '06:05:00')
        self._punch('2026-09-02', '08:00:00')
        self.env['retail.attendance.punch']._cron_build_attendances(
            employee_ids=self.employee.ids)

        self.Day._cron_build_days(employee_ids=self.employee.ids)

        day = self._day('2026-09-02')
        self.assertEqual(day.state, 'ok', "arrival was inside the grace period")
        self.assertTrue(day.mission_id, "the errand is still on record for anyone reading the day")
        self.assertIn("errand", day.explanation,
                      "a day that ended at 11:00 explained itself as inside the grace period")

    # ------------------------------------------------------------------ validation

    def test_a_half_day_errand_must_say_which_half(self):
        with self.assertRaises(ValidationError):
            self.Mission.create({
                'employee_id': self.employee.id, 'date_from': '2026-09-02',
                'date_to': '2026-09-02', 'mission_type': 'half',
                'destination': "Somewhere", 'reason': "Something"})

    def test_a_half_day_errand_cannot_span_more_than_one_day(self):
        with self.assertRaises(ValidationError):
            self.Mission.create({
                'employee_id': self.employee.id, 'date_from': '2026-09-02',
                'date_to': '2026-09-03', 'mission_type': 'half', 'half_period': 'first_half',
                'destination': "Somewhere", 'reason': "Something"})

    def test_a_full_day_errand_does_not_take_a_half(self):
        with self.assertRaises(ValidationError):
            self.Mission.create({
                'employee_id': self.employee.id, 'date_from': '2026-09-02',
                'date_to': '2026-09-02', 'mission_type': 'full', 'half_period': 'first_half',
                'destination': "Somewhere", 'reason': "Something"})

    def test_two_errands_cannot_cover_the_same_day(self):
        self.Mission.create({
            'employee_id': self.employee.id, 'date_from': '2026-09-02', 'date_to': '2026-09-02',
            'mission_type': 'full', 'destination': "Somewhere", 'reason': "Something"})
        with self.assertRaises(ValidationError):
            self.Mission.create({
                'employee_id': self.employee.id, 'date_from': '2026-09-01',
                'date_to': '2026-09-03', 'mission_type': 'full',
                'destination': "Somewhere else", 'reason': "Something else"})

    # ------------------------------------------------------------------ today's board

    def test_todays_board_carries_an_independent_mission_bucket(self):
        today = _today_in_cairo()
        self.Mission.create({
            'employee_id': self.employee.id, 'date_from': today, 'date_to': today,
            'mission_type': 'full', 'destination': "Somewhere", 'reason': "Something"})

        details = self.employee._retail_today_details()

        fact = details[self.employee.id]
        self.assertEqual(fact['buckets'], {'mission'},
                         "a full-day errand answers for the whole day on its own")

    def test_mission_card_opens_exactly_the_row_it_counts(self):
        today = _today_in_cairo()
        self.Mission.create({
            'employee_id': self.employee.id, 'date_from': today, 'date_to': today,
            'mission_type': 'full', 'destination': "Somewhere", 'reason': "Something"})

        cards = {c['key']: c for c in self.env['retail.attendance.today']._retail_cards()}
        mission_card = cards['mission_today']
        opened = self.env[mission_card['model']].search(mission_card['domain'])
        self.assertEqual(mission_card['value'], len(opened))
        self.assertIn(self.employee, opened.mapped('employee_id'))

    # ------------------------------------------------------------------ who records it

    def _login_for(self, employee, login, group='ar_hr.group_team_leader'):
        employee.user_id = self.env['res.users'].create({
            'name': login, 'login': login,
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref(group).id])]})
        return employee.user_id

    def _values(self, employee):
        return {'employee_id': employee.id, 'date_from': '2026-09-02', 'date_to': '2026-09-02',
                'mission_type': 'full', 'destination': "Supplier", 'reason': "Stock pickup"}

    def test_hr_records_an_errand_and_nobody_else_for_another(self):
        officer = self._login_for(self._employee(name="Mission Officer", badge=False),
                                  'rc_mission_hr', 'hr.group_hr_user')
        manager = self._employee(name="Mission Manager", badge=False,
                                 department_id=self.branch.id)
        self.branch.manager_id = manager
        user = self._login_for(manager, 'rc_mission_manager')

        with self.assertRaises(UserError):
            self.Mission.with_user(user).create(self._values(self.employee))
        mission = self.Mission.with_user(officer).create(self._values(self.employee))
        self.assertEqual(mission.state, 'recorded')

    def test_an_errand_asked_for_waits_for_hr(self):
        """Written straight to recorded it took the absence off at once."""
        self.employee.department_id = self.env['hr.department'].create({
            'name': "Mission Real Branch",
            'parent_id': self.env.ref('ar_hr.branches_department').id})
        user = self._login_for(self.employee, 'rc_mission_asker')
        mission = self.Mission.with_user(user).create(self._values(self.employee))
        self.assertEqual(mission.state, 'requested')
        with self.assertRaises(UserError):
            mission.with_user(user).write({'state': 'recorded'})
        with self.assertRaises(UserError):
            mission.with_user(user).action_approve_request()
        self.assertEqual(mission.state, 'requested')
