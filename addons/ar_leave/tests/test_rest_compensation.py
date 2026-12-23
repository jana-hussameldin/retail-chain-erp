"""«بدل راحة»: HR gives a weekly rest day worked back as a day off instead of its overtime. Never
both for one day, whatever happens to the day, the overtime or the leave afterwards."""
from datetime import date, timedelta

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests import test_overtime as base
from odoo.addons.ar_attendance.tests import test_overtime_rest_day as rest
from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase

TUESDAY, THURSDAY = rest.TUESDAY, rest.THURSDAY
NEXT_MONDAY, NEXT_FRIDAY = date(2026, 3, 16), date(2026, 3, 20)


@tagged('post_install', '-at_install')
class TestRestCompensation(RetailAttendanceCase):

    # Borrowed by name, as the rest day's own tests do: a subclass would rerun every test.
    _branch = base.TestOvertime._branch
    _policy = base.TestOvertime._policy
    _roster = base.TestOvertime._roster
    _attendance = base.TestOvertime._attendance
    _branch_employee = base.TestOvertime._branch_employee
    _week = rest.TestOvertimeRestDay._week

    def setUp(self):
        super().setUp()
        self.branches_root = self.env.ref('ar_hr.branches_department')
        self.shift = self.env.ref('ar_attendance.shift_morning_9_6')
        self.rest_type = self.env.ref('ar_leave.leave_type_rest_compensation')
        self.hr = self._user_in('hr.group_hr_user', 'rc_comp_hr')
        self.gm = self._user_in('ar_hr.group_ceo', 'rc_comp_gm')
        self.employee, self.branch = self._branch_employee()
        self.days = self._week(self.employee)
        self.worked_rest = self.days[TUESDAY]

    def _choose(self, record=None):
        return (record or self.worked_rest).with_user(self.hr).action_rest_compensation()

    def _undo(self):
        return self.worked_rest.with_user(self.hr).action_rest_compensation_undo()

    def _available(self, year=2026):
        return self.employee._retail_rest_available(year)

    def _leave(self, day=NEXT_MONDAY, to=None):
        return self.env['hr.leave'].create({
            'employee_id': self.employee.id, 'holiday_status_id': self.rest_type.id,
            'request_date_from': day, 'request_date_to': to or day})

    def _recalculate(self):
        """The hourly run, then HR's button over the week."""
        self.env['hr.attendance']._cron_calculate_overtime(employee_ids=self.employee.ids)
        self.env['hr.attendance'].search([('employee_id', '=', self.employee.id)]) \
            .with_user(self.hr).action_overtime_recalculate()

    # ------------------------------------------------------------------ the choice

    def test_the_default_stays_overtime_for_the_general_manager(self):
        self.assertEqual(self.worked_rest.retail_overtime_state, 'proposed')
        self.assertEqual(self._available(), 0.0)
        with self.assertRaises(ValidationError):
            self._leave()

    def test_the_day_off_replaces_the_money(self):
        self._choose()

        self.assertEqual(self.worked_rest.retail_overtime_state, 'compensated')
        self.assertEqual(self.worked_rest.retail_overtime_amount, 0.0)
        self.assertEqual(self.worked_rest.retail_overtime_decided_by, self.hr)
        self.assertEqual(self._available(), 1.0)
        self.assertIn(self.hr.name, self.worked_rest.retail_overtime_status_note)
        self.env.flush_all()
        self.assertFalse(self.env['retail.overtime.month'].search([
            ('employee_id', '=', self.employee.id)]), "no hours left for the month to pay")
        with self.assertRaises(UserError):
            self.worked_rest.with_user(self.gm).action_overtime_approve()
        with self.assertRaises(UserError):
            self._choose()

    def test_overtime_already_approved_becomes_a_day_off(self):
        self.worked_rest.with_user(self.gm).action_overtime_approve()
        self._choose()
        self.assertEqual(self.worked_rest.retail_overtime_state, 'compensated')
        self.assertEqual(self._available(), 1.0)

    def test_settled_overtime_cannot_become_a_day_off(self):
        self.worked_rest.with_user(self.gm).action_overtime_approve()
        self.patch(type(self.env['hr.attendance']), '_retail_overtime_restamp_excluded',
                   lambda records: records)
        with self.assertRaises(UserError):
            self._choose()

    def test_only_a_rest_day_worked_is_given_back(self):
        with self.assertRaises(UserError):
            self._choose(self.days[THURSDAY])

    def test_a_refused_day_is_the_general_managers_to_reopen(self):
        self.worked_rest.sudo().retail_overtime_state = 'refused'
        with self.assertRaises(UserError):
            self._choose()

    def test_a_closed_month_is_neither_chosen_nor_taken_back(self):
        close = self.env['retail.attendance.month.close'].sudo().create({
            'date_from': date(2026, 2, 21), 'date_to': date(2026, 3, 20), 'state': 'closed'})
        with self.assertRaises(UserError):
            self._choose()
        close.state = 'open'
        self._choose()
        close.state = 'closed'
        with self.assertRaises(UserError):
            self._undo()
        self.assertEqual(self._available(), 1.0, "what a closed month gave is still there")

    # ------------------------------------------------------------------ the balance

    def test_four_rest_days_worked_are_four_days_off_and_no_fifth(self):
        for week in (1, 2, 3):
            record = self._attendance(self.employee, TUESDAY + timedelta(weeks=week), 9.0, 17.0)
            record.with_user(self.hr)._retail_overtime_rest_day_request("Worked the rest")
            self._choose(record)
        self._choose()
        self.assertEqual(self._available(), 4.0)
        for day in range(4):
            self._leave(date(2026, 4, 6) + timedelta(days=day))
        self.assertEqual(self._available(), 0.0)
        with self.assertRaises(ValidationError):
            self._leave(date(2026, 4, 13))

    def test_the_request_costs_the_friday_the_branch_works(self):
        """The calendar has Friday off and the branch does not: two days away are two days."""
        self._choose()
        with self.assertRaises(ValidationError):
            self._leave(NEXT_FRIDAY - timedelta(days=1), to=NEXT_FRIDAY)
        leave = self._leave(NEXT_FRIDAY)
        self.assertEqual(leave.number_of_days, 1.0)
        self.assertEqual(self._available(), 0.0)

    def test_the_rostered_rest_costs_nothing(self):
        self.env['retail.shift.roster'].create(
            {'employee_id': self.employee.id, 'date': NEXT_MONDAY, 'is_rest': True})
        self._choose()
        leave = self._leave(NEXT_MONDAY, to=NEXT_MONDAY + timedelta(days=1))
        self.assertEqual(leave.number_of_days, 1.0)

    def test_the_balance_is_the_calendar_years(self):
        self._choose()
        self.assertEqual(self._available(2027), 0.0)
        with self.assertRaises(ValidationError):
            self._leave(date(2027, 1, 4))

    def test_hrs_decision_on_an_absence_takes_the_day_off(self):
        self._roster(self.employee, NEXT_MONDAY)
        Day = self.env['retail.attendance.day']
        day = Day.search([('employee_id', '=', self.employee.id), ('date', '=', NEXT_MONDAY)]) \
            or Day.create({'employee_id': self.employee.id, 'date': NEXT_MONDAY})
        day.write({'state': 'absent', 'deduction_days': 1.5})
        with self.assertRaises(ValidationError):
            day.with_user(self.hr)._retail_set_hr_decision('rest_compensation', "Owed a rest")
        self._choose()
        day.with_user(self.hr)._retail_set_hr_decision('rest_compensation', "Owed a rest")
        self.assertEqual((day.state, day.deduction_days), ('leave', 0.0))
        self.assertEqual(self._available(), 0.0)

    # ------------------------------------------------------------------ taking it back

    def test_taking_it_back_proposes_the_overtime_again(self):
        hours = self.worked_rest.retail_overtime_hours
        amount = self.worked_rest.retail_overtime_amount
        self._choose()
        self._undo()
        self.assertEqual(self.worked_rest.retail_overtime_state, 'proposed')
        self.assertEqual(self.worked_rest.retail_overtime_hours, hours)
        self.assertEqual(self.worked_rest.retail_overtime_amount, amount)
        self.assertEqual(self._available(), 0.0)

    def test_it_cannot_be_taken_back_while_the_day_off_stands(self):
        self._choose()
        leave = self._leave()
        with self.assertRaises(UserError):
            self._undo()
        leave.action_approve()
        with self.assertRaises(UserError):
            self._undo()
        self.assertEqual(self.worked_rest.retail_overtime_state, 'compensated')

        leave.action_refuse()
        self._undo()
        self.assertEqual(self.worked_rest.retail_overtime_state, 'proposed')

    # ------------------------------------------------------------------ worked out again

    def test_the_runs_leave_the_choice_alone(self):
        self._choose()
        self.env.flush_all()
        before = self.worked_rest.write_date
        self._recalculate()
        self.worked_rest._retail_calculate_overtime(force=True)
        self.env.flush_all()
        self.assertEqual(self.worked_rest.retail_overtime_state, 'compensated')
        self.assertEqual(self.worked_rest.write_date, before, "nothing written by a run")
        self.assertEqual(self._available(), 1.0)

    def test_judging_the_attendance_day_again_keeps_it(self):
        self._choose()
        self.env['retail.attendance.day']._cron_build_days(
            employee_ids=self.employee.ids, date_from=TUESDAY, date_to=TUESDAY)
        self.assertEqual(self.worked_rest.retail_overtime_state, 'compensated')
        self.assertFalse(self.env['retail.shift.roster']._retail_unwindable(
            self.worked_rest), "a roster entered late does not take its scans apart")

    def test_a_day_no_longer_the_rest_gives_the_day_back(self):
        self._choose()
        self.days[THURSDAY].sudo().unlink()
        self._recalculate()
        self.assertNotEqual(self.worked_rest.retail_overtime_state, 'compensated')
        self.assertFalse(self.worked_rest.retail_overtime_rest_day)
        self.assertEqual(self._available(), 0.0)

    def test_a_day_off_already_taken_holds_the_choice(self):
        """He had the day: taking the choice back would let the money come on top of it."""
        self._choose()
        self._leave()
        self.days[THURSDAY].sudo().unlink()
        self._recalculate()
        self.assertEqual(self.worked_rest.retail_overtime_state, 'compensated')
        self.assertEqual(self._available(), 0.0)

    def test_a_part_of_the_day_arriving_later_is_not_paid(self):
        self._choose()
        evening = self._attendance(self.employee, TUESDAY, 18.0, 22.0)
        evening._retail_calculate_overtime()
        self.assertEqual(evening.retail_overtime_state, 'none')
        self.assertEqual(evening.retail_overtime_hours, 0.0)
        self.assertEqual(self._available(), 1.0, "one rest day, one day off")

        self._undo()
        self.assertEqual(evening.retail_overtime_hours, 12.0, "the whole day is overtime")
        self.assertEqual(self.worked_rest.retail_overtime_state, 'none')

    def test_the_general_manager_does_not_reopen_hrs_choice(self):
        self._choose()
        with self.assertRaises(UserError):
            self.worked_rest.with_user(self.gm).action_overtime_reset_to_draft()

    # ------------------------------------------------------------------ an official holiday

    def _holiday(self):
        return self.env['retail.public.holiday'].create(
            {'name': "Holiday", 'date_from': TUESDAY, 'date_to': TUESDAY})

    def test_an_official_holiday_gives_its_own_day_and_no_second(self):
        self._holiday()
        with self.assertRaises(UserError):
            self._choose()
        self.assertEqual(self.worked_rest.retail_overtime_state, 'proposed')

    def test_a_holiday_entered_afterwards_takes_the_day_back(self):
        self._choose()
        self._holiday()
        self.assertEqual(self._available(), 0.0)
        self._recalculate()
        self.assertEqual(self.worked_rest.retail_overtime_state, 'proposed')

    def test_a_holiday_entered_after_the_day_off_pays_nothing_more(self):
        self._choose()
        self._leave()
        self._holiday()
        self._recalculate()
        self.assertEqual(self.worked_rest.retail_overtime_state, 'compensated')
        self.assertEqual(self._available(), -1.0, "the day taken is owed back")

    # ------------------------------------------------------------------ who may

    def test_only_hr_gives_it_or_takes_it_back(self):
        leader = self._user_in('ar_hr.group_team_leader', 'rc_comp_leader')
        own = self._user_in('base.group_user', 'rc_comp_self')
        self.employee.user_id = own
        for user in (leader, own, self.gm):
            record = self.worked_rest.with_user(user)
            with self.subTest(user=user.login):
                with self.assertRaises(UserError):
                    record.action_rest_compensation()
                with self.assertRaises(AccessError):
                    record.write({'retail_overtime_state': 'compensated'})
        self._choose()
        for user in (leader, own, self.gm):
            with self.subTest(user=user.login), self.assertRaises(UserError):
                self.worked_rest.with_user(user).action_rest_compensation_undo()

    def test_hr_does_not_decide_its_own_rest_day(self):
        self.employee.user_id = self.hr
        with self.assertRaises(UserError):
            self._choose()

    def test_the_days_and_the_balance_are_read_by_whom_they_concern(self):
        self._choose()
        stranger = self._user_in('ar_hr.group_team_leader', 'rc_comp_other_leader')
        colleague = self._user_in('base.group_user', 'rc_comp_colleague')
        domain = [('retail_overtime_state', '=', 'compensated'),
                  ('employee_id', '=', self.employee.id)]
        self.assertTrue(self.env['hr.attendance'].with_user(self.hr).search(domain))
        for user in (stranger, colleague):
            with self.subTest(user=user.login):
                self.assertFalse(self.env['hr.attendance'].with_user(user).search(domain))
                with self.assertRaises(AccessError):
                    self.worked_rest.with_user(user).read(['retail_overtime_state'])
                with self.assertRaises(AccessError):
                    self.employee.with_user(user).read(['retail_rest_balance'])
        self.assertEqual(self.employee.with_user(self.hr).read(
            ['retail_rest_earned'])[0]['retail_rest_earned'], self.employee.sudo()
            .retail_rest_earned)

    def test_the_buttons_are_hrs(self):
        views = {user: self.env['hr.attendance'].with_user(user).get_view(
            self.env.ref('ar_attendance.view_attendance_overtime_form').id, 'form')['arch']
            for user in (self.hr, self.gm)}
        self.assertIn('action_rest_compensation', views[self.hr])
        self.assertNotIn('action_rest_compensation', views[self.gm])

    # ------------------------------------------------------------------ at scale

    def _people(self, how_many):
        people = self.env['hr.employee']
        for n in range(how_many):
            person = self._employee("Comp %s" % n, department_id=self.branch.id)
            record = self._attendance(person, TUESDAY, 9.0, 17.0)
            record.write({'retail_overtime_state': 'compensated',
                          'retail_overtime_rest_day': True,
                          'retail_overtime_rest_day_reason': "Worked"})
            people |= person
        return people

    def _queries(self, action):
        self.env.flush_all()
        self.env.invalidate_all()
        before = self.env.cr.sql_log_count
        action()
        self.env.flush_all()
        return self.env.cr.sql_log_count - before

    def test_balances_and_runs_cost_the_same_for_five_or_forty(self):
        few, many = self._people(5), self._people(40)
        read = [self._queries(lambda p=people: p.mapped('retail_rest_balance'))
                for people in (few, many)]
        self.assertLessEqual(read[1], read[0] + 1, read)

        def run(people):
            self.env['hr.attendance']._cron_calculate_overtime(employee_ids=people.ids)
        runs = [self._queries(lambda p=people: run(p)) for people in (few, many)]
        # The run's own closed-month lookup is one query a person; the choice adds none to it.
        self.assertLessEqual(runs[1], runs[0] + (len(many) - len(few)) + 5, runs)
        self.assertEqual(set(self.env['hr.attendance'].search(
            [('employee_id', 'in', many.ids)]).mapped('retail_overtime_state')),
            {'compensated'})
