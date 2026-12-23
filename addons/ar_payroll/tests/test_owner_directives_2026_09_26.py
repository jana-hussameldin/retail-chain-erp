"""Owner directives
  - a payslip period picked as anything other than a full 21-20 cycle snaps to the whole month
  - the monthly close refuses a month that has not ended yet
  - an employee's insurance status must be set explicitly before their payslip can be confirmed

  - the payslip form offers prev/next cycle navigation and a snap notice
  - salary charge reports offer branches only in the branch picker
"""
from datetime import date, timedelta

from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase


@tagged('post_install', '-at_install')
class TestOwnerDirectives(PayrollCase):

    def test_a_fortnight_snaps_to_the_containing_financial_month(self):
        """Owner: pick anything you like, payroll is still one full 21-20 cycle."""
        employee = self._employee(wage=5200.0)

        payslip = self.env['hr.payslip'].create({
            'employee_id': employee.id,
            'date_from': MONTH_FROM + timedelta(days=3),
            'date_to': MONTH_FROM + timedelta(days=17),
        })

        self.assertEqual(payslip.date_from, MONTH_FROM)
        self.assertEqual(payslip.date_to, MONTH_TO)

    def test_a_single_day_still_produces_a_whole_month(self):
        employee = self._employee(wage=5200.0)

        payslip = self.env['hr.payslip'].create({
            'employee_id': employee.id,
            'date_from': date(2026, 9, 5),
            'date_to': date(2026, 9, 5),
        })

        self.assertEqual(payslip.date_from, date(2026, 8, 21))
        self.assertEqual(payslip.date_to, date(2026, 9, 20))

    def test_writing_a_bad_period_after_the_fact_still_snaps(self):
        employee = self._employee(wage=5200.0)
        payslip = self.env['hr.payslip'].create({
            'employee_id': employee.id, 'date_from': MONTH_FROM, 'date_to': MONTH_TO})

        payslip.date_from = MONTH_FROM + timedelta(days=5)

        self.assertEqual(payslip.date_from, MONTH_FROM)

    def test_previous_and_next_cycle_actions_move_by_a_full_month(self):
        employee = self._employee(wage=5200.0)
        payslip = self.env['hr.payslip'].create({
            'employee_id': employee.id, 'date_from': MONTH_FROM, 'date_to': MONTH_TO})

        action = payslip.action_retail_previous_cycle()
        neighbour = self.env['hr.payslip'].browse(action['res_id'])

        self.assertEqual(neighbour.date_from, date(2026, 7, 21))
        self.assertEqual(neighbour.date_to, date(2026, 8, 20))
        self.assertEqual(neighbour.employee_id, employee)

    def test_the_close_refuses_a_month_that_has_not_ended_yet(self):
        """The current or next cycle cannot be closed -- it is still moving."""
        from dateutil.relativedelta import relativedelta
        from odoo import fields
        future_from = fields.Date.context_today(self).replace(day=21) + relativedelta(months=1)
        future_to = future_from + relativedelta(months=1, days=-1)
        close = self.env['retail.attendance.month.close'].create({
            'date_from': future_from, 'date_to': future_to})

        with self.assertRaises(UserError):
            close.action_close()

    def test_an_unset_insurance_status_confirms_as_not_insured(self):
        """nobody is insured yet, and the status stays optional until
        insurance starts. The rule that refused an unset status is withdrawn."""
        n = 999999
        employee = self.env['hr.employee'].create({
            'name': "No Insurance State", 'private_phone': '01012345678',
            'identification_id': '29801029%06d' % n,
            'department_id': self.branch.id,
            'resource_calendar_id': self.calendar.id,
        })
        # Insurance status LEFT UNSET here on purpose.
        employee.version_id.sudo().write({
            'wage': 5200.0, 'contract_date_start': date(2024, 1, 1),
            'contract_type_id': self.permanent.id})
        payslip = self._payslip(employee)

        payslip.action_payslip_done()

        self.assertEqual(payslip.state, 'done')
        self.assertFalse(payslip.retail_insured)
        self.assertFalse(payslip.line_ids.filtered(lambda line: line.code == 'SIEE'))

    def test_a_new_employee_starts_on_probation(self):
        n = 999998
        employee = self.env['hr.employee'].create({
            'name': "Annual Default", 'private_phone': '01012345678',
            'identification_id': '29801029%06d' % n,
            'department_id': self.branch.id,
        })

        self.assertEqual(employee.version_id.contract_type_id,
                         self.env.ref('ar_hr.contract_type_probation'))

    def test_the_stock_contract_types_are_archived(self):
        for xmlid in ('hr.contract_type_permanent', 'hr.contract_type_temporary',
                      'hr.contract_type_seasonal'):
            record = self.env.ref(xmlid, raise_if_not_found=False)
            if record:
                self.assertFalse(record.active,
                                 "%s should be archived" % xmlid)

    def test_the_dashboard_unknown_card_opens_hr_employee(self):
        """Owner's request: the unknown card is the way in to register a terminal number for
        the employee, so it opens the employee list rather than an attendance row that has
        nothing to show for them by construction."""
        cards = self.env['retail.attendance.today']._retail_cards()
        unknown = next(c for c in cards if c['key'] == 'unknown_today')

        self.assertEqual(unknown['model'], 'hr.employee')

    def test_the_charge_report_offers_branches_only_in_its_picker(self):
        wizard = self.env['retail.salary.charge.report'].create({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO})

        # The domain hangs on the wizard as a computed field: only branches (children of
        # the branches root) and Administration are offered.
        for branch_id in self.env['hr.department'].search(wizard.branch_domain).ids:
            branch = self.env['hr.department'].browse(branch_id)
            self.assertTrue(
                branch == self.env.ref('hr.dep_administration')
                or branch.parent_id == self.env.ref('ar_hr.branches_department'),
                "%s is neither a branch nor Administration" % branch.name)
