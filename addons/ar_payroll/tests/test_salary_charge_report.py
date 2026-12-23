"""The monthly deductions and advances report: what it counts, what it leaves out, and who sees it."""
from datetime import date
from itertools import count

from odoo.exceptions import ValidationError
from odoo.tests import HttpCase, TransactionCase, tagged

_SERIAL = count(1)
AUGUST = {'date_from': date(2026, 8, 1), 'date_to': date(2026, 8, 31)}


class ChargeReportFixtures:
    """Two branches, a section inside one of them, and a person in each.

    Every report here is limited to these people or these branches. The database this runs against
    may hold real charges for the same weeks, and an unfiltered report would add them to the
    figures being asserted.
    """

    def _department(self, name, parent=None):
        return self.env['hr.department'].create({
            'name': name, 'parent_id': (parent or self.env.ref('ar_hr.branches_department')).id})

    def _employee(self, department, wage=10000.0):
        n = next(_SERIAL)
        employee = self.env['hr.employee'].create({
            'name': "Reported %s" % n, 'department_id': department.id,
            'private_phone': '01012345678', 'identification_id': '29801029%06d' % (900000 + n),
        })
        employee.sudo().write({
            'wage': wage, 'contract_date_start': date(2024, 1, 1),
            'struct_id': self.env.ref('ar_payroll.structure_retail').id})
        return employee

    def _user_in(self, group, login):
        return self.env['res.users'].create({
            'name': login, 'login': "%s.%s" % (login, next(_SERIAL)), 'password': 'reportpass1',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id, self.env.ref(group).id])]})

    def _charge(self, employee, amount, state='approved', kind='deduction', day=date(2026, 8, 10),
                reason="Till short at closing."):
        return self.env['retail.salary.charge'].create({
            'employee_id': employee.id, 'charge_type': kind, 'amount': amount, 'date': day,
            'reason_type': 'advance' if kind == 'advance' else 'cashier_shortage',
            'reason': reason, 'state': state})

    def _report(self, **values):
        return self.env['retail.salary.charge.report'].create({**AUGUST, **values})

    def _build(self):
        self.branch = self._department("Report Branch")
        self.section = self._department("Report Tills", self.branch)
        self.other = self._department("Report Other Branch")
        self.alice = self._employee(self.section)      # sits in a section, not on the branch row
        self.bob = self._employee(self.branch)
        self.carol = self._employee(self.other)
        self.branch_ids = [(6, 0, [self.branch.id])]


