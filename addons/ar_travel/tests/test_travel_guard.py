"""A travel request's approval and payment are reached through their buttons only.

Whoever asks for a trip has write on the request, and over RPC could write state='approved', or
raise an approved figure, and payroll carried it on the next payslip. A context key reopened a
paid request for anybody who set it. And management, who read every travel request, saw only their
own trips.
"""
from datetime import date

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged

from . import test_travel_request as base


@tagged('post_install', '-at_install')
class TestTravelGuard(TransactionCase):

    POLICY = base.TestTravelAllowance.POLICY
    RATE_DATE = base.TestTravelAllowance.RATE_DATE
    _build_own_rate_table = base.TestTravelAllowance._build_own_rate_table
    _department = base.TestTravelAllowance._department
    _employee = base.TestTravelAllowance._employee
    _user_in = base.TestTravelAllowance._user_in
    _ticket = base.TestTravelAllowance._ticket
    _branch_request = base.TestTravelAllowance._branch_request

    def setUp(self):
        super().setUp()
        self.branches_root = self.env.ref('ar_hr.branches_department')
        self.from_branch = self._department("Guard Travel Branch A")
        self.to_branch = self._department("Guard Travel Branch B")
        self.employee = self._employee(department_id=self.from_branch.id)
        # HR decides travel.
        self.approver = self._user_in('hr.group_hr_user', 'guard.travel.ops')
        self.hr_manager = self._user_in('hr.group_hr_manager', 'guard.travel.hr')
        self.requester = self._user_in('ar_hr.group_operations_manager', 'guard.travel.asks')
        self._build_own_rate_table()

    def _submitted(self, **values):
        request = self._branch_request(**values)
        request.with_user(self.requester).action_submit()
        self.assertEqual(request.state, 'submitted')
        return request

    def test_the_requester_cannot_write_its_request_approved(self):
        request = self._submitted()
        as_requester = request.with_user(self.requester)
        with self.assertRaises(UserError):
            as_requester.write({'state': 'approved'})
        with self.assertRaises(UserError):
            as_requester.write({'state': 'approved', 'approved_by': self.approver.id})
        with self.assertRaises(UserError):
            as_requester.write({'paid_by': self.requester.id})
        self.assertEqual(request.state, 'submitted')
        self.assertFalse(request.approved_by)

    def test_the_requester_cannot_create_one_already_approved(self):
        with self.assertRaises(UserError):
            self.env['retail.travel.allowance.request'].with_user(self.requester).create({
                'employee_id': self.employee.id, 'travel_type': 'branch',
                'from_department_id': self.from_branch.id,
                'to_department_id': self.to_branch.id,
                'date_from': date(2026, 9, 1), 'date_to': date(2026, 9, 1),
                'purpose': "Cover", 'transfer_allowance': 100.0,
                'branch_meal_allowance': 100.0, 'state': 'approved'})

    def test_an_approved_figure_cannot_be_raised_afterwards(self):
        request = self._submitted()
        request.with_user(self.approver).action_approve()
        for user in (self.requester, self.hr_manager):
            with self.assertRaises(UserError):
                request.with_user(user).write(
                    {'transfer_allowance': 5000.0, 'increase_reason': "More"})
            with self.assertRaises(UserError):
                request.with_user(user).write({'date_to': date(2026, 9, 30)})
        self.assertEqual(request.transfer_allowance, 100.0)
        # Sending it back is the way to change it, and it then needs approving again.
        request.with_user(self.approver).action_reset_to_draft()
        request.with_user(self.requester).write(
            {'transfer_allowance': 150.0, 'increase_reason': "Repeated move"})
        self.assertEqual(request.state, 'draft')

    def test_the_total_is_never_written_over_its_figures(self):
        """Payroll pays total_amount. Stored and computed, it took a direct write over RPC, before
        approval or after it, and kept it until a figure moved."""
        request = self._submitted()
        request.with_user(self.approver).action_approve()
        with self.assertRaises(UserError):
            request.with_user(self.requester).write({'total_amount': 5000.0})
        with self.assertRaises(UserError):
            self.env['retail.travel.allowance.request'].with_user(self.requester).create({
                'employee_id': self.employee.id, 'travel_type': 'branch',
                'from_department_id': self.from_branch.id,
                'to_department_id': self.to_branch.id,
                'date_from': date(2026, 9, 2), 'date_to': date(2026, 9, 2),
                'purpose': "Cover", 'total_amount': 5000.0})
        self.assertEqual(request.total_amount, 200.0)

    def _governorate_request(self, governorate):
        request = self.env['retail.travel.allowance.request'].create({
            'employee_id': self.employee.id, 'travel_type': 'governorate',
            'governorate_id': governorate.id,
            'date_from': date(2026, 9, 1), 'date_to': date(2026, 9, 1),
            'purpose': "Regional stocktake.",
        })
        request._apply_policy_defaults()
        request.attachment_ids = [(4, self._ticket().id)]
        return request

    def test_moving_a_submitted_trip_takes_the_new_governorates_tariff(self):
        Tariff = self.env['retail.governorate.tariff']
        far = Tariff.create({'name': "Guard Far", 'tariff': 200.0,
                             'effective_date': date(2024, 1, 1)})
        near = Tariff.create({'name': "Guard Near", 'tariff': 20.0,
                              'effective_date': date(2024, 1, 1)})
        unpriced = Tariff.create({'name': "Guard Unpriced", 'tariff': 50.0,
                                  'effective_date': date(2030, 1, 1)})
        request = self._governorate_request(far)
        request.with_user(self.requester).action_submit()

        # The approver corrects a submitted request before deciding it; the branch no longer may.
        request.with_user(self.approver).write({'governorate_id': near.id})
        self.assertEqual(request.governorate_tariff, 20.0)

        # A governorate HR has not priced yet is not approved on the old one's fare.
        request.with_user(self.approver).write({'governorate_id': unpriced.id})
        self.assertTrue(request.tariff_missing)
        with self.assertRaises(UserError):
            request.with_user(self.approver).action_approve()
        self.assertEqual(request.state, 'submitted')

    def test_a_second_request_for_the_same_days_is_refused(self):
        """Both were approved and paid. The owner: the second one is refused,
        and a second real trip goes on the first request."""
        first = self._submitted()
        second = self._branch_request()
        with self.assertRaisesRegex(UserError, first.name):
            second.with_user(self.requester).action_submit()
        self.assertEqual(second.state, 'draft')
        # Refused, the first no longer holds the days.
        first.sudo().write({'state': 'refused'})
        second.with_user(self.requester).action_submit()
        self.assertEqual(second.state, 'submitted')

    def test_the_buttons_still_run_for_the_requester_and_the_approver(self):
        request = self._submitted()
        self.assertEqual(request.submitted_by, self.requester)
        request.with_user(self.approver).action_approve()
        self.assertEqual(request.approved_by, self.approver)
        request.with_user(self.hr_manager).action_mark_paid()
        self.assertEqual(request.paid_by, self.hr_manager)

    def test_the_old_context_key_no_longer_reopens_a_paid_request(self):
        request = self._submitted()
        request.with_user(self.approver).action_approve()
        request.with_user(self.hr_manager).action_mark_paid()
        for user in (self.hr_manager, self.requester):
            with self.assertRaises(UserError):
                request.with_user(user).with_context(retail_reversing_payment=True).write(
                    {'state': 'approved', 'paid_by': False, 'paid_on': False})
        self.assertEqual(request.state, 'paid')
        # The button is still the way back, after its own checks.
        request.with_user(self.hr_manager).action_unpay()
        self.assertEqual(request.state, 'approved')

    def test_nobody_approves_their_own_trip_another_hr_officer_does(self):
        self.employee.user_id = self.approver
        other_hr = self._user_in('hr.group_hr_user', 'guard.travel.ops2')
        request = self._submitted()
        with self.assertRaises(UserError):
            request.with_user(self.approver).action_approve()
        with self.assertRaises(UserError):
            request.with_user(self.approver).action_refuse()
        self.assertEqual(request.state, 'submitted')
        request.with_user(other_hr).action_approve()
        self.assertEqual(request.state, 'approved')

    def test_hr_decides_and_pays(self):
        # HR decides travel too, and pays it.
        officer = self._user_in('hr.group_hr_user', 'guard.travel.officer')
        request = self._submitted()
        with self.assertRaises(UserError):
            request.with_user(self.requester).action_approve()
        request.with_user(officer).action_approve()
        request.with_user(officer).action_mark_paid()
        self.assertEqual(request.state, 'paid')
        request.with_user(officer).action_unpay()
        self.assertEqual(request.state, 'approved')

    def test_management_and_finance_read_every_request(self):
        request = self._submitted()
        Request = self.env['retail.travel.allowance.request']
        total = Request.search_count([])
        groups = ['ar_hr.group_ceo', 'ar_hr.group_executive_viewer',
                  'ar_hr.group_finance_manager']
        if self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False):
            groups.append('retail_dashboard.group_watch_only')
        for group in groups:
            reader = self._user_in(group, 'guard.travel.reader%s' % next(base._SERIAL))
            self.assertEqual(Request.with_user(reader).search_count([]), total, group)
            self.assertIn(request, Request.with_user(reader).search([]), group)
            with self.assertRaises(Exception):
                request.with_user(reader).write({'purpose': "Changed"})

    def test_the_requester_cannot_undo_a_decision(self):
        """Back to draft wipes the decision, so only whoever may decide, or HR, sends a decided
        request back; the branch still takes back its own submitted one."""
        officer = self._user_in('hr.group_hr_user', 'guard.travel.reset.hr')
        approved = self._submitted()
        approved.with_user(self.approver).action_approve()
        # Other days: one person's requests may not cover the same day twice.
        refused = self._submitted(date_from=date(2026, 9, 2), date_to=date(2026, 9, 2))
        refused.refusal_reason = "Covered by the branch."
        refused.with_user(self.approver).action_refuse()
        for request, state in ((approved, 'approved'), (refused, 'refused')):
            with self.assertRaises(UserError):
                request.with_user(self.requester).action_reset_to_draft()
            self.assertEqual(request.state, state)
        approved.with_user(self.approver).action_reset_to_draft()
        self.assertEqual(approved.state, 'draft')
        self.assertFalse(approved.approved_by)
        refused.with_user(officer).action_reset_to_draft()
        self.assertEqual(refused.state, 'draft')

        submitted = self._submitted(date_from=date(2026, 9, 3),
                                              date_to=date(2026, 9, 3))
        submitted.with_user(self.requester).action_reset_to_draft()
        self.assertEqual(submitted.state, 'draft')

    def test_a_refusal_dialog_is_read_only_by_whoever_opened_it(self):
        request = self._submitted()
        Refusal = self.env['retail.travel.refusal']
        refusal = Refusal.with_user(self.approver).create(
            {'request_ids': request.ids, 'reason': "Not this month."})
        gm = self._user_in('ar_hr.group_ceo', 'guard.travel.refusal.gm')
        other_ops = self._user_in('hr.group_hr_user', 'guard.travel.refusal.ops')
        for user in (gm, other_ops):
            self.assertFalse(Refusal.with_user(user).search([('id', '=', refusal.id)]))
            with self.assertRaises(AccessError):
                refusal.with_user(user).read(['reason'])
            with self.assertRaises(AccessError):
                refusal.with_user(user).write({'reason': "Changed"})
        with self.assertRaises(AccessError):
            Refusal.with_user(self._user_in('ar_hr.group_team_leader', 'guard.travel.tl')).create(
                {'request_ids': request.ids, 'reason': "No."})
        refusal.with_user(self.approver).action_refuse()
        self.assertEqual(request.state, 'refused')
        self.assertEqual(request.refusal_reason, "Not this month.")

    def test_the_requester_cannot_change_a_request_under_review(self):
        """The approver had 150 open while the branch wrote 5,000 over it, and Approve signed the
        stored figure he never saw. Under review the figures are the
        approver's and HR's to correct; the branch takes its request back to draft."""
        request = self._submitted()
        as_requester = request.with_user(self.requester)
        self.assertFalse(as_requester.figures_editable)
        with self.assertRaises(UserError):
            as_requester.write({'transfer_allowance': 5000.0, 'increase_reason': "More"})
        with self.assertRaises(UserError):
            as_requester.write({'date_to': date(2026, 9, 30)})
        with self.assertRaises(UserError):
            as_requester.write({'employee_id': self._employee(
                department_id=self.from_branch.id).id})
        self.assertEqual(request.transfer_allowance, 100.0)
        # What the branch may still change is not a figure.
        as_requester.write({'purpose': "Covering the till, both shifts."})

        # The approver corrects what he is about to sign, and HR may too.
        self.assertTrue(request.with_user(self.approver).figures_editable)
        request.with_user(self.approver).write(
            {'transfer_allowance': 120.0, 'increase_reason': "Two moves"})
        request.with_user(self.hr_manager).write({'transfer_allowance': 130.0})
        self.assertEqual(request.transfer_allowance, 130.0)

        # The branch's way to change it: back to draft, change, submit again.
        as_requester.action_reset_to_draft()
        self.assertTrue(as_requester.figures_editable)
        as_requester.write({'transfer_allowance': 150.0})
        as_requester.action_submit()
        self.assertEqual(request.state, 'submitted')
        self.assertEqual(request.transfer_allowance, 150.0)

    def test_the_watch_only_owner_neither_decides_nor_is_asked(self):
        """The owner holds the CEO group to read what the General Manager reads; he approves
        nothing and is asked nothing. Travel let him decide every trip that
        went above the Operations Manager, and queued them for him."""
        watch = self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False)
        if not watch:
            self.skipTest("retail_dashboard is not installed, so nobody is watch-only")
        owner = self._user_in('ar_hr.group_ceo', 'guard.travel.owner')
        owner.group_ids = [(4, watch.id)]
        gm = self._user_in('ar_hr.group_ceo', 'guard.travel.gm.watch')
        request = self._submitted()

        with self.assertRaises(UserError):
            request.with_user(owner).action_approve()
        with self.assertRaises(UserError):
            request.with_user(owner).action_refuse()
        self.assertEqual(request.state, 'submitted')
        board = self.env['retail.task.board']
        keys = [task['key'] for task in board.with_user(owner)._retail_tasks() if task]
        self.assertNotIn('travel', keys)

        # Nor the General Manager: HR decides travel.
        keys = [task['key'] for task in board.with_user(gm)._retail_tasks() if task]
        self.assertNotIn('travel', keys)
        with self.assertRaises(UserError):
            request.with_user(gm).action_approve()
        keys = [task['key'] for task in board.with_user(self.approver)._retail_tasks()
                if task]
        self.assertIn('travel', keys)
        request.with_user(self.approver).action_approve()
        self.assertEqual(request.state, 'approved')

    def test_the_governorate_fare_is_the_tariff_tables_not_typed(self):
        """The fare and factor are readonly on the form only. Typed over RPC on a submitted
        request, a 1000 fare made a 6000 allowance read "As approved" with no reason asked
. They come from the tariff table, and Approve reads it again."""
        Tariff = self.env['retail.governorate.tariff']
        giza = Tariff.create({'name': "Guard Giza", 'tariff': 20.0,
                              'effective_date': date(2024, 1, 1)})
        request = self._governorate_request(giza)
        request.with_user(self.requester).action_submit()
        officer = self._user_in('hr.group_hr_user', 'guard.travel.fare.hr')

        request.with_user(officer).write({'governorate_tariff': 1000.0,
                                          'governorate_factor': 3.0})
        self.assertEqual(request.governorate_tariff, 20.0)
        self.assertEqual(request.governorate_factor, 2.0)
        self.assertFalse(request.above_policy)

        # Whatever is stored, Approve signs the fare the table holds on the trip's first day.
        request.sudo().write({'governorate_tariff': 1000.0, 'governorate_factor': 3.0})
        request.with_user(self.approver).action_approve()
        self.assertEqual(request.state, 'approved')
        self.assertEqual(request.governorate_tariff, 20.0)
        self.assertEqual(request.governorate_factor, 2.0)

    def test_the_requester_cannot_empty_a_paid_requests_reference(self):
        """The reference is what stops HR reversing a real hand payment. Emptied by the branch,
        Reverse Payment went through and payroll paid it again."""
        request = self._submitted()
        request.with_user(self.approver).action_approve()
        request.with_user(self.hr_manager).action_mark_paid()
        request.with_user(self.hr_manager).write({'payment_reference': 'BANK-123'})
        as_requester = request.with_user(self.requester)

        for empty in (False, '', '  '):
            with self.assertRaises(UserError):
                as_requester.write({'payment_reference': empty})
        self.assertEqual(request.payment_reference, 'BANK-123')
        with self.assertRaises(UserError):
            request.with_user(self.hr_manager).action_unpay()

        # A typo is still corrected, and HR may still clear it.
        as_requester.write({'payment_reference': 'BANK-124'})
        self.assertEqual(request.payment_reference, 'BANK-124')
        request.with_user(self.hr_manager).write({'payment_reference': False})
        self.assertFalse(request.payment_reference)
