"""The employment window after ar_hr's employee return (HR's change list, item 10).

A contract that starts after a gap now starts the employment again. These check that it does so
only for somebody who came back: a renewal with a day between the contracts, two versions back to
back, and a contract start edited later must judge every day exactly as before. Each is built
next to a colleague on one unbroken contract, whose days are what the rules give anyone employed
throughout; the two must match day for day. And for a returner: the days of the first employment
keep what they were judged, a closed month is not touched, a return recorded late charges no
absence for the days before it was recorded, and the days after it follow the stopped-scanning
rule while the person has no terminal number.
"""
from datetime import date, timedelta

from freezegun import freeze_time

from odoo import fields
from odoo.tests import tagged

from .common import RetailAttendanceCase

HIRED = date(2024, 1, 1)
FIRST = date(2026, 11, 21)          # the stopped-scanning rule's first day
TODAY = date(2026, 12, 8)
LAST = TODAY - timedelta(days=1)
# A return falls in a later pay cycle than the departure (cycles run from the 21st to the 20th):
# somebody who left on 24 November is back on 22 December at the earliest, and the days after it
# are judged on the 28th.
LEFT, BACK, AFTER = date(2026, 11, 24), date(2026, 12, 22), date(2026, 12, 28)


@tagged('post_install', '-at_install')
class TestEmploymentWindowEdges(RetailAttendanceCase):

    maxDiff = None

    def setUp(self):
        super().setUp()
        self.branch = self._department(
            "Window Branch", parent_id=self.env.ref('ar_hr.branches_department').id)
        self.env['retail.branch.policy'].search(
            [('department_id', '=', self.branch.id)]).unlink()
        self.env['retail.branch.policy'].create({
            'department_id': self.branch.id, 'shift_policy': 'roster'})
        self.device = self._device(department=self.branch)
        self.device.sudo().last_seen = fields.Datetime.now()
        self.Day = self.env['retail.attendance.day'].sudo()
        self.reason = self.env.ref('hr.departure_resigned')
        self._numbers = iter(range(700, 800))
        # Days are filled in from the first day judged anywhere.
        other = self._person("Window Floor")
        self.Day.create({'employee_id': other.id, 'date': date(2026, 11, 1), 'state': 'absent'})
        self.control = self._person("Window Control")

    def _person(self, name):
        employee = self._employee(name=name, badge=False, department_id=self.branch.id,
                                  hire_date=HIRED)
        employee.version_id.sudo().write({'contract_date_start': HIRED})
        self._enrol(self.device, str(next(self._numbers)), employee)
        return employee

    def _build(self, employees, today=TODAY):
        with freeze_time(today.isoformat()):
            self.Day._cron_build_days(employee_ids=employees.ids, date_from=FIRST)

    def _judged(self, employee, first=FIRST, last=LAST):
        """{day: (state, deduction, stopped scanning)} of the days that count."""
        return {day.date: (day.state, day.deduction_days, day.stopped_scanning)
                for day in self.Day.search([('employee_id', '=', employee.id),
                                            ('date', '>=', first), ('date', '<=', last)])}

    def _renew(self, employee, old_end, new_start):
        employee.version_id.sudo().contract_date_end = old_end
        employee.sudo().create_contract(new_start)
        self.env.flush_all()
        self.assertEqual(employee.version_id.contract_date_start, new_start)

    def _assert_judged_like_the_control(self, employee):
        self._build(employee | self.control)
        control = self._judged(self.control)
        self.assertTrue(control, "the rule judged the colleague's days")
        self.assertEqual(self._judged(employee), control)

    # ------------------------------------------------------------------ nobody came back

    def test_a_renewal_with_a_day_between_judges_the_days_as_before(self):
        """Contract to 25 November, the next from the 27th: nobody left, nobody came back. Before
        the change the employment ran from the hire date and these days were judged like the
        colleague's; the change starts it on the 27th and 21 to 26 November are nobody's."""
        employee = self._person("Window Late Renewal")
        self._renew(employee, date(2026, 11, 25), date(2026, 11, 27))
        self._assert_judged_like_the_control(employee)

    def test_two_versions_back_to_back_judge_the_days_as_before(self):
        employee = self._person("Window Back To Back")
        self._renew(employee, date(2026, 11, 25), date(2026, 11, 26))
        self._assert_judged_like_the_control(employee)

    def test_a_contract_start_edited_later_judges_the_days_as_before(self):
        employee = self._person("Window Edited Start")
        employee.version_id.sudo().contract_date_start = date(2026, 11, 25)
        self._assert_judged_like_the_control(employee)

    def test_a_wage_version_of_the_same_contract_judges_the_days_as_before(self):
        employee = self._person("Window Wage Change")
        employee.sudo().create_version({'date_version': date(2026, 11, 26), 'wage': 7000.0})
        self.env.flush_all()
        self._assert_judged_like_the_control(employee)

    # ------------------------------------------------------------------ somebody came back

    def _leave_and_return(self, employee, left=LEFT, back=BACK, today=AFTER):
        with freeze_time(today.isoformat()):
            # The terminal has delivered lately, as of that day.
            self.device.sudo().last_seen = fields.Datetime.now()
            return self._leave_and_return_now(employee, left, back)

    def _leave_and_return_now(self, employee, left, back):
        self._leave(employee, left)
        return self._come_back(employee, back)

    def _leave(self, employee, left):
        self.env['hr.departure.wizard'].with_context(
            active_ids=employee.ids, employee_termination=True).create({
                'employee_ids': [(6, 0, employee.ids)], 'departure_reason_id': self.reason.id,
                'departure_date': left, 'set_date_end': True,
            }).action_register_departure()

    def _come_back(self, employee, back):
        request = self.env['retail.employee.return'].create(
            {'employee_id': employee.id, 'return_date': back})
        request.action_hr_approve()
        self.assertTrue(employee.active)
        return request

    def test_the_first_employment_keeps_its_absences_after_the_return(self):
        """Stopped scanning from 21 November, left on the 24th, back on 22 December, the month
        still open. The 21st to the 24th were absences of the first employment and stay so: the
        last payslip of that employment deducts them."""
        employee = self._person("Window Returner")
        self._build(employee, today=date(2026, 11, 27))
        before = self._judged(employee, last=date(2026, 11, 24))
        self.assertEqual(sorted(before), [FIRST + timedelta(days=n) for n in range(4)])
        self.assertEqual({value[0] for value in before.values()}, {'absent'})

        self._leave_and_return(employee)
        self._build(employee, today=AFTER)

        self.assertEqual(self._judged(employee, last=LEFT), before,
                         "the first employment's absences were wiped by the return")
        self.assertFalse(self._judged(employee, first=LEFT + timedelta(days=1),
                                      last=BACK - timedelta(days=1)),
                         "the days away are nobody's")

    def test_a_returner_with_no_terminal_number_is_absent_from_the_day_it_was_recorded(self):
        """Leaving takes the terminal number away, and the return gives it back only when nobody
        holds it since; here a newcomer does. Under the stopped-scanning rule
        somebody on no terminal at all is absent until HR enrols them or marks them as having no
        fingerprint, so the days after HR recorded the return are absences, one day's pay each,
        until HR enrols them again. The days between the return and its recording are not: HR's
        date says they were at work, and the system still held them as gone."""
        employee = self._person("Window Returner Unenrolled")
        number = employee.enrolment_ids.device_user_id
        self._punch(self.device, number, when='2026-11-10 07:00:00')
        with freeze_time(AFTER.isoformat()):
            self.env['hr.departure.wizard'].with_context(
                active_ids=employee.ids, employee_termination=True).create({
                    'employee_ids': [(6, 0, employee.ids)],
                    'departure_reason_id': self.reason.id, 'departure_date': LEFT,
                    'set_date_end': True}).action_register_departure()
            newcomer = self._employee(name="Window Newcomer", badge=False,
                                      department_id=self.branch.id, hire_date=HIRED)
            # A number is one person on its terminal: HR hands the leaver's row over.
            self.env['retail.device.enrolment'].with_context(active_test=False).search([
                ('device_id', '=', self.device.id), ('device_user_id', '=', number),
            ]).write({'employee_id': newcomer.id, 'active': True})
            self.device.sudo().last_seen = fields.Datetime.now()
            request = self.env['retail.employee.return'].create(
                {'employee_id': employee.id, 'return_date': BACK})
            request.action_hr_approve()
        # The hand-over is another request in real life: read their numbers from the database.
        employee.invalidate_recordset(['enrolment_ids'])
        self.assertFalse(employee.enrolment_ids.filtered('active'), "nobody enrolled them again")
        self.assertIn(self.device.name, ' '.join(employee.activity_ids.mapped('summary')), "HR is asked to")

        later = AFTER + timedelta(days=4)
        self._build(employee, today=later)

        self.assertFalse(self._judged(employee, first=BACK, last=AFTER))
        after = self._judged(employee, first=AFTER + timedelta(days=1), last=later)
        self.assertEqual(sorted(after), [AFTER + timedelta(days=n) for n in (1, 2, 3)])
        self.assertEqual(set(after.values()), {('absent', 1.0, True)})

    def test_a_return_recorded_late_counts_the_scans_made_meanwhile(self):
        """Back on the 22nd, recorded on the 28th. The scans of the 22nd and 23rd waited as an
        unknown number's: they become attendance, the days with no scan are nobody's absence,
        and HR has nothing to correct by hand."""
        employee = self._person("Window Returner Late")
        number = employee.enrolment_ids.device_user_id
        with freeze_time('2026-11-30'):
            self._leave(employee, LEFT)
        with freeze_time('2026-12-24'):
            for day in ('2026-12-22', '2026-12-23'):
                self._punch(self.device, number, when='%s 07:00:00' % day)
                self._punch(self.device, number, when='%s 16:30:00' % day)
        Punch = self.env['retail.attendance.punch'].sudo()
        scans = Punch.search([('device_id', '=', self.device.id),
                              ('device_user_id', '=', number)])
        self.assertEqual(set(scans.mapped('state')), {'unmatched'})

        with freeze_time(AFTER.isoformat()):
            self.device.sudo().last_seen = fields.Datetime.now()
            self._come_back(employee, BACK)
            self.assertEqual(scans.employee_id, employee)
            marks = self.env['retail.attendance.rejudge'].search(
                [('employee_id', '=', employee.id)])
            self.assertIn(LEFT + timedelta(days=1), marks.mapped('date'))
            Punch._cron_build_attendances(employee_ids=employee.ids)
        self._build(employee, today=AFTER)

        judged = self._judged(employee, first=LEFT + timedelta(days=1), last=AFTER)
        self.assertEqual(sorted(judged), [BACK, BACK + timedelta(days=1)], "the two days worked")
        self.assertFalse([day for day, (state, cost, _stopped) in judged.items()
                          if state == 'absent' or cost])

    def test_a_fixed_shift_day_before_the_return_was_recorded_is_for_hr(self):
        """Administration's fixed shift names the day itself, so a day with no scan would be an
        absence: before the return was recorded it goes to HR, with nothing deducted."""
        self.env['retail.branch.policy'].search(
            [('department_id', '=', self.branch.id)]).write({
                'shift_policy': 'fixed', 'rest_dayofweek': '4',
                'fixed_shift_type_id': self.env['retail.shift.type'].create({
                    'name': 'Window 09-17', 'code': 'WINDOW_FIXED', 'shift_family': 'fixed',
                    'hour_from': 9.0, 'hour_to': 17.0, 'effective_date': '2024-01-01'}).id})
        employee = self._person("Window Returner Fixed")
        self._leave_and_return(employee)
        later = AFTER + timedelta(days=3)

        self._build(employee, today=later)

        before = self._judged(employee, first=BACK, last=AFTER)
        self.assertTrue(before)
        self.assertEqual({value[:2] for value in before.values()}, {('review', 0.0)})
        after = self._judged(employee, first=AFTER + timedelta(days=1),
                             last=later - timedelta(days=1))
        self.assertEqual({value[:2] for value in after.values()}, {('absent', 1.5)})

    def test_a_returner_marked_without_fingerprint_is_not_absent(self):
        employee = self._person("Window Returner No Fingerprint")
        self._leave_and_return(employee)
        employee.sudo().no_fingerprint_expected = True

        self._build(employee, today=AFTER)

        self.assertFalse(self._judged(employee, first=BACK, last=AFTER - timedelta(days=1)))

    def test_a_return_into_a_closed_month_leaves_the_month_as_it_was_closed(self):
        employee = self._person("Window Returner Closed")
        self._build(employee, today=date(2026, 11, 27))
        self.env['hr.departure.wizard'].with_context(
            active_ids=employee.ids, employee_termination=True).create({
                'employee_ids': [(6, 0, employee.ids)], 'departure_reason_id': self.reason.id,
                'departure_date': date(2026, 11, 20), 'set_date_end': True,
            }).action_register_departure()
        closed = self._judged(employee, first=date(2026, 11, 1), last=date(2026, 11, 30))
        close = self.env['retail.attendance.month.close'].create({
            'date_from': '2026-11-01', 'date_to': '2026-11-30', 'department_id': self.branch.id})
        close.sudo().write({'state': 'closed'})
        # Closing stamps the branch's days with the close (_retail_covers reads the stamp).
        self.Day.with_context(active_test=False).search([
            ('employee_id', '=', employee.id), ('date', '>=', date(2026, 11, 1)),
            ('date', '<=', date(2026, 11, 30))]).write({'close_id': close.id})

        request = self.env['retail.employee.return'].create(
            {'employee_id': employee.id, 'return_date': date(2026, 11, 28)})
        request.action_hr_approve()
        self.assertTrue(employee.active)
        self._build(employee)

        self.assertEqual(self._judged(employee, first=date(2026, 11, 1), last=date(2026, 11, 30)),
                         closed, "a closed month moved")
