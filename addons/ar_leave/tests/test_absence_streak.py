"""Absent several working days in a row: a task for HR, answered once -- left
the job, leave, or an official errand -- and never decided on its own."""
from datetime import date, timedelta

from freezegun import freeze_time

from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from .common import RetailLeaveCase


@tagged('post_install', '-at_install')
class TestAbsenceStreak(RetailLeaveCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Streak Branch", parent_id=root.id)
        self.other_branch = self._department("Streak Other Branch", parent_id=root.id)
        self.employee = self._employee("Streak Person", department_id=self.branch.id)
        self.employee.sudo().hire_date = date(2020, 1, 1)
        self.hr = self._user('hr.group_hr_user', 'streak.hr')
        self.leader = self._user('ar_hr.group_team_leader', 'streak.leader')
        self.Day = self.env['retail.attendance.day'].sudo()
        self.Streak = self.env['retail.absence.streak']

    def _user(self, group, login):
        return self.env['res.users'].create({
            'name': login, 'login': login,
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id, self.env.ref(group).id])]})

    def _days(self, *states, start=7):
        """One judged day per state, from 7 September 2026 on, then the run looked for."""
        days = self.Day.browse()
        for offset, state in enumerate(states):
            days |= self.Day.create({
                'employee_id': self.employee.id, 'date': date(2026, 9, start + offset),
                'state': state, 'deduction_days': 1.5 if state == 'absent' else 0.0})
        self.env['retail.absence.review']._retail_sync(employee_ids=self.employee.ids)
        self.Streak._retail_sync(employee_ids=self.employee.ids)
        return days

    def _open(self):
        return self.Streak.search([('employee_id', '=', self.employee.id), ('state', '=', 'open')])

    def _task_count(self, user):
        """This test's runs on the user's task: a copy of production has real ones too."""
        tasks = self.env['retail.task.board'].with_user(user)._retail_tasks()
        mine = [('employee_id', '=', self.employee.id)]
        return sum(self.env[task['model']].with_user(user).search_count(task['domain'] + mine)
                   for task in tasks if task and task['key'] == 'absence_streak')

    def test_two_absences_are_not_a_run_and_a_third_is(self):
        self._days('absent', 'absent')
        self.assertFalse(self._open())

        self._days('absent', start=9)
        streak = self._open()
        self.assertEqual((streak.date_from, streak.date_to, streak.day_count),
                         (date(2026, 9, 7), date(2026, 9, 9), 3))

    def test_a_rest_day_does_not_break_the_run_and_a_worked_day_does(self):
        self._days('absent', 'rest', 'absent', 'ok', 'absent')
        self.assertFalse(self._open(), "two, then one: no run of three")
        self._days('absent', 'absent', start=12)
        self.assertEqual(self._open().date_from, date(2026, 9, 11))

    def test_a_day_in_review_does_not_break_the_run(self):
        """One definition with the clause-26 warnings: a day not settled
        yet neither breaks the run nor counts in it."""
        self._days('absent', 'review', 'absent', 'absent')
        self.assertEqual(self._open().day_count, 3)

    def test_days_here_and_there_are_no_task_of_their_own(self):
        """the run is the one absence task on My Tasks; twenty-one days
        apart over the year are not a second one."""
        first = date(2026, 1, 1)
        for n in range(21):
            self.Day.create({'employee_id': self.employee.id, 'state': 'absent',
                             'date': first + timedelta(days=3 * n), 'deduction_days': 1.5})
        with freeze_time('2026-09-30'):
            tasks = self.env['retail.task.board'].with_user(self.hr)._retail_tasks()
        keys = {task['key'] for task in tasks if task}
        self.assertIn('absence_streak', keys)
        self.assertNotIn('absence_year', keys)

    def test_the_hourly_run_finds_the_run(self):
        for day in (7, 8, 9):
            self.Day.create({'employee_id': self.employee.id, 'date': date(2026, 9, day),
                             'state': 'absent', 'deduction_days': 1.5})
        # Nobody scanned since the stopped-scanning rule began; keep its absences out of this run.
        self.employee.sudo().retail_fingerprint_mode = 'none'
        self.env['retail.attendance.day']._cron_build_days(employee_ids=self.employee.ids)
        self.assertEqual(self._open().day_count, 3)

    def test_the_threshold_is_a_setting(self):
        self.env['ir.config_parameter'].sudo().set_param('ar_leave.absence_streak_days', '4')
        self._days('absent', 'absent', 'absent')
        self.assertFalse(self._open())

    def test_hr_gets_the_task_and_nobody_else(self):
        self._days('absent', 'absent', 'absent')
        self.assertEqual(self._task_count(self.hr), 1)
        self.assertEqual(self._task_count(self.leader), 0)
        self.assertEqual(self.Streak._retail_open_streaks(self.branch), self._open())
        self.assertFalse(self.Streak._retail_open_streaks(self.other_branch))

    def test_a_run_that_stops_being_absent_takes_its_task_away(self):
        days = self._days('absent', 'absent', 'absent')
        days[1].write({'state': 'ok', 'deduction_days': 0.0})
        self.Streak._retail_sync(employee_ids=self.employee.ids)
        self.assertFalse(self._open())

    def test_leave_asks_for_a_leave_over_the_days_and_answers_the_task(self):
        self._days('absent', 'absent', 'absent')
        streak = self._open()
        action = streak.with_user(self.hr).action_leave()
        wizard = Form(self.env[action['res_model']].with_user(self.hr)
                      .with_context(action['context']))
        wizard.leave_type_id = self.env.ref('ar_leave.leave_type_unpaid')
        wizard.unpaid_reason = 'personal'
        wizard.save().action_confirm()

        self.assertEqual(streak.state, 'leave')
        self.assertEqual(streak.handled_by, self.hr)
        self.assertEqual((streak.leave_id.employee_id, streak.leave_id.request_date_from,
                          streak.leave_id.request_date_to),
                         (self.employee, date(2026, 9, 7), date(2026, 9, 9)))
        self.assertEqual(streak.leave_id.state, 'confirm', "approved the usual way, not here")
        self.assertEqual(streak.leave_id.retail_unpaid_reason, 'personal')
        self.assertEqual(self._task_count(self.hr), 0)
        # The form as HR's client reads it, every field with its name.
        view = self.env.ref('ar_leave.view_absence_streak_form')
        arch = self.Streak.with_user(self.hr).get_views([(view.id, 'form')])
        names = arch['models']['retail.absence.streak']['fields']
        spec = {name: {'fields': {'display_name': {}}} if self.Streak._fields[name].relational
                else {} for name in names}
        self.assertTrue(streak.with_user(self.hr).web_read(spec)[0]['leave_id'])

        self.Streak._retail_sync(employee_ids=self.employee.ids)
        self.assertEqual(self.Streak.search_count([('employee_id', '=', self.employee.id)]), 1,
                         "an answered run does not come back")
        self._days('ok', 'absent', 'absent', 'absent', start=10)
        self.assertEqual(self._open().date_from, date(2026, 9, 11), "a new run asks again")

    def test_errand_by_hr_records_every_day(self):
        """HR approves an errand itself: the days are errands at once, with
        no operations manager step after it."""
        self._days('absent', 'absent', 'absent')
        streak = self._open()
        action = streak.with_user(self.hr).action_errand()
        wizard = Form(self.env[action['res_model']].with_user(self.hr)
                      .with_context(action['context']))
        wizard.reason = "Stocktaking at the warehouse"
        wizard.save().action_confirm()

        reviews = self.env['retail.absence.review'].search(
            [('employee_id', '=', self.employee.id)])
        self.assertEqual(len(reviews), 3)
        self.assertEqual(set(reviews.mapped('state')), {'approved'})
        self.assertEqual(set(reviews.mapped('outcome')), {'mission'})
        self.assertEqual(len(reviews.mission_id), 3)
        self.assertEqual(set(reviews.day_id.mapped('state')), {'mission'})
        self.assertEqual(streak.state, 'mission')

    def test_left_the_job_opens_departures_filled_in_and_answers_the_task(self):
        self._days('absent', 'absent', 'absent')
        streak = self._open()
        with self.assertRaises(UserError):
            streak.with_user(self.leader).action_left_the_job()

        action = streak.with_user(self.hr).action_left_the_job()
        self.assertEqual(action['res_model'], 'retail.departure')
        form = Form(self.env['retail.departure'].with_user(self.hr)
                    .with_context(action['context']))
        with form.line_ids.edit(0) as line:
            self.assertEqual(line.employee_id, self.employee)
            self.assertEqual(line.departure_date, date(2026, 9, 6))
            self.assertEqual(line.reason_id, self.env.ref('ar_hr.departure_reason_absconded'),
                             "a run of absences answered this way is abandonment")
        form.save().action_confirm()

        self.assertFalse(self.employee.active)
        self.assertEqual(self.employee.sudo().departure_reason_id,
                         self.env.ref('ar_hr.departure_reason_absconded'))
        self.assertEqual(streak.state, 'left')
        self.assertEqual(streak.handled_by, self.hr)

    def test_hr_can_give_another_reason_and_the_file_keeps_it(self):
        self._days('absent', 'absent', 'absent')
        streak = self._open()

        action = streak.with_user(self.hr).action_left_the_job()
        form = Form(self.env['retail.departure'].with_user(self.hr)
                    .with_context(action['context']))
        with form.line_ids.edit(0) as line:
            line.reason_id = self.env.ref('ar_hr.departure_reason_salary')
        form.save().action_confirm()

        self.assertEqual(self.employee.sudo().departure_reason_id,
                         self.env.ref('ar_hr.departure_reason_salary'))

    # ------------------------------------------------------------------ asked again (L-02)

    def _answer_with_leave(self):
        streak = self._open()
        action = streak.with_user(self.hr).action_leave()
        wizard = Form(self.env[action['res_model']].with_user(self.hr)
                      .with_context(action['context']))
        wizard.leave_type_id = self.env.ref('ar_leave.leave_type_unpaid')
        wizard.unpaid_reason = 'personal'
        wizard.save().action_confirm()
        return streak

    def test_a_refused_leave_asks_again(self):
        """Review (L-02): answered "Leave", the run stayed answered when HR refused
        the leave -- no task, no departure prompt, however long the person stayed away."""
        self._days('absent', 'absent', 'absent')
        streak = self._answer_with_leave()
        self.Streak._retail_sync(employee_ids=self.employee.ids)
        self.assertEqual(streak.state, 'leave', "a leave still waiting is not asked twice")

        streak.leave_id.action_refuse()
        self.Streak._retail_sync(employee_ids=self.employee.ids)
        self.assertEqual(streak.state, 'open')
        self.assertEqual(self._task_count(self.hr), 1)
        self.assertEqual(streak.with_user(self.hr).action_left_the_job()['res_model'],
                         'retail.departure')

    def test_a_run_that_goes_on_past_its_leave_asks_again(self):
        self._days('absent', 'absent', 'absent')
        streak = self._answer_with_leave()
        self._days('absent', 'absent', start=10)
        self.assertEqual((streak.state, streak.date_to, streak.day_count),
                         ('open', date(2026, 9, 11), 5))

    def test_a_refused_errand_asks_again(self):
        self._days('absent', 'absent', 'absent')
        streak = self._open()
        action = streak.with_user(self.hr).action_errand()
        wizard = Form(self.env[action['res_model']].with_user(self.hr)
                      .with_context(action['context']))
        wizard.reason = "Stocktaking at the warehouse"
        wizard.save().action_confirm()
        self.assertEqual(streak.state, 'mission')

        reviews = self.env['retail.absence.review'].search(
            [('employee_id', '=', self.employee.id)])
        reviews.with_user(self.hr).write({'refusal_reason': "Not on the stocktaking rota"})
        reviews.with_user(self.hr).action_refuse()
        # These days have no roster to be judged on again, as a rostered person's would be.
        reviews.day_id.sudo().write({'state': 'absent'})
        self.Streak._retail_sync(employee_ids=self.employee.ids)
        self.assertEqual(streak.state, 'open')
