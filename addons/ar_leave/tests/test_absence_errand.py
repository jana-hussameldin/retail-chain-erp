"""An absence classified as an official errand is approved by HR itself, a branch's or head
office's, and the errand is recorded at once: nothing deducted. Until then an errand waited for the general manager (head office) or
the operations manager (branches); one still waiting for them may be approved
by them, or by HR."""
from datetime import date

from lxml import etree

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from .common import RetailLeaveCase


@tagged('post_install', '-at_install')
class TestAbsenceErrand(RetailLeaveCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Errand Branch", parent_id=root.id)
        self.office = self._department(
            "Errand Office", parent_id=self.env.ref('hr.dep_administration').id)
        self.cashier = self._employee("Errand Cashier", department_id=self.branch.id)
        self.clerk = self._employee("Errand Clerk", department_id=self.office.id)
        for employee in self.cashier | self.clerk:
            employee.sudo().hire_date = date(2020, 1, 1)
        self.hr = self._user('hr.group_hr_user', 'errand.hr')
        self.ops = self._user('ar_hr.group_operations_manager', 'errand.ops')
        self.gm = self._user('ar_hr.group_ceo', 'errand.gm')
        self.Day = self.env['retail.attendance.day'].sudo()
        self.Review = self.env['retail.absence.review']

    def _user(self, group, login):
        return self.env['res.users'].create({
            'name': login, 'login': login,
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id, self.env.ref(group).id])]})

    def _absent(self, employee, day):
        record = self.Day.create({'employee_id': employee.id, 'date': day,
                                  'state': 'absent', 'deduction_days': 1.5})
        self.Review._retail_sync(employee_ids=employee.ids)
        return self.Review.search([('day_id', '=', record.id)])

    def _hr_approves(self, review, reason="Sent to the supplier in Obour"):
        review.with_user(self.hr).write({'classification': 'mission', 'reason': reason})
        review.with_user(self.hr).action_approve()

    def _waiting(self, review, role, reason="Sent to the supplier in Obour"):
        """An errand HR sent on for approval before it approved errands itself."""
        review.sudo().write({'classification': 'mission', 'reason': reason, 'state': 'errand',
                             'errand_approver_role': role, 'errand_requested_by': self.hr.id,
                             'errand_requested_on': fields.Datetime.now()})

    def _task_count(self, user):
        """This test's errands on the user's task: a copy of production has real ones too."""
        tasks = self.env['retail.task.board'].with_user(user)._retail_tasks()
        mine = [('employee_id', 'in', (self.cashier | self.clerk).ids)]
        return sum(self.env[task['model']].with_user(user).search_count(task['domain'] + mine)
                   for task in tasks if task and task['key'] == 'absence_errand')

    def test_an_errand_needs_a_reason(self):
        review = self._absent(self.cashier, date(2026, 9, 7))
        review.with_user(self.hr).write({'classification': 'mission'})
        with self.assertRaises(UserError):
            review.with_user(self.hr).action_approve()
        self.assertEqual(review.state, 'submitted')

    def test_hr_approves_a_branch_errand_and_it_is_recorded_at_once(self):
        review = self._absent(self.cashier, date(2026, 9, 8))

        self._hr_approves(review)

        self.assertEqual((review.state, review.outcome), ('approved', 'mission'))
        self.assertEqual(review.decided_by, self.hr)
        self.assertTrue(review.decided_on)
        self.assertFalse(review.errand_approver_role, "no operations manager step")
        self.assertEqual(review.mission_id.reason, "Sent to the supplier in Obour")
        self.assertEqual(review.day_id.state, 'mission')
        self.assertEqual(review.day_id.deduction_days, 0.0)
        self.assertEqual(self._task_count(self.ops), 0)

    def test_hr_approves_a_head_office_errand_the_same_way(self):
        review = self._absent(self.clerk, date(2026, 9, 9))

        self._hr_approves(review, reason="At the tax office")

        self.assertEqual(review.state, 'approved')
        self.assertEqual(review.day_id.state, 'mission')
        self.assertEqual(self._task_count(self.gm), 0, "no general manager step")

    def test_an_errand_already_waiting_is_its_approvers_or_hrs(self):
        review = self._absent(self.cashier, date(2026, 9, 10))
        self._waiting(review, 'operations')
        self.assertEqual(self._task_count(self.ops), 1)
        self.assertEqual(self._task_count(self.gm), 0)
        with self.assertRaises(UserError):
            review.with_user(self.gm).action_approve_errand()

        review.with_user(self.ops).action_approve_errand()

        self.assertEqual((review.state, review.outcome, review.decided_by),
                         ('approved', 'mission', self.ops))
        self.assertEqual(review.day_id.state, 'mission')
        self.assertEqual(self._task_count(self.ops), 0, "an approved errand leaves the task list")

        other = self._absent(self.clerk, date(2026, 9, 10))
        self._waiting(other, 'ceo')
        other.with_user(self.hr).action_approve()
        self.assertEqual((other.state, other.decided_by), ('approved', self.hr))

    def test_an_errand_waiting_is_refused_with_a_reason_and_the_absence_stands(self):
        review = self._absent(self.cashier, date(2026, 9, 11))
        self._waiting(review, 'operations')

        action = review.with_user(self.ops).action_open_errand_refusal()
        wizard = Form(self.env[action['res_model']].with_user(self.ops)
                      .with_context(action['context']))
        wizard.reason = "Nobody sent him"
        wizard.save().action_refuse()

        self.assertEqual(review.state, 'refused')
        self.assertEqual(review.refusal_reason, "Nobody sent him")
        self.assertEqual(review.decided_by, self.ops)
        self.assertEqual(review.day_id.state, 'absent')
        self.assertEqual(review.day_id.deduction_days, 1.5)

        other = self._absent(self.clerk, date(2026, 9, 11))
        self._waiting(other, 'ceo')
        other.with_user(self.hr).write({'refusal_reason': "He was at his desk"})
        other.with_user(self.hr).action_refuse()
        self.assertEqual((other.state, other.outcome), ('refused', 'unexcused'))

    def test_the_approver_opens_a_waiting_errand_from_the_task(self):
        """The form the task opens, read as the approver with every field it shows: a field the
        approver may not read takes the whole form down."""
        review = self._absent(self.cashier, date(2026, 9, 14))
        self._waiting(review, 'operations')
        action = self.env['retail.task.board'].with_user(self.ops).action_open_task(
            'absence_errand')
        self.assertIn(review, self.Review.with_user(self.ops).search(action['domain']))

        view = self.env.ref('ar_leave.view_absence_review_errand_form')
        arch = self.Review.with_user(self.ops).get_views([(view.id, 'form')])['views']['form']['arch']
        names = {node.get('name') for node in etree.fromstring(arch).iter('field')}
        spec = {name: {'fields': {'display_name': {}}} if self.Review._fields[name].relational
                else {} for name in names}
        values = review.with_user(self.ops).web_read(spec)[0]
        self.assertEqual(values['employee_id']['display_name'], "Errand Cashier")
        self.assertEqual(values['reason'], "Sent to the supplier in Obour")
        buttons = [node.get('name') for node in etree.fromstring(arch).iter('button')]
        self.assertEqual(buttons, ['action_approve_errand', 'action_open_errand_refusal'])

    def test_an_errand_whose_day_stopped_being_an_absence_is_not_recorded(self):
        """Leave approved or a late scan after the errand was classified: approving it would
        still have recorded a mission over a day that is no longer an absence."""
        review = self._absent(self.cashier, date(2026, 9, 15))
        self._waiting(review, 'operations')
        review.day_id.write({'state': 'leave', 'deduction_days': 0.0})
        missions = self.env['retail.attendance.mission'].sudo().search_count([])

        for user, action in ((self.ops, 'action_approve_errand'), (self.hr, 'action_approve')):
            with self.subTest(user=user.login), self.assertRaises(UserError):
                getattr(review.with_user(user), action)()
        self.assertEqual(review.state, 'errand')
        self.assertEqual(
            self.env['retail.attendance.mission'].sudo().search_count([]), missions)

        self.Review._retail_sync(employee_ids=self.cashier.ids)
        self.assertFalse(review.exists(), "the stale errand leaves the approver's queue")

    def test_an_errand_waiting_for_approval_holds_the_month_open(self):
        review = self._absent(self.cashier, date(2026, 9, 16))
        self._waiting(review, 'operations')
        close = self.env['retail.attendance.month.close'].sudo().new(
            {'date_from': date(2026, 9, 1), 'date_to': date(2026, 9, 30)})
        undecided = dict(close._retail_close_checks())
        self.assertGreaterEqual(undecided["Absences waiting for you"], 1)
