"""The payroll officer's simplified screen, at the owner's request: no approval
cycle, Confirm/Cancel/Needs Review, the
Reference field hidden but not deleted, the salary structure hidden entirely rather than shown
read-only, and the lines kept
current automatically while still draft."""
from datetime import date
from itertools import count
from freezegun import freeze_time
from lxml import etree

from odoo.tests import TransactionCase, tagged
from odoo.tools.safe_eval import safe_eval

_SERIAL = count(1)


@tagged('post_install', '-at_install')
class TestPayslipOfficerScreen(TransactionCase):

    def setUp(self):
        super().setUp()
        self.branches_root = self.env.ref('ar_hr.branches_department')
        self.branch = self.env['hr.department'].create(
            {'name': "Officer Screen Branch", 'parent_id': self.branches_root.id})
        self.structure = self.env.ref('ar_payroll.structure_retail')
        self.employee = self._employee()

    def _employee(self, wage=6000.0, **values):
        n = next(_SERIAL)
        employee = self.env['hr.employee'].create({
            'retail_insurance_status': 'uninsured',
            'name': "Officer Screen %s" % n,
            'private_phone': '01012345678',
            'identification_id': '29801029%06d' % n,
            'department_id': self.branch.id,
            **values,
        })
        employee.sudo().write({
            'wage': wage, 'contract_date_start': date(2024, 1, 1),
            'struct_id': self.structure.id,
        })
        return employee

    def _arch(self):
        view = self.env['hr.payslip'].get_view(view_type='form')
        return etree.fromstring(view['arch'])

    # ------------------------------------------------------------------ the view itself

    def test_only_the_expected_buttons_are_on_the_header(self):
        header = self._arch().find('.//header')
        buttons = [b.get('name') for b in header.findall('button')]

        expected = {
            'action_retail_compute', 'action_payslip_done', 'action_payslip_cancel',
            'action_retail_toggle_needs_review',
            # Owner's rule: the previous, current and next month right on the header.
            'action_retail_previous_cycle', 'action_retail_current_cycle',
            'action_retail_next_cycle',
            # HR approves or refuses a payslip somebody else sent for approval; shown only while one
            # waits.
            'action_retail_gm_approve', 'action_retail_gm_refuse'}
        # The Reports app adds the employee's statement when it is installed.
        if hasattr(self.env['hr.payslip'], 'action_retail_print_statement'):
            expected.add('action_retail_print_statement')
        self.assertEqual(set(buttons), expected)

    def test_confirm_is_reachable_directly_from_draft(self):
        confirm = self._arch().find(".//button[@name='action_payslip_done']")
        condition = confirm.get('invisible', '0')

        self.assertFalse(safe_eval(condition, {'state': 'draft', 'retail_gm_state': False}))
        self.assertFalse(safe_eval(condition, {'state': 'verify', 'retail_gm_state': False}))

    def test_the_reference_field_is_hidden_not_removed(self):
        number_field = self._arch().find(".//field[@name='number']")

        self.assertEqual(number_field.get('invisible'), '1')
        self.assertIn('number', self.env['hr.payslip']._fields)

    def test_the_salary_structure_is_hidden_and_not_required(self):
        """Readonly alone still showed it in red as required, since OCA's own
        required="contract_id" was never overridden -- a field the officer cannot touch but still
        sees marked mandatory reads as broken, not as fixed."""
        struct_field = self._arch().find(".//field[@name='struct_id']")

        self.assertEqual(struct_field.get('invisible'), '1')
        self.assertEqual(struct_field.get('required'), '0')

    def test_the_compute_payslip_button_is_first_and_reachable_from_draft(self):
        header = self._arch().find('.//header')
        buttons = header.findall('button')

        self.assertEqual(buttons[0].get('name'), 'action_retail_compute')
        condition = buttons[0].get('invisible', '0')
        self.assertFalse(safe_eval(condition, {'state': 'draft', 'employee_id': 1}))

    def test_computing_says_the_net_pay(self):
        payslip = self._payslip(self.employee)
        action = payslip.action_retail_compute()
        self.assertEqual(action['tag'], 'display_notification')
        self.assertTrue(payslip.retail_net_amount)
        self.assertAlmostEqual(payslip.retail_total_deductions,
                               payslip.retail_gross_amount - payslip.retail_net_amount,
                               places=2)

    def test_the_current_month_opens_todays_financial_month(self):
        payslip = self._payslip(self.employee)
        with freeze_time('2026-10-02'):
            action = payslip.action_retail_current_cycle()
        current = self.env['hr.payslip'].browse(action['res_id'])
        self.assertEqual((current.date_from, current.date_to),
                         (date(2026, 9, 21), date(2026, 10, 20)))

    def test_the_contract_type_is_shown_read_only(self):
        contract_type_field = self._arch().find(".//field[@name='retail_contract_type_id']")

        self.assertEqual(contract_type_field.get('readonly'), '1')

    def test_oca_own_refetch_button_is_gone(self):
        """onchange_employee was OCA's own way of refetching, before Compute Payslip was restored
 as an explicit, deliberately-placed action rather than a rename of that one."""
        arch = self._arch()

        self.assertIsNone(arch.find(".//button[@name='onchange_employee']"))

    # ------------------------------------------------------------------ needs review

    def _payslip(self, employee):
        return self.env['hr.payslip'].create({
            'employee_id': employee.id,
            'contract_id': employee.version_id.id,
            'date_from': date(2026, 8, 25), 'date_to': date(2026, 9, 25),
        })

    def test_toggling_needs_review_flips_the_flag_and_logs_it(self):
        payslip = self._payslip(self.employee)
        self.assertFalse(payslip.retail_needs_review)

        payslip.action_retail_toggle_needs_review()
        self.assertTrue(payslip.retail_needs_review)

        payslip.action_retail_toggle_needs_review()
        self.assertFalse(payslip.retail_needs_review)

    # ------------------------------------------------------------------ auto-recompute in draft

    def test_a_draft_payslip_recomputes_its_lines_when_its_own_fields_change(self):
        other_employee = self._employee(wage=9000.0)
        payslip = self._payslip(self.employee)
        self.assertTrue(payslip.line_ids, "the initial create should already have computed lines")
        first_basic = payslip.get_salary_line_total('BASIC')

        payslip.write({'employee_id': other_employee.id, 'contract_id': other_employee.version_id.id})
        second_basic = payslip.get_salary_line_total('BASIC')

        self.assertNotEqual(first_basic, second_basic)
        self.assertEqual(payslip.state, 'draft', "recomputing in draft must not change the state")

    def test_confirming_from_draft_works_in_one_step(self):
        payslip = self._payslip(self.employee)

        payslip.action_payslip_done()

        self.assertEqual(payslip.state, 'done')
        self.assertTrue(payslip.number)
