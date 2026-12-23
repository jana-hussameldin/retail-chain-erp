"""Official holiday balance paid in cash: HR sends the request, the
General Manager approves or refuses it, and an approved one is paid with the next payslip at a
day's basic wage for each day, on a line of its own."""
from datetime import date
from itertools import count
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged

_SERIAL = count(1)


@tagged('post_install', '-at_install')
class TestHolidayCash(TransactionCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        branch = self.env['hr.department'].create({'name': "Holiday Cash Branch",
                                                   'parent_id': root.id})
        self.structure = self.env.ref('ar_payroll.structure_retail')
        n = next(_SERIAL)
        self.employee = self.env['hr.employee'].create({
            'name': "Holiday Cash Person %s" % n, 'department_id': branch.id,
            'retail_insurance_status': 'uninsured', 'private_phone': '01012345678',
            'identification_id': '29601019%06d' % n,
        })
        self.employee.sudo().write({
            'wage': 9000.0, 'contract_date_start': date(2020, 1, 1),
            'struct_id': self.structure.id, 'hire_date': date(2020, 1, 1)})
        self.hr = new_test_user(self.env, login='rc_holiday_cash_hr_%s' % n,
                                groups='base.group_user,hr.group_hr_user')
        self.gm = new_test_user(self.env, login='rc_holiday_cash_gm_%s' % n,
                                groups='base.group_user,ar_hr.group_ceo')
        earned = patch.object(type(self.env['hr.employee']), '_retail_holiday_earned',
                              lambda employee, year: 3.0)
        earned.start()
        self.addCleanup(earned.stop)

    def _request(self, days=2.0):
        return self.env['retail.holiday.cash.request'].with_user(self.hr).create({
            'employee_id': self.employee.id, 'year': 2026, 'days': days, 'reason': "Asked"})

    def _payslip(self):
        slip = self.env['hr.payslip'].create({
            'employee_id': self.employee.id,
            'date_from': date(2026, 7, 21), 'date_to': date(2026, 8, 20),
            'contract_id': self.employee.sudo().version_id.id,
            'struct_id': self.structure.id,
        })
        slip.compute_sheet()
        return slip

    def _line(self, slip, code):
        return sum(slip.line_ids.filtered(lambda l: l.code == code).mapped('total'))

    def test_hr_cannot_create_a_request_already_approved(self):
        """Created approved, a request skipped the General Manager and the balance check, and the
        next payslip paid it."""
        Request = self.env['retail.holiday.cash.request'].with_user(self.hr)
        values = {'employee_id': self.employee.id, 'year': 2026, 'days': 2.0, 'reason': "Asked"}
        for state in ('approved', 'paid'):
            with self.subTest(state=state), self.assertRaises(UserError):
                Request.create(dict(values, state=state))
        request = Request.with_context(default_state='approved').create(values)
        self.assertEqual(request.state, 'draft')
        self.assertFalse(self._line(self._payslip(), 'HOLIDAY_CASH'))

    def test_an_approved_request_is_paid_with_the_next_payslip(self):
        request = self._request()
        request.action_submit()
        request.with_user(self.gm).action_approve()
        self.assertEqual(request.state, 'approved')

        slip = self._payslip()

        self.assertEqual(slip.retail_holiday_cash_days, 2.0)
        self.assertAlmostEqual(slip.retail_holiday_cash_amount, 600.0, places=2)
        self.assertAlmostEqual(self._line(slip, 'HOLIDAY_CASH'), 600.0, places=2)
        self.assertAlmostEqual(self._line(slip, 'NET'), slip.retail_net_amount, places=2)

        slip.action_payslip_done()
        self.assertEqual(request.state, 'paid')
        self.assertEqual(request.payslip_id, slip)
        self.assertAlmostEqual(slip.retail_holiday_cash_amount, 600.0, places=2)

    def test_nothing_is_paid_before_the_general_manager_approves(self):
        self._request().action_submit()
        self.assertFalse(self._payslip().retail_holiday_cash_amount)

    def test_cancelling_the_payslip_leaves_the_request_to_pay_again(self):
        request = self._request()
        request.action_submit()
        request.with_user(self.gm).action_approve()
        slip = self._payslip()
        slip.action_payslip_done()
        self.env['ir.config_parameter'].sudo().set_param('payroll.allow_cancel_payslips', 'True')

        slip.action_payslip_cancel()

        self.assertEqual(request.state, 'approved')
        self.assertFalse(request.payslip_id)

    def test_a_request_cannot_ask_for_more_than_the_balance(self):
        with self.assertRaises(UserError):
            self._request(days=4.0).action_submit()

    def test_a_request_waiting_holds_its_days(self):
        self._request(days=2.0).action_submit()
        self.assertEqual(self.employee._retail_holiday_cashed(2026), 2.0)
        with self.assertRaises(UserError):
            self._request(days=2.0).action_submit()

    def test_only_the_general_manager_approves(self):
        request = self._request()
        request.action_submit()
        with self.assertRaises(UserError):
            request.with_user(self.hr).action_approve()

    def test_hr_cannot_mark_a_request_approved_itself(self):
        request = self._request()
        with self.assertRaises(UserError):
            request.with_user(self.hr).write({'state': 'approved'})

    def test_a_refused_request_tells_hr_and_holds_nothing(self):
        request = self._request()
        request.with_user(self.hr).action_submit()
        request.with_user(self.gm)._retail_gm_refuse("Take the days off instead")

        self.assertEqual(request.state, 'refused')
        self.assertEqual(request.gm_note, "Take the days off instead")
        self.assertEqual(self.employee._retail_holiday_cashed(2026), 0.0)
