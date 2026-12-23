from datetime import date

from odoo.exceptions import AccessError, UserError
from odoo.service.model import get_public_method
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestExpenseApproval(TransactionCase):
    """The accounts manager and the General Manager approve a total. The tests that matter most
    are the ones proving they see no more."""

    def setUp(self):
        super().setUp()
        self.approver = self._user_in(
            'ar_expense_approval.group_expense_approver', 'expense.approver')
        self.gm = self._user_in(
            'ar_expense_approval.group_expense_approver_gm', 'expense.gm')
        self.requester = self._user_in('base.group_user', 'expense.requester')

    def _approve_both(self, request):
        request.with_user(self.approver).action_approve()
        request.with_user(self.gm).action_approve()
        return request

    def _user_in(self, group, login):
        return self.env['res.users'].create({
            'name': login, 'login': login,
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref(group).id])],
        })

    def _request(self, total=125000.0):
        return self.env['retail.expense.approval']._retail_raise_request(
            expense_type='payroll',
            description="Payroll 2026-08-01 to 2026-08-31",
            period_from=date(2026, 8, 1),
            period_to=date(2026, 8, 31),
            total_amount=total,
            source_model='retail.test.origin',
            source_id=1,
            requested_by=self.requester,
        )

    # ------------------------------------------------------------------ what it holds

    def test_it_opens_on_the_total_and_the_headline_rows(self):
        request = self._request()
        request._retail_set_headline_rows([
            {'name': 'Maadi', 'amount': 75000.0, 'note': '8 employees'},
            {'name': 'Faisal', 'amount': 50000.0},
        ])

        self.assertEqual(request.total_amount, 125000.0)
        self.assertEqual(len(request.line_ids), 2)
        self.assertEqual(sum(request.line_ids.mapped('amount')), 125000.0)

    def test_it_knows_nothing_about_what_the_rows_mean(self):
        """A row is a label and an amount. The moment it grew a department_id or a payslip count,
        the next kind of expense would have to fit a shape cut for payroll -- and this module would
        need payroll installed to describe its own data."""
        line = self.env['retail.expense.approval.line']
        for absent in ('department_id', 'employee_id', 'payslip_ids', 'employee_count'):
            self.assertNotIn(absent, line._fields,
                             "%s would tie this module to payroll" % absent)

    def test_headline_rows_are_replaced_not_accumulated(self):
        request = self._request()
        request._retail_set_headline_rows([{'name': 'Maadi', 'amount': 75000.0}])
        request._retail_set_headline_rows([{'name': 'Maadi', 'amount': 80000.0}])

        self.assertEqual(len(request.line_ids), 1,
                         "yesterday's answer beside today's, with nothing to separate them")
        self.assertEqual(request.line_ids.amount, 80000.0)

    def test_full_detail_is_hidden_when_the_source_offers_none(self):
        """The button asks the source by name. A source that has no detail simply does not answer,
        and the button is not shown rather than shown and broken."""
        request = self._request()

        self.assertFalse(request.detail_available)
        with self.assertRaises(UserError):
            request.action_view_detail()

    def test_a_decided_request_does_not_move_its_figures(self):
        request = self._approve_both(self._request())

        with self.assertRaises(UserError):
            request._retail_refresh_figures()
        self.assertEqual(request.total_amount, 125000.0,
                         "a signature belongs to the number it was given")

    def test_the_origin_is_recorded_but_not_reachable(self):
        """source_model/source_id let a caller find its own request again and stop it raising a
        second one. They are deliberately not a many2one: that would put the other model on this
        module's dependency line, which is the coupling being avoided."""
        request = self._request()

        self.assertEqual(request.source_model, 'retail.test.origin')
        self.assertEqual(request.source_id, 1)
        self.assertEqual(request._fields['source_model'].type, 'char')
        self.assertEqual(request._fields['source_id'].type, 'integer')

    def test_raising_twice_for_one_origin_returns_the_same_request(self):
        first = self._request()
        again = self._request(total=999.0)

        self.assertEqual(again, first, "two requests would be two answers to one question")
        self.assertEqual(again.total_amount, 125000.0)

    def test_once_decided_the_same_origin_raises_a_new_request(self):
        """A month reopened and closed again after Finance decided: the decided request keeps
        the figure that was signed, and the new figure is a request of its own."""
        first = self._approve_both(self._request())
        again = self._request(total=130000.0)

        self.assertNotEqual(again, first)
        self.assertEqual(again.state, 'to_approve')
        self.assertEqual(again.total_amount, 130000.0)
        self.assertEqual(first.total_amount, 125000.0)
        self.assertEqual(self._request(total=1.0), again, "still one waiting at a time")

    def test_a_decided_requests_rows_are_not_rewritten(self):
        request = self._request()
        request._retail_set_headline_rows([{'name': 'Maadi', 'amount': 125000.0}])
        self._approve_both(request)
        with self.assertRaises(UserError):
            request._retail_set_headline_rows([{'name': 'Maadi', 'amount': 1.0}])
        self.assertEqual(request.line_ids.amount, 125000.0)

    def test_the_app_opens_its_list_directly(self):
        root = self.env.ref('ar_expense_approval.menu_expense_approval_root')
        self.assertEqual(root.action, self.env.ref('ar_expense_approval.action_expense_approval'))
        self.assertFalse(self.env.ref('ar_expense_approval.menu_expense_approval').active)

    # ------------------------------------------------------------------ who decides

    def test_only_the_approver_decides(self):
        request = self._request()

        with self.assertRaises(UserError):
            request.with_user(self.requester).action_approve()
        with self.assertRaises(UserError):
            request.with_user(self.requester).action_refuse()
        self.assertEqual(request.state, 'to_approve')

        request.with_user(self.approver).action_approve()
        self.assertEqual(request.state, 'to_approve', "one signature of two")
        self.assertEqual(request.approved_finance_by, self.approver)
        self.assertIn("General Manager", request.waiting_on)
        with self.assertRaises(UserError):
            request.with_user(self.approver).action_approve()

        request.with_user(self.gm).action_approve()
        self.assertEqual(request.state, 'approved')
        self.assertEqual(request.approved_gm_by, self.gm)
        self.assertEqual(request.decided_by, self.gm)
        self.assertTrue(request.decided_on)

    def test_one_person_holding_both_roles_gives_one_signature(self):
        both = self.env['res.users'].create({
            'name': 'expense.both', 'login': 'expense.both',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('ar_expense_approval.group_expense_approver').id,
                                  self.env.ref('ar_expense_approval.group_expense_approver_gm').id])],
        })
        request = self._request()

        request.with_user(both).action_approve()
        self.assertEqual(request.state, 'to_approve', "one person, one signature")
        with self.assertRaises(UserError):
            request.with_user(both).action_approve()

        request.with_user(self.gm).action_approve()
        self.assertEqual(request.state, 'approved')
        self.assertEqual(request.approved_finance_by, both)
        self.assertEqual(request.approved_gm_by, self.gm)

    def test_the_general_manager_may_refuse_alone(self):
        request = self._request()
        request.with_user(self.approver).action_approve()
        request.with_user(self.gm).action_refuse()
        self.assertEqual(request.state, 'refused')
        self.assertEqual(request.decided_by, self.gm)

    def test_refusing_records_the_decision(self):
        request = self._request()
        request.with_user(self.approver).action_refuse()

        self.assertEqual(request.state, 'refused')
        self.assertEqual(request.decided_by, self.approver)

    def test_the_note_is_optional(self):
        """Two buttons and an optional note. Requiring a reason would make the note the channel
        the two departments talk through, and they talk directly."""
        request = self._request()
        self.assertFalse(request.note)

        request.with_user(self.approver).action_refuse()

        self.assertEqual(request.state, 'refused', "no note was needed to refuse")

    def test_a_decided_request_cannot_be_decided_again(self):
        request = self._approve_both(self._request())

        with self.assertRaises(UserError):
            request.with_user(self.approver).action_refuse()

    # ------------------------------------------------------------------ the requester is told

    def test_the_requester_is_told_the_answer_and_only_the_answer(self):
        """No amount and no reason forwarded. Finance may not have written a note at all, and
        making an optional field into the notification would be inventing a channel."""
        request = self._request()
        request.with_user(self.approver).action_refuse()

        activity = self.env['mail.activity'].search([
            ('res_model', '=', 'retail.expense.approval'),
            ('res_id', '=', request.id),
        ])
        self.assertTrue(activity)
        self.assertEqual(activity.user_id, self.requester)
        self.assertIn("refused", activity.summary.lower())
        self.assertNotIn("125000", activity.note or "")

    # ------------------------------------------------------------------ who may read it at all

    def test_a_plain_user_cannot_read_somebody_elses_request(self):
        """A month's total payroll is the company wage bill in one number. The ACL lets an
        internal user read the model so a requester can open their own from the notification;
        without a record rule alongside it that same ACL showed the figure to every cashier who
        found the menu. Model access and row access are two questions."""
        request = self._request()
        bystander = self._user_in('base.group_user', 'expense.bystander')

        self.assertFalse(
            request.with_user(bystander).search([('id', '=', request.id)]),
            "an internal user who did not raise it must not see the total")
        self.assertTrue(
            request.with_user(self.requester).search([('id', '=', request.id)]),
            "the person who raised it opens it from their own notification")
        self.assertTrue(
            request.with_user(self.approver).search([('id', '=', request.id)]),
            "the approver has to see everything waiting")

    def _request_with_branch_rows(self):
        request = self._request()
        request._retail_set_headline_rows([
            {'name': 'Maadi', 'amount': 75000.0},
            {'name': 'Faisal', 'amount': 50000.0},
        ])
        return request

    def test_nobody_but_the_requester_and_the_approvers_reads_the_rows(self):
        """The rows are the total split by branch: each one is a branch's wage bill. The request
        was scoped and its rows were not, so a search on the row model alone handed every branch's
        figure to any cashier who asked over RPC."""
        self._request_with_branch_rows()
        Line = self.env['retail.expense.approval.line']
        bystander = self._user_in('base.group_user', 'expense.bystander')

        self.assertFalse(Line.with_user(bystander).search_read([], ['name', 'amount']))
        self.assertEqual(Line.with_user(bystander).search_count([]), 0)

    def test_a_branch_manager_reads_no_row_either(self):
        """A branch manager may see nothing of another branch (house rule 10), and these rows put
        every branch's payroll side by side."""
        manager_group = self.env.ref('ar_hr.group_team_leader', raise_if_not_found=False)
        if not manager_group:
            self.skipTest("ar_hr is not installed, so there is no branch manager role")
        self._request_with_branch_rows()
        manager = self._user_in('ar_hr.group_team_leader', 'expense.branch.manager')

        self.assertFalse(
            self.env['retail.expense.approval.line'].with_user(manager).search_read(
                [], ['name', 'amount']))

    def test_the_requester_and_both_approvers_still_open_the_rows(self):
        """The same form the web client opens: the request with its rows in one read. Closing the
        hole must not close the screen on the people it is for."""
        request = self._request_with_branch_rows()
        spec = {'total_amount': {}, 'line_ids': {'fields': {'name': {}, 'amount': {}}}}

        for user in (self.requester, self.approver, self.gm):
            request.invalidate_recordset()
            values = request.with_user(user).web_read(spec)[0]
            self.assertEqual(
                sorted(row['amount'] for row in values['line_ids']), [50000.0, 75000.0],
                "%s opens the request with its rows" % user.login)

    # ------------------------------------------------------------------ the module stands alone

    def test_this_module_depends_on_nothing_of_ours(self):
        """A dependency here would be a door into the system that produced the figure."""
        manifest = self.env['ir.module.module'].sudo().search(
            [('name', '=', 'ar_expense_approval')], limit=1)
        depends = set(manifest.dependencies_id.mapped('name'))
        ours = {d for d in depends if d.startswith('retail')}
        self.assertFalse(ours, "expense approval must not depend on any module of ours: %s" % ours)

    # ------------------------------------------------------------------ only the buttons decide

    def test_raising_and_rewriting_a_request_cannot_be_called_from_a_client(self):
        """Both create under sudo, so from a client they would put any amount, in anybody's name,
        in front of both approvers."""
        model = self.env['retail.expense.approval'].with_user(self.requester)
        for name in ('raise_request', 'set_headline_rows', 'action_refresh_figures'):
            self.assertFalse(hasattr(model, name), "%s is still public" % name)
        for name in ('_retail_raise_request', '_retail_set_headline_rows',
                     '_retail_refresh_figures'):
            with self.assertRaises(AccessError):
                get_public_method(model, name)

    def test_an_approver_cannot_write_the_signatures_or_the_state_himself(self):
        request = self._request()

        for vals in ({'approved_gm_by': self.gm.id, 'approved_finance_by': self.approver.id,
                      'state': 'approved'},
                     {'state': 'approved'},
                     {'approved_gm_by': self.gm.id}):
            with self.assertRaises(UserError):
                request.with_user(self.approver).write(vals)
        self.assertEqual(request.state, 'to_approve')
        self.assertFalse(request.approved_gm_by | request.approved_finance_by)

    def test_an_approved_total_cannot_be_rewritten(self):
        request = self._approve_both(self._request())

        for user in (self.approver, self.gm):
            with self.assertRaises(UserError):
                request.with_user(user).write({'total_amount': 1.0})
        self.assertEqual(request.total_amount, 125000.0)

    def test_the_buttons_still_sign_and_decide(self):
        request = self._approve_both(self._request())

        self.assertEqual(request.state, 'approved')
        self.assertEqual(request.approved_finance_by, self.approver)
        self.assertEqual(request.approved_gm_by, self.gm)
        self.assertEqual(request.decided_by, self.gm)

    def test_the_note_is_fixed_once_decided(self):
        """The note was readonly on the form only, so either approver could rewrite it over RPC
        after the decision. Before it, it is still written freely."""
        request = self._request()
        request.with_user(self.approver).write({'note': "Checked against the bank file."})
        self._approve_both(request)
        refused = self._request(total=99.0)
        refused.with_user(self.gm).action_refuse()

        for decided in (request, refused):
            for user in (self.approver, self.gm):
                with self.assertRaises(UserError):
                    decided.with_user(user).write({'note': "Rewritten."})
        self.assertEqual(request.note, "Checked against the bank file.")
        self.assertFalse(refused.note)

    def test_a_role_held_through_an_umbrella_group_counts_as_filled(self):
        """The roles reach people through implied groups (the finance manager's, the CEO's), and
        group_ids holds only the ones given directly, so somebody holding neither role was told
        nobody held it."""
        roles = (self.env.ref('ar_expense_approval.group_expense_approver')
                 | self.env.ref('ar_expense_approval.group_expense_approver_gm'))
        roles.write({'user_ids': [(5, 0, 0)]})
        umbrella = self.env['res.groups'].create(
            {'name': "Test umbrella", 'implied_ids': [(4, roles[0].id)]})
        self.env['res.users'].create({
            'name': 'expense.umbrella', 'login': 'expense.umbrella',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id, umbrella.id])],
        })
        request = self._request()

        with self.assertRaisesRegex(UserError, "hold neither role"):
            request.with_user(self.requester).action_approve()