@tagged('post_install', '-at_install')
class TestSalaryChargeReport(ChargeReportFixtures, TransactionCase):

    def setUp(self):
        super().setUp()
        self._build()

    # ------------------------------------------------------------------ what is counted

    def test_the_totals_count_what_a_payslip_counts_and_nothing_else(self):
        """approved and posted are in; a draft, a charge waiting for signatures and a refusal are
        not, because a total that includes money nobody agreed to take gets somebody's pay wrong."""
        self._charge(self.alice, 100.0)
        self._charge(self.bob, 300.0, state='posted', kind='advance')
        self._charge(self.alice, 999.0, state='draft')
        self._charge(self.alice, 888.0, state='to_approve', kind='advance')
        self._charge(self.alice, 777.0, state='refused')

        sheet = self._report(department_ids=self.branch_ids)._report_values()

        self.assertEqual(sheet['deduction'], 100.0)
        self.assertEqual(sheet['advance'], 300.0)
        self.assertEqual(sheet['total'], 400.0)
        self.assertEqual(sheet['carried'], 300.0, "the posted advance is already in a payslip")
        self.assertEqual(sheet['to_carry'], 100.0, "the approved deduction is still to go in")
        self.assertEqual(len(sheet['pending']), 2)
        self.assertEqual(sheet['refused'], 1)

    def test_a_person_with_several_charges_is_one_line_with_every_reason(self):
        self._charge(self.alice, 100.0, reason="First shortage.")
        self._charge(self.alice, 50.0, reason="Damaged goods.", day=date(2026, 8, 20))

        sheet = self._report(employee_ids=[(6, 0, [self.alice.id])])._report_values()

        people = [p for branch in sheet['branches'] for p in branch['people']]
        self.assertEqual(len(people), 1)
        self.assertEqual(people[0]['deduction'], 150.0)
        self.assertEqual(people[0]['total'], 150.0)
        self.assertEqual([n['reason'] for n in people[0]['notes']],
                         ["First shortage.", "Damaged goods."])

    def test_advances_and_deductions_are_kept_in_their_own_columns(self):
        self._charge(self.bob, 200.0)
        self._charge(self.bob, 500.0, kind='advance')

        person = self._report(employee_ids=[(6, 0, [self.bob.id])])._report_values()[
            'branches'][0]['people'][0]

        self.assertEqual((person['deduction'], person['advance'], person['total']),
                         (200.0, 500.0, 700.0))

    # ------------------------------------------------------------------ what it is limited to

    def test_a_section_rolls_up_into_its_branch(self):
        """The people of a branch sit in its sections. Listing each section as if it were a branch
        would split one branch's total across several headings."""
        self._charge(self.alice, 100.0)
        self._charge(self.bob, 50.0)

        sheet = self._report(department_ids=self.branch_ids)._report_values()

        self.assertEqual([b['name'] for b in sheet['branches']], [self.branch.name])
        self.assertEqual(len(sheet['branches'][0]['people']), 2)
        self.assertEqual(sheet['branches'][0]['total'], 150.0)

    def test_a_charge_stays_with_the_branch_it_was_recorded_in(self):
        """Review, filtered by today's branch, a transfer moved last month's advance
        into the new branch's report."""
        self._charge(self.bob, 50.0)
        self.env.flush_all()
        self.env['retail.employee.transfer'].sudo().create({
            'employee_id': self.bob.id, 'kind': 'transfer', 'date': date(2026, 10, 5),
            'from_department_id': self.branch.id, 'to_department_id': self.other.id,
            'reason': "Moved after the month."})._retail_apply()
        self.assertEqual(self.bob.department_id, self.other)

        self.assertEqual(self._report(department_ids=self.branch_ids)._report_values()['total'],
                         50.0)
        self.assertEqual(self._report(
            department_ids=[(6, 0, self.other.ids)])._report_values()['total'], 0.0)

    def test_the_branch_filter_leaves_other_branches_out(self):
        self._charge(self.alice, 100.0)
        self._charge(self.carol, 900.0)

        sheet = self._report(department_ids=self.branch_ids)._report_values()
        self.assertEqual(sheet['total'], 100.0)

        both = self._report(employee_ids=[(6, 0, [self.alice.id, self.carol.id])])._report_values()
        self.assertEqual(both['total'], 1000.0)
        self.assertEqual(len(both['branches']), 2)

    def test_the_period_excludes_charges_outside_it(self):
        self._charge(self.bob, 100.0, day=date(2026, 8, 31))
        self._charge(self.bob, 900.0, day=date(2026, 9, 1))
        self._charge(self.bob, 800.0, day=date(2026, 7, 31))

        sheet = self._report(employee_ids=[(6, 0, [self.bob.id])])._report_values()

        self.assertEqual(sheet['total'], 100.0)

    def test_an_end_before_the_start_is_refused(self):
        with self.assertRaises(ValidationError):
            self._report(date_from=date(2026, 8, 31), date_to=date(2026, 8, 1))

    def test_the_period_opens_on_this_month(self):
        """The financial month (25th to 25th), the same window payroll and the monthly attendance
        close read -- this report's "this month" must never name a different range of days."""
        defaults = self.env['retail.salary.charge.report'].default_get(['date_from', 'date_to'])
        expected_from, expected_to = self.env.company._retail_financial_month()

        self.assertEqual(defaults['date_from'], expected_from)
        self.assertEqual(defaults['date_to'], expected_to)

    # ------------------------------------------------------------------ who sees it

    def test_an_accountant_reads_only_their_own_branch(self):
        """The report reads charges as the person printing it, so the rule that limits an accountant
        to their branch limits the sheet too."""
        accountant = self._user_in('ar_payroll.group_branch_accountant', 'report.accountant')
        accountant_employee = self._employee(self.branch)
        accountant_employee.user_id = accountant
        self._charge(self.alice, 100.0)
        self._charge(self.carol, 900.0)

        sheet = self._report(employee_ids=[(6, 0, [self.alice.id, self.carol.id])]) \
            .with_user(accountant)._report_values()

        self.assertEqual(sheet['total'], 100.0, "another branch's figures were printed")
        self.assertEqual(sheet['prepared_by'], accountant.name)

    # ------------------------------------------------------------------ the approval path

    def test_a_charge_waiting_for_signatures_shows_which_it_has(self):
        accountant = self._user_in('ar_payroll.group_branch_accountant', 'report.acc2')
        hr_manager = self._user_in('hr.group_hr_manager', 'report.hr')
        clerk = self._employee(self.branch)
        clerk.user_id = accountant
        advance = self.env['retail.salary.charge'].with_user(accountant).create({
            'employee_id': self.bob.id, 'charge_type': 'advance', 'reason_type': 'advance',
            'amount': 5000.0, 'date': date(2026, 8, 10), 'reason': "Emergency."})
        advance.action_confirm()
        self.assertEqual(advance.state, 'to_approve', "above the cap, so it needs two signatures")
        advance.with_user(hr_manager).action_approve_hr()

        line = self._report(employee_ids=[(6, 0, [self.bob.id])])._report_values()['pending'][0]

        self.assertEqual(line['amount'], 5000.0)
        signed = {label: bool(done) for label, done in line['signatures']}
        self.assertEqual(sorted(signed), ['General Manager', 'HR'])
        self.assertTrue(signed['HR'])
        self.assertFalse(signed['General Manager'])

    def test_a_draft_is_waiting_for_the_accountant_not_for_signatures(self):
        self._charge(self.bob, 100.0, state='draft')

        line = self._report(employee_ids=[(6, 0, [self.bob.id])])._report_values()['pending'][0]

        self.assertEqual(line['signatures'], [], "three empty 'waiting' cells would say otherwise")

    def test_the_awaiting_approval_button_opens_exactly_what_the_sheet_lists(self):
        draft = self._charge(self.bob, 100.0, state='draft')
        waiting = self._charge(self.bob, 200.0, state='to_approve', kind='advance')
        counted = self._charge(self.bob, 300.0)
        report = self._report(employee_ids=[(6, 0, [self.bob.id])])

        action = report.action_view_pending()
        opened = self.env['retail.salary.charge'].search(action['domain'])

        self.assertEqual(opened, draft | waiting)
        self.assertNotIn(counted, opened)

    # ------------------------------------------------------------------ the sheet itself

    def _html(self, report):
        action = self.env.ref('ar_payroll.action_report_salary_charge_monthly')
        return action._render_qweb_html(action.report_name, report.ids)[0].decode()

    def test_the_sheet_renders_names_totals_and_the_sign_off(self):
        self._charge(self.alice, 125.0)
        self._charge(self.alice, 400.0, state='to_approve', kind='advance', reason="Needs a look.")

        html = self._html(self._report(employee_ids=[(6, 0, [self.alice.id])]))

        self.assertIn(self.alice.name, html)
        self.assertIn('125.00', html)
        self.assertIn(self.branch.name, html)
        self.assertIn("Awaiting approval", html)
        self.assertIn("Needs a look.", html)
        for role in ("Prepared by", "HR Manager", "Accounts Manager", "General Manager"):
            self.assertIn(role, html)
        self.assertIn("Month not closed yet", html)

    def test_the_sheet_carries_the_months_expense_approval(self):
        """Closing the month raises the request the accounts manager and the General Manager
        sign; the printed sheet shows those two signatures instead of empty boxes."""
        # The test's own branch, closed on its own: a copy of production has the real
        # company-wide close of the same month, and a second one for all branches is refused.
        report = self._report(department_ids=[(6, 0, [self.branch.id])],
                              employee_ids=[(6, 0, [self.alice.id])])
        request = self.env['retail.expense.approval']._retail_raise_request(
            expense_type='payroll', description="Payroll test month",
            period_from=report.date_from, period_to=report.date_to, total_amount=1000.0,
            source_model='retail.attendance.month.close', source_id=0)
        self.env['retail.attendance.month.close'].create({
            'date_from': report.date_from, 'date_to': report.date_to,
            'department_id': self.branch.id,
        }).sudo().write({'expense_approval_id': request.id})
        finance = self._user_in('ar_hr.group_finance_manager', 'report.accounts')
        request.with_user(finance).action_approve()

        approval = report._report_values()['approval']
        self.assertEqual(approval['state'], 'to_approve')
        self.assertEqual(approval['finance'], finance.name)
        self.assertFalse(approval['gm'])

        html = self._html(report)
        self.assertIn(finance.name, html)
        self.assertIn("Not approved yet", html)

    def test_the_employee_picker_follows_the_branches(self):
        report = self._report()
        self.assertEqual(report.employee_domain, [])
        report.department_ids = self.branch
        self.assertEqual(report.employee_domain,
                         [('department_id', 'child_of', self.branch.ids)])
        people = self.env['hr.employee'].search(report.employee_domain)
        self.assertIn(self.alice, people)
        self.assertNotIn(self.carol, people, "carol works in another branch")

    def test_an_empty_period_says_so_instead_of_printing_an_empty_table(self):
        html = self._html(self._report(employee_ids=[(6, 0, [self.bob.id])]))

        self.assertIn("No approved deductions or advances in this period.", html)
        self.assertNotIn("Awaiting approval", html)

    # ------------------------------------------------------------------ the buttons and the menu

    def test_print_and_preview_open_the_same_sheet_as_pdf_and_on_screen(self):
        report = self._report(employee_ids=[(6, 0, [self.bob.id])])

        printed, preview = report.action_print(), report.action_preview()

        self.assertEqual(printed['report_name'], 'ar_payroll.report_salary_charge_monthly')
        self.assertEqual(printed['report_type'], 'qweb-pdf')
        self.assertEqual(preview['report_name'], printed['report_name'])
        self.assertEqual(preview['report_type'], 'qweb-html')

    def test_the_menu_opens_the_report_and_not_the_list_it_used_to(self):
        """The button called "Monthly Report" opened Deductions and Advances, which is the screen
        next to it in the same menu."""
        menu = self.env.ref('ar_payroll.menu_salary_charge_monthly')
        action = menu.action

        self.assertEqual(action.res_model, 'retail.salary.charge.report')
        self.assertEqual(action.target, 'new')
        self.assertEqual(action, self.env.ref('ar_payroll.action_salary_charge_monthly'))

    def test_the_general_manager_and_senior_management_open_the_report(self):
        """Their menu listed it and the report reads every branch for them, yet the report itself
        had no access line for either: the menu was hidden from both."""
        self._charge(self.alice, 300.0)
        for group in ('ar_hr.group_ceo', 'ar_hr.group_executive_viewer'):
            user = self._user_in(group, 'report.%s' % group.split('.')[1])
            report = self.env['retail.salary.charge.report'].with_user(user).create(
                {**AUGUST, 'department_ids': self.branch_ids})
            self.assertEqual(report.action_preview()['report_type'], 'qweb-html')
            # Through whichever entry is live: retail_reports takes it into the Reports app.
            action = self.env.ref('ar_payroll.action_salary_charge_monthly')
            entries = self.env['ir.ui.menu'].search(
                [('action', '=', '%s,%s' % (action._name, action.id))])
            self.assertTrue(set(entries.ids)
                            & self.env['ir.ui.menu'].with_user(user)._visible_menu_ids())

    def test_the_menu_action_keeps_nothing_of_the_list_it_replaced(self):
        """An upgrade writes only the fields a record names. The old list carried a state domain,
        search defaults, a search view of another model and a help text, and all four stayed on the
        wizard's action after the first upgrade. On a fresh install this passes for free; it earns
        its place on a database upgraded from the old version, which is what staging is."""
        action = self.env.ref('ar_payroll.action_salary_charge_monthly')

        self.assertFalse(action.domain)
        self.assertFalse(action.search_view_id)
        self.assertFalse(action.help)
        self.assertNotIn('search_default', action.context or '')

    def test_the_records_button_still_reaches_the_grouped_list(self):
        report = self._report(employee_ids=[(6, 0, [self.bob.id])])

        action = report.action_view_records()

        self.assertEqual(action['res_model'], 'retail.salary.charge')
        self.assertEqual(action['context'], {'search_default_by_employee': 1})


