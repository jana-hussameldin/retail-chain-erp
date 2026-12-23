"""Pay around an employee return (HR's change list, item 10): the settled end of the first
employment stays as it was settled, and the new one is paid from the return date.

Daily wage 6,000 / 30 = 200. The first employment ends on 15 September, inside the cycle 21 August
to 20 September; test_employee_return pays a return within that cycle's next-but-one."""
from datetime import date

from psycopg2 import IntegrityError

from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .test_payroll_end_to_end import PayrollCase

LEFT_ON = date(2026, 9, 15)
NEXT_FROM, NEXT_TO = date(2026, 9, 21), date(2026, 10, 20)


@tagged('post_install', '-at_install')
class TestEmployeeReturnPayEdges(PayrollCase):

    def _leave_and_settle(self, employee):
        self.env['retail.departure'].create({'line_ids': [(0, 0, {
            'employee_id': employee.id, 'departure_date': LEFT_ON,
            'reason_id': self.env.ref('ar_hr.departure_reason_salary').id})]}).action_confirm()
        settlement = self.env['retail.final.settlement'].create(
            {'employee_id': employee.id, 'final_month_paid': 'unpaid'})
        settlement.action_retail_settle()
        self.assertEqual(settlement.state, 'done')
        return settlement

    @staticmethod
    def _snapshot(settlement):
        payslip = settlement.final_payslip_id
        return {
            'state': settlement.state, 'last_working_day': settlement.last_working_day,
            'departure_reason_id': settlement.departure_reason_id,
            'final_payslip_id': payslip, 'final_payslip_net': settlement.final_payslip_net,
            'total_amount': settlement.total_amount,
            'leave_days_unused': settlement.leave_days_unused,
            'payslip': (payslip.state, payslip.date_from, payslip.date_to,
                        payslip.retail_paid_working_days, payslip.retail_net_amount),
        }

    def _return(self, employee, day):
        request = self.env['retail.employee.return'].create(
            {'employee_id': employee.id, 'return_date': day})
        request.action_hr_approve()
        self.assertTrue(employee.active)
        return request

    def test_the_settled_final_settlement_is_untouched_by_the_return(self):
        employee = self._employee(wage=6000.0)
        settlement = self._leave_and_settle(employee)
        before = self._snapshot(settlement)
        self.assertEqual(before['payslip'][3], 26, "21 August to 15 September")

        self._return(employee, date(2026, 10, 4))
        settlement.invalidate_recordset()
        settlement.final_payslip_id.invalidate_recordset()

        self.assertEqual(self._snapshot(settlement), before)
        self.assertFalse(employee._retail_settled_final(),
                         "the first employment's settlement settles nothing of the new one")

    def test_the_next_cycle_is_paid_from_the_return_date(self):
        employee = self._employee(wage=6000.0)
        self._leave_and_settle(employee)
        self._return(employee, date(2026, 10, 4))

        payslip = self._payslip(employee, NEXT_FROM, NEXT_TO)

        self.assertEqual(payslip.contract_id.contract_date_start, date(2026, 10, 4))
        self.assertEqual(payslip.retail_paid_working_days, 17, "4 to 20 October")
        self.assertAlmostEqual(self._lines(payslip)['BASIC'], 200.0 * 17)
        payslip.action_payslip_done()
        self.assertEqual(payslip.state, 'done')

    def test_a_return_inside_the_settled_cycle_is_refused(self):
        """Left on the 15th and settled, back on the 18th of the same cycle: refused (owner's
        decision, Change 6). The settled final payslip already holds the cycle, and one settled
        payslip a cycle is the rule; the return falls in a later pay cycle, the 21st at the
        earliest."""
        employee = self._employee(wage=6000.0)
        self._leave_and_settle(employee)
        Return = self.env['retail.employee.return']

        with self.assertRaises(UserError) as caught:
            Return.create({'employee_id': employee.id, 'return_date': date(2026, 9, 18)})
        self.assertIn("later pay cycle", str(caught.exception))
        request = Return.create({'employee_id': employee.id, 'return_date': date(2026, 9, 21)})
        with self.assertRaises(UserError) as caught:
            request.write({'return_date': date(2026, 9, 20)})
        self.assertIn("later pay cycle", str(caught.exception))
        self.assertFalse(employee.active)

    def test_the_month_they_left_in_is_still_paid_after_they_are_back(self):
        """Review, three people were brought back with no settlement, and the month
        they had left in paid nothing. Coming back still waits for nothing."""
        employee = self._employee(wage=6000.0)
        self.env['retail.departure'].create({'line_ids': [(0, 0, {
            'employee_id': employee.id, 'departure_date': LEFT_ON,
            'reason_id': self.env.ref('ar_hr.departure_reason_salary').id})]}).action_confirm()
        request = self._return(employee, date(2026, 10, 4))
        self.assertIn(employee.name, request.activity_ids.summary, "HR are told it is owed")
        contract = employee.version_id

        settlement = self.env['retail.final.settlement'].create(
            {'employee_id': employee.id, 'last_working_day': LEFT_ON,
             'final_month_paid': 'unpaid'})
        settlement.action_retail_settle()

        self.assertEqual(settlement.state, 'done')
        self.assertEqual(settlement.last_working_day, LEFT_ON)
        self.assertEqual(settlement.final_payslip_id.retail_paid_working_days, 26,
                         "21 August to 15 September")
        self.assertAlmostEqual(settlement.final_payslip_net, 200.0 * 26)
        self.assertFalse(employee.departure_date, "they work here")
        self.assertTrue(employee.active)
        self.assertEqual((employee.version_id, contract.contract_date_end), (contract, False))
        payslip = self._payslip(employee, NEXT_FROM, NEXT_TO)
        self.assertEqual(payslip.retail_paid_working_days, 17, "4 to 20 October")

    def test_a_settled_return_asks_for_nothing(self):
        employee = self._employee(wage=6000.0)
        self._leave_and_settle(employee)
        self.assertFalse(self._return(employee, date(2026, 10, 4)).activity_ids)

    def test_the_month_is_not_closed_on_somebody_back_and_unpaid(self):
        employee = self._employee(wage=6000.0)
        self.env['retail.departure'].create({'line_ids': [(0, 0, {
            'employee_id': employee.id, 'departure_date': LEFT_ON,
            'reason_id': self.env.ref('ar_hr.departure_reason_salary').id})]}).action_confirm()
        self._return(employee, date(2026, 10, 4))
        run = self.env['hr.payslip.run'].create({
            'name': "Return edges", 'date_start': date(2026, 8, 21), 'date_end': date(2026, 9, 20)})
        self.assertIn(employee, run._retail_unsettled_leavers())
        self.env['retail.final.settlement'].create(
            {'employee_id': employee.id, 'last_working_day': LEFT_ON,
             'final_month_paid': 'unpaid'}).action_retail_settle()
        self.assertNotIn(employee, run._retail_unsettled_leavers())

    def test_leave_paid_out_is_not_given_again(self):
        employee = self._employee(wage=6000.0)
        settlement = self._leave_and_settle(employee)
        self._return(employee, date(2026, 10, 4))
        before = employee._retail_annual_adjusted_in(date(2026, 1, 1), date(2026, 12, 31))
        settlement.sudo().leave_days_unused = 5.0
        self.assertAlmostEqual(
            employee._retail_annual_adjusted_in(date(2026, 1, 1), date(2026, 12, 31)),
            before - 5.0 + 0.0)

    def test_leaving_again_after_a_return_is_settled_again(self):
        """Leave, settle, come back, leave again, settle again: one settled settlement an
        employment, not one a person."""
        employee = self._employee(wage=6000.0)
        first = self._leave_and_settle(employee)
        self._return(employee, date(2026, 10, 4))
        self.env['retail.departure'].create({'line_ids': [(0, 0, {
            'employee_id': employee.id, 'departure_date': date(2026, 11, 10),
            'reason_id': self.env.ref('ar_hr.departure_reason_salary').id})]}).action_confirm()

        second = self.env['retail.final.settlement'].create(
            {'employee_id': employee.id, 'final_month_paid': 'unpaid'})
        second.action_retail_settle()

        self.assertEqual((first.state, second.state), ('done', 'done'))
        self.assertEqual(second.last_working_day, date(2026, 11, 10))
        self.assertEqual(second.employment_start, date(2026, 10, 4))
        self.assertEqual(employee._retail_settled_final(), second)
        third = self.env['retail.final.settlement'].create(
            {'employee_id': employee.id, 'final_month_paid': 'unpaid'})
        with self.assertRaises(IntegrityError), mute_logger('odoo.sql_db'):
            third.sudo().write({'state': 'done'})
            self.env.flush_all()

    def _hr(self, login):
        return self.env['res.users'].create({
            'name': login, 'login': login,
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('hr.group_hr_user').id])]})

    def _leave_with_a_draft(self, employee):
        self.env['retail.departure'].create({'line_ids': [(0, 0, {
            'employee_id': employee.id, 'departure_date': LEFT_ON,
            'reason_id': self.env.ref('ar_hr.departure_reason_salary').id})]}).action_confirm()
        draft = self.env['retail.final.settlement'].create(
            {'employee_id': employee.id, 'final_month_paid': 'unpaid'})
        draft.action_retail_attach_final_payslip()
        return draft

    def test_a_correction_moves_the_draft_settlement_with_it(self):
        """The draft made before the correction carries the new date and its figures follow;
        settling it keeps the corrected date on the file."""
        employee = self._employee(wage=6000.0)
        draft = self._leave_with_a_draft(employee)
        self.assertEqual(draft.final_payslip_id.retail_paid_working_days, 26,
                         "21 August to 15 September")
        net_before = draft.final_payslip_net

        self.env['retail.leaving.date.correct'].with_user(self._hr('rc_draft_date_hr')).create(
            {'employee_id': employee.id, 'new_date': date(2026, 9, 10),
             'reason': "Last seen on the 10th"}).action_apply()

        self.assertEqual(draft.last_working_day, date(2026, 9, 10))
        self.assertEqual(draft.final_payslip_id.retail_paid_working_days, 21)
        self.assertLess(draft.final_payslip_net, net_before)
        self.assertIn("Draft settlement", str(employee.message_ids[0].body))
        draft.action_retail_settle()
        self.assertEqual(draft.state, 'done')
        self.assertEqual(employee.departure_date, date(2026, 9, 10))
        self.assertEqual(draft.last_working_day, date(2026, 9, 10))

    def test_a_draft_on_another_day_than_the_file_is_not_settled(self):
        employee = self._employee(wage=6000.0)
        draft = self._leave_with_a_draft(employee)
        draft.sudo().write({'last_working_day': date(2026, 9, 12)})

        with self.assertRaises(UserError) as caught:
            draft.action_retail_settle()
        self.assertIn("Correct leaving date", str(caught.exception))
        self.assertEqual(draft.state, 'draft')
        self.assertEqual(employee.departure_date, LEFT_ON)

    def test_the_leaving_date_is_not_corrected_once_settled(self):
        employee = self._employee(wage=6000.0)
        settlement = self._leave_and_settle(employee)
        hr = self._hr('rc_settled_date_hr')
        wizard = self.env['retail.leaving.date.correct'].with_user(hr).create({
            'employee_id': employee.id, 'new_date': date(2026, 9, 10), 'reason': "Wrong day"})

        with self.assertRaises(UserError) as caught:
            wizard.action_apply()
        self.assertIn("Cancel or reset the settlement first", str(caught.exception))
        self.assertEqual(employee.departure_date, LEFT_ON)
        self.assertEqual(settlement.state, 'done')
