"""HR's decision on the attendance day for the choices that are leave, the absence review it
settles, and HR approving any absence and any leave itself, a branch's included."""
import base64
from datetime import date, timedelta

from lxml import etree

from odoo.exceptions import UserError, ValidationError
from odoo.tests import Form, tagged
from odoo.tools.safe_eval import safe_eval

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase
from odoo.addons.ar_attendance.tests.test_absence import AbsenceSetup


@tagged('post_install', '-at_install')
class TestHrDayDecisionLeave(AbsenceSetup, RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.branch.parent_id = self.env.ref('ar_hr.branches_department')
        self.employee.sudo().hire_date = '2020-01-01'
        self.hr = self._user_in('hr.group_hr_user', 'leave.decision.hr')
        self.Review = self.env['retail.absence.review']
        self.Leave = self.env['hr.leave'].sudo()

    def _absent(self):
        self._roster()
        self._evaluate()
        record = self._day()
        self.assertEqual(record.state, 'absent')
        return record

    def _review(self, record):
        return self.Review.sudo().search([('day_id', '=', record.id)])

    def _balance(self):
        return self.employee._retail_annual_balance_on(date(2026, 8, 6))

    def _decide(self, record, choice, reason="The branch manager told HR", **context):
        return record.with_user(self.hr).with_context(**context)._retail_set_hr_decision(
            choice, reason)

    def _decision_leave(self, record):
        return self.Leave.search([('retail_day_decision_id', '=', record.id)])

    # ------------------------------------------------------------------ on the review

    def test_with_permission_is_one_day_from_pay_even_with_a_balance(self):
        """annual leave is HR's choice for the
        balance."""
        record = self._absent()
        before = self._balance()
        self.assertGreaterEqual(before, 1.0)

        self._decide(record, 'excused')

        self.assertEqual((record.state, record.deduction_days), ('absent', 1.0))
        self.assertEqual(record._retail_disciplinary_days(), 0.0)
        self.assertEqual(self._review(record).outcome, 'salary_day')
        self.assertEqual(self._balance(), before)
        self.assertIn("absent with permission, one day deducted", record.explanation)

    def test_casual_leave_takes_the_day_from_the_balance_and_back(self):
        record = self._absent()
        review = self._review(record)
        self.assertEqual(review.state, 'submitted')
        before = self._balance()

        self._decide(record, 'casual')

        self.assertEqual((record.state, record.deduction_days), ('leave', 0.0))
        self.assertEqual((review.state, review.outcome, review.classification),
                         ('approved', 'balance', 'casual'))
        self.assertTrue(review.by_day_decision)
        self.assertEqual(review.decided_by, self.hr)
        self.assertEqual(self._balance(), before - 1.0)
        self.assertEqual(record.hr_system_result, "Absent, 1.5 day(s) deducted")
        self.assertIn("one day taken from the annual leave balance", record.explanation)
        self._evaluate()
        self.assertEqual(record.state, 'leave')
        self.assertEqual(self._balance(), before - 1.0, "not taken twice")

        record.with_user(self.hr).action_hr_decision_revert()

        self.assertEqual((record.state, record.deduction_days), ('absent', 1.5))
        self.assertEqual(review.state, 'submitted', "the absence waits to be classified again")
        self.assertFalse(review.by_day_decision)
        self.assertFalse(review.outcome)
        self.assertEqual(self._balance(), before)

    def test_with_permission_and_no_balance_is_one_day_without_the_penalty(self):
        self.employee.sudo().hire_date = '2026-05-01'     # three months: nothing due yet
        record = self._absent()

        self._decide(record, 'excused')

        self.assertEqual((record.state, record.deduction_days), ('absent', 1.0))
        self.assertEqual(record._retail_disciplinary_days(), 0.0)
        self.assertEqual(self._review(record).outcome, 'salary_day')

    def test_casual_leave_is_seven_days_a_leave_year(self):
        Day = self.env['retail.attendance.day'].sudo()
        for n in range(7):
            earlier = Day.create({'employee_id': self.employee.id,
                                  'date': date(2026, 3, 2) + timedelta(days=n), 'state': 'leave'})
            self.Review.sudo().create({'day_id': earlier.id, 'classification': 'casual',
                                       'state': 'approved', 'outcome': 'balance'})
        record = self._absent()

        note = record._retail_hr_decision_note('casual')
        self._decide(record, 'casual')

        self.assertIn("seven casual days", note)
        self.assertEqual((record.state, record.deduction_days), ('absent', 1.0))
        self.assertEqual(self._review(record).outcome, 'salary_day')

    def test_absent_without_permission_settles_the_review_and_only_the_day_reopens_it(self):
        record = self._absent()
        review = self._review(record)

        self._decide(record, 'unexcused')

        self.assertEqual((review.state, review.outcome, review.classification),
                         ('approved', 'unexcused', 'unexcused'))
        review.with_user(self.hr).write({'refusal_reason': "Changed our mind"})
        for action in ('action_refuse', 'action_reset', 'action_approve'):
            with self.subTest(action=action), self.assertRaises(UserError):
                getattr(review.with_user(self.hr), action)()
        self.assertEqual(review.state, 'approved')

    def test_an_errand_settles_the_review_with_the_errand_it_recorded(self):
        record = self._absent()
        review = self._review(record)

        self._decide(record, 'mission', reason="At the tax office")

        mission = record.mission_id
        self.assertEqual(mission.hr_decision_day_id, record)
        self.assertEqual((review.state, review.outcome, review.mission_id),
                         ('approved', 'mission', mission))

        record.with_user(self.hr).action_hr_decision_revert()

        self.assertEqual(mission.state, 'cancelled')
        self.assertEqual(review.state, 'submitted')
        self.assertFalse(review.mission_id)

    def test_a_day_decided_present_drops_the_waiting_review(self):
        record = self._absent()
        self.assertTrue(self._review(record))

        self._decide(record, 'present')
        self.assertFalse(self._review(record), "nothing left to classify on a day worked")

        record.with_user(self.hr).action_hr_decision_revert()
        self.assertEqual(self._review(record).state, 'submitted')

    def test_a_review_approved_before_takes_nothing_while_the_day_is_decided_otherwise(self):
        record = self._absent()
        review = self._review(record)
        # Casual: the day from the balance.
        review.with_user(self.hr).write({'classification': 'casual', 'reason': "Ill"})
        review.with_user(self.hr).action_approve()
        before = self._balance()
        self.assertEqual(record.state, 'leave')

        self._decide(record, 'sick', retail_decision_certificate=(
            'certificate.pdf', base64.b64encode(b"certificate")))

        self.assertEqual(record.state, 'leave')
        self.assertEqual(review.state, 'approved', "left as it was decided")
        self.assertEqual(self._balance(), before + 1.0,
                         "a sick day takes nothing from the annual balance")
        record.with_user(self.hr).action_hr_decision_revert()
        self.assertEqual(self._balance(), before)

    # ------------------------------------------------------------------ as a leave request

    def test_annual_leave_is_an_annual_leave_request_from_the_balance(self):
        record = self._absent()
        before = self._balance()

        self._decide(record, 'annual')

        leave = self._decision_leave(record)
        self.assertEqual(leave.holiday_status_id, self.env.ref('ar_leave.leave_type_annual'))
        self.assertEqual((leave.state, leave.number_of_days), ('validate', 1.0))
        self.assertEqual((record.state, record.deduction_days), ('leave', 0.0))
        self.assertEqual(record.hr_system_result, "Absent, 1.5 day(s) deducted",
                         "the system reads past the leave the decision recorded")
        self.assertEqual(self._balance(), before - 1.0)
        self.assertEqual(record.ladder_step, "Annual leave, by HR: nothing deducted")
        self.assertFalse(self._review(record), "a day on leave has no absence to classify")
        with self.assertRaises(UserError):
            leave.with_user(self.hr).action_refuse()

        record.with_user(self.hr).action_hr_decision_revert()

        self.assertEqual(leave.state, 'cancel')
        self.assertEqual((record.state, record.deduction_days), ('absent', 1.5))
        self.assertEqual(self._balance(), before)

    def test_annual_leave_needs_a_day_in_the_balance(self):
        self.employee.sudo().hire_date = '2026-05-01'
        record = self._absent()
        self.assertIn("No day of annual leave left", record._retail_hr_decision_note('annual'))
        with self.assertRaises(ValidationError):
            self._decide(record, 'annual')
        self.assertFalse(record.hr_decision)
        self.assertEqual(record.state, 'absent')

    def test_a_rostered_friday_counts_its_one_day(self):
        """The branches' calendars have Friday off while their people are rostered on it."""
        self.day = '2026-08-07'                         # a Friday
        self.policy.rest_dayofweek = '0'
        record = self._absent()
        before = self._balance()

        self._decide(record, 'annual')

        self.assertEqual(self._decision_leave(record).number_of_days, 1.0)
        self.assertEqual(self._balance(), before - 1.0)

    def test_sick_leave_is_recorded_with_or_without_its_certificate(self):
        """the managers tell HR, and the certificate may come later or never:
        it is attached when HR has it, and the decision is never held for it."""
        record = self._absent()

        self._decide(record, 'sick', reason="The branch called: in hospital")

        leave = self._decision_leave(record)
        self.assertEqual(leave.holiday_status_id, self.env.ref('ar_leave.leave_type_sick'))
        self.assertEqual(leave.state, 'validate')
        self.assertFalse(leave.supported_attachment_ids)
        self.assertEqual((record.state, record.deduction_days), ('leave', 0.0))
        record.with_user(self.hr).action_hr_decision_revert()
        self.assertEqual(leave.state, 'cancel')

        action = record.with_user(self.hr).with_context(
            retail_decision='sick').action_open_hr_decision()
        form = Form(self.env[action['res_model']].with_user(self.hr).with_context(
            **action['context']))
        form.reason = "In hospital, the certificate came"
        form.certificate = base64.b64encode(b"certificate")
        form.save().action_save()

        leave = self._decision_leave(record).filtered(lambda l: l.state == 'validate')
        self.assertTrue(leave.supported_attachment_ids)
        self.assertEqual(record.state, 'leave')

    def _holiday_balance(self, days):
        self.env['retail.leave.adjustment'].sudo().create({
            'employee_id': self.employee.id, 'balance_type': 'holiday', 'method': 'add',
            'days': days, 'date': date(2026, 8, 1), 'reason': "Worked an official holiday"})

    def test_a_day_off_for_an_official_holiday_is_from_its_balance(self):
        record = self._absent()
        available = self.employee._retail_holiday_available(2026)
        if available:
            self._holiday_balance(-available)
        with self.assertRaises(ValidationError):
            self._decide(record, 'holiday')

        self._holiday_balance(1.0)
        self._decide(record, 'holiday')

        leave = self._decision_leave(record)
        self.assertEqual(leave.holiday_status_id,
                         self.env.ref('ar_leave.leave_type_holiday_compensation'))
        self.assertEqual(leave.state, 'validate')
        self.assertEqual((record.state, record.deduction_days), ('leave', 0.0))
        self.assertEqual(self.employee._retail_holiday_available(2026), 0.0)

    def test_a_rest_day(self):
        record = self._absent()
        self._decide(record, 'rest')
        self.assertEqual((record.state, record.deduction_days), ('rest', 0.0))
        self.assertFalse(self._review(record))

    def test_the_twelve_choices_in_hrs_order(self):
        self.assertEqual(
            [key for key, _label in self.env['retail.attendance.day']._fields[
                'hr_decision'].selection],
            ['present', 'forgotten', 'excused', 'unexcused', 'annual', 'sick', 'casual',
             'holiday', 'rest_compensation', 'rest', 'mission', 'deduction'])
        arch = self.env['retail.attendance.day'].with_user(self.hr).get_views(
            [(False, 'form')])['views']['form']['arch']
        buttons = etree.fromstring(arch).xpath(
            "//div[@name='hr_decision_choices']/button[@name='action_open_hr_decision']")
        self.assertEqual([safe_eval(button.get('context'))['retail_decision']
                          for button in buttons],
                         ['present', 'forgotten', 'excused', 'unexcused', 'annual', 'sick',
                          'casual', 'holiday', 'rest_compensation', 'rest', 'mission',
                          'deduction'])

    # ------------------------------------------------------------------ any absence

    def test_hr_classifies_and_approves_a_branch_absence(self):
        record = self._absent()
        review = self._review(record)
        as_hr = review.with_user(self.hr)
        self.assertTrue(as_hr.may_classify)

        as_hr.write({'classification': 'unexcused'})
        as_hr.action_approve()

        self.assertEqual((review.state, review.outcome, review.decided_by),
                         ('approved', 'unexcused', self.hr))

    def test_hr_approves_an_errand_itself(self):
        record = self._absent()
        review = self._review(record)
        review.with_user(self.hr).write({'classification': 'mission',
                                         'reason': "Sent to the supplier in Obour"})

        review.with_user(self.hr).action_approve()

        self.assertEqual((review.state, review.outcome), ('approved', 'mission'))
        self.assertEqual(review.mission_id.state, 'recorded')
        self.assertEqual(review.mission_id.recorded_by, self.hr)
        self.assertEqual((record.state, record.deduction_days), ('mission', 0.0))

    def test_an_absence_classified_as_annual_leave(self):
        record = self._absent()
        review = self._review(record)
        before = self._balance()
        review.with_user(self.hr).write({'classification': 'annual'})
        self.assertEqual(review.balance_note, "One day from the leave balance, nothing from pay.")

        review.with_user(self.hr).action_approve()

        self.assertEqual(review.outcome, 'balance')
        self.assertEqual(record.state, 'leave')
        self.assertEqual(self._balance(), before - 1.0)

    def test_an_absence_is_annual_leave_only_while_the_balance_lasts(self):
        self.employee.sudo().hire_date = '2026-05-01'
        record = self._absent()
        review = self._review(record)
        review.with_user(self.hr).write({'classification': 'annual'})
        self.assertEqual(review.balance_note,
                         "No balance left: it cannot be approved as annual leave.")
        with self.assertRaises(UserError):
            review.with_user(self.hr).action_approve()
        self.assertEqual(review.state, 'submitted')

    # ------------------------------------------------------------------ any leave

    def _future_monday(self, weeks=3):
        start = date.today() + timedelta(days=7 * weeks)
        return start + timedelta(days=(0 - start.weekday()) % 7)

    def test_hr_approves_a_branch_employees_leave(self):
        self.assertFalse(self.employee.leave_manager_id, "nobody in a branch decides a leave")
        annual = self.env.ref('ar_leave.leave_type_annual')
        start = self._future_monday()
        first = self.Leave.create({
            'employee_id': self.employee.id, 'holiday_status_id': annual.id,
            'request_date_from': start, 'request_date_to': start})
        self.assertEqual(first.state, 'confirm')

        tasks = self.env['retail.task.board'].with_user(self.hr)._retail_tasks()
        waiting = next(task for task in tasks if task and task['key'] == 'leave_hr')
        self.assertIn(first, self.env['hr.leave'].with_user(self.hr).search(waiting['domain']))
        as_hr = first.with_user(self.hr)
        self.assertTrue(as_hr.can_validate)
        as_hr.action_approve()
        self.assertEqual(first.state, 'validate')

    def test_hr_never_approves_its_own_leave(self):
        self.employee.sudo().user_id = self.hr
        start = self._future_monday()
        leave = self.Leave.create({
            'employee_id': self.employee.id,
            'holiday_status_id': self.env.ref('ar_leave.leave_type_annual').id,
            'request_date_from': start, 'request_date_to': start})
        self.assertFalse(leave.with_user(self.hr).can_validate)
        with self.assertRaises(UserError):
            leave.with_user(self.hr).action_approve()

    # ------------------------------------------------------------------ Odoo's own flows

    def test_a_public_holiday_over_a_decided_leave_goes_through(self):
        """Odoo weighs the leaves under a new public holiday again, as superuser: refused, the
        holiday could not be created at all."""
        record = self._absent()
        self._decide(record, 'annual')
        leave = self._decision_leave(record)

        holiday = self.env['resource.calendar.leaves'].create({
            'name': "Decision Holiday", 'company_id': self.employee.company_id.id,
            'date_from': '2026-08-05 00:00:00', 'date_to': '2026-08-05 23:59:59'})
        holiday.write({'name': "Decision Holiday, renamed"})
        holiday.unlink()

        self.assertEqual(record.hr_decision, 'annual')
        self.assertTrue(leave.exists())

    def test_a_departure_before_a_decided_day_cancels_its_leave(self):
        """Odoo's departure cancels the leaves after the last day, as superuser: refused, the
        departure failed whole."""
        record = self._absent()
        self._decide(record, 'annual')
        leave = self._decision_leave(record)

        self.env['hr.departure.wizard'].sudo().with_context(
            active_ids=self.employee.ids, employee_termination=True).create({
                'employee_ids': [(6, 0, self.employee.ids)],
                'departure_reason_id': self.env.ref('hr.departure_resigned').id,
                'departure_date': date(2026, 8, 4)}).action_register_departure()

        self.assertEqual(leave.state, 'cancel')

    def test_hr_still_cannot_cancel_a_decided_leave_from_the_leave(self):
        record = self._absent()
        self._decide(record, 'annual')
        leave = self._decision_leave(record)
        with self.assertRaises(UserError):
            leave.with_user(self.hr)._action_user_cancel("Changed my mind")
        self.assertEqual(leave.state, 'validate')

    def test_a_decided_day_outside_the_employment_goes_with_its_leave(self):
        """A departure recorded late takes the days after it out of the employment, and the
        rebuild drops them. A decided day went with its decision, but the leave the decision
        approved stayed approved, a day of the balance spent on a day that was no longer his."""
        record = self._absent()
        self._decide(record, 'annual')
        leave = self._decision_leave(record)
        before = self._balance()

        self.employee.sudo().departure_date = date(2026, 8, 4)
        self._evaluate()

        self.assertFalse(record.exists(), "outside the employment, the day goes")
        self.assertEqual(leave.state, 'cancel')
        self.assertEqual(self._balance(), before + 1.0)

    # ------------------------------------------------------------------ who decides a day

    def test_only_those_who_decide_hrs_work_decide_a_day(self):
        """The same rule as every other act of HR's own (res.users._retail_decides_hr_work):
        somebody who holds HR's group only to watch decides no day, approves no absence and
        confirms no full day; a team leader decides no day either."""
        watch = self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False)
        if not watch:
            self.skipTest("retail_dashboard is not installed")
        watcher = self._user_in('hr.group_hr_user', 'leave.decision.watch')
        watcher.group_ids = [(4, watch.id)]
        record = self._absent()
        review = self._review(record)
        review.sudo().write({'classification': 'unexcused', 'reason': "No word from him"})

        leader = self._user_in('ar_hr.group_team_leader', 'leave.decision.leader')
        with self.assertRaises(UserError) as caught:
            record.with_user(watcher)._retail_set_hr_decision('present', "Was there")
        self.assertIn("Only HR decides", str(caught.exception))
        with self.assertRaises(UserError):
            record.with_user(leader)._retail_set_hr_decision('present', "Was there")
        with self.assertRaises(UserError):
            review.with_user(watcher).action_approve()
        with self.assertRaises(UserError):
            record.with_user(watcher).action_confirm_full_day()
        self.assertFalse(record.hr_decision)
        self.assertEqual(review.state, 'submitted')

        self._decide(record, 'present')
        self.assertEqual(record.hr_decision, 'present')
        with self.assertRaises(UserError):
            record.with_user(watcher).action_hr_decision_revert()
        self.assertEqual(record.hr_decision, 'present')

    def test_taking_a_decision_back_restores_a_review_decided_before_it(self):
        """A refusal made the normal way, then a decision on the day over it, then the decision
        taken back: the refusal stands again, rather than the absence waiting to be classified
        as if nobody had decided it."""
        record = self._absent()
        review = self._review(record)
        review.with_user(self.hr).write({'classification': 'permission', 'reason': "Ill",
                                         'refusal_reason': "No word reached the branch"})
        review.with_user(self.hr).action_refuse()
        self.assertEqual((review.state, review.outcome), ('refused', 'unexcused'))

        self._decide(record, 'excused')
        self.assertTrue(review.by_day_decision)
        self.assertEqual(review.state, 'approved')

        record.with_user(self.hr).action_hr_decision_revert()

        self.assertEqual((review.state, review.outcome, review.classification),
                         ('refused', 'unexcused', 'permission'))
        self.assertEqual(review.refusal_reason, "No word reached the branch")
        self.assertEqual(review.decided_by, self.hr)
        self.assertFalse(review.by_day_decision)
        self.assertFalse(review.before_day_decision)