@tagged('post_install', '-at_install')
class TestSalaryChargeReportOverHttp(ChargeReportFixtures, HttpCase):
    """The route a browser actually takes, as the person who prints it."""

    def test_the_accountant_gets_the_sheet_from_the_report_url(self):
        self._build()
        accountant = self._user_in('ar_payroll.group_branch_accountant', 'report.http')
        accountant_employee = self._employee(self.branch)
        accountant_employee.user_id = accountant
        self._charge(self.bob, 321.0)
        # Made by the accountant, as the menu makes it: a transient record can be read only by the
        # user who created it, so one made here as the superuser would be a 403 for everybody else.
        report = self.env['retail.salary.charge.report'].with_user(accountant).create(
            {**AUGUST, 'department_ids': self.branch_ids})

        self.authenticate(accountant.login, 'reportpass1')
        response = self.url_open(
            '/report/html/ar_payroll.report_salary_charge_monthly/%s' % report.id)

        self.assertEqual(response.status_code, 200, response.text[:300])
        self.assertIn(self.bob.name, response.text)
        self.assertIn('321.00', response.text)

    # ------------------------------------------------------------------ period buttons and scope

    def test_the_month_buttons_set_the_financial_month(self):
        report = self._report()
        report.action_previous_month()
        start, _end = self.env.company._retail_financial_month()
        from datetime import timedelta
        self.assertEqual((report.date_from, report.date_to),
                         self.env.company._retail_financial_month(start - timedelta(days=1)))
        report.action_current_month()
        self.assertEqual((report.date_from, report.date_to),
                         self.env.company._retail_financial_month())

    def test_the_deductions_only_report_leaves_the_payroll_out(self):
        report = self._report(report_scope='deductions')
        values = report._report_values()
        self.assertIsNone(values['payroll'])
        self.assertIsNone(values['spending'])
