"""Corrections and final settlements,

A correction is a salary already paid that was wrong: recorded against that payslip, either way,
and paid with the next month's salary. Somebody who left is paid on the 10th after the financial
month of their last day; their final settlement takes what no payslip will any more -- a correction
still waiting, a deduction never taken -- and is paid by the General Manager's final approval.

Daily wage 6,000 / 30 = 200; the cycle is 21 August to 20 September 2026."""
import base64
import io
from datetime import date

from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase

NEXT_FROM, NEXT_TO = date(2026, 9, 21), date(2026, 10, 20)
LAST_DAY = date(2026, 9, 15)


@tagged('post_install', '-at_install')
class CorrectionCase(PayrollCase):

    def setUp(self):
        super().setUp()
        self.Correction = self.env['retail.payroll.correction']
        self.Settlement = self.env['retail.final.settlement']
        self.gm = self._user_in('ar_hr.group_ceo', 'rc_correction_gm')
        self.hr = self._user_in('hr.group_hr_user', 'rc_correction_hr')

    def _user_in(self, group, login):
        return self.env['res.users'].create({
            'name': login, 'login': login,
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id, self.env.ref(group).id])]})

    def _paid_month(self, employee):
        """A month confirmed and paid: a correction of it goes on the next payslip."""
        payslip = self._payslip(employee)
        payslip.action_payslip_done()
        payslip._retail_stamp_paid(MONTH_TO, 'cash')
        return payslip

    def _correction(self, employee, payslip, amount=300.0, direction='to_employee', approve=True):
        correction = self.Correction.create({
            'employee_id': employee.id, 'corrected_payslip_id': payslip.id,
            'direction': direction, 'amount': amount,
            'reason': "Two overtime hours were left out."})
        if approve:
            correction.action_approve()
        return correction

    def _deduction(self, employee, amount, day):
        charge = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': 'deduction', 'reason_type': 'other',
            'reason': "Till short.", 'amount': amount, 'date': day})
        charge.state = 'approved'
        return charge


@tagged('post_install', '-at_install')
class TestPayrollCorrections(CorrectionCase):

    def setUp(self):
        super().setUp()
        self.employee = self._employee(wage=6000.0)
        self.paid = self._paid_month(self.employee)

    def test_owed_to_the_employee_it_is_added_to_the_next_payslip(self):
        following = self._payslip(self.employee, NEXT_FROM, NEXT_TO)
        correction = self._correction(self.employee, self.paid, 300.0)

        line = correction.adjustment_id
        self.assertEqual(line.payslip_id, following)
        self.assertEqual((line.kind, line.addition_type, line.amount),
                         ('addition', 'settlement', 300.0))
        self.assertEqual(line.for_month, MONTH_TO, "the month it corrects")
        self.assertIn(correction.name, line.reason)
        self.assertEqual(correction.stage, 'on_payslip')
        following.compute_sheet()
        self.assertAlmostEqual(self._lines(following)['ADJ_ADD'], 300.0)

    def test_owed_by_the_employee_it_is_taken_off_the_next_payslip(self):
        following = self._payslip(self.employee, NEXT_FROM, NEXT_TO)
        correction = self._correction(self.employee, self.paid, 150.0, 'from_employee')

        self.assertEqual(correction.signed_amount, -150.0)
        self.assertEqual((correction.adjustment_id.kind, correction.adjustment_id.payslip_id),
                         ('deduction', following))
        following.compute_sheet()
        self.assertAlmostEqual(self._lines(following)['ADJ_DED'], -150.0)

    def test_it_waits_for_the_next_payslip_and_goes_on_it_when_it_is_made(self):
        correction = self._correction(self.employee, self.paid)
        self.assertEqual(correction.stage, 'waiting')
        self.assertFalse(correction.adjustment_id)

        following = self._payslip(self.employee, NEXT_FROM, NEXT_TO)

        self.assertEqual(correction.adjustment_id.payslip_id, following)
        self.assertEqual(correction.stage, 'on_payslip')

    def test_never_on_the_payslip_it_corrects_or_an_earlier_one(self):
        earlier = self._payslip(self.employee, date(2026, 7, 21), date(2026, 8, 20))
        correction = self._correction(self.employee, self.paid)

        self.assertFalse(correction.adjustment_id)
        self.assertFalse(earlier.retail_adjustment_ids)

    def test_confirmed_with_the_payslip_it_is_carried_and_no_longer_cancelled(self):
        following = self._payslip(self.employee, NEXT_FROM, NEXT_TO)
        correction = self._correction(self.employee, self.paid)

        following.action_payslip_done()

        self.assertEqual(correction.stage, 'carried')
        self.assertEqual(correction.payslip_id, following)
        with self.assertRaisesRegex(UserError, "another correction the other way"):
            correction.action_cancel()

    def test_cancelled_while_the_payslip_is_open_its_line_goes_with_it(self):
        following = self._payslip(self.employee, NEXT_FROM, NEXT_TO)
        correction = self._correction(self.employee, self.paid)

        correction.action_cancel()

        self.assertEqual(correction.stage, 'cancel')
        self.assertFalse(following.retail_adjustment_ids)
        correction.action_reset_to_draft()
        self.assertEqual(correction.state, 'draft')

    def test_its_line_is_not_changed_or_removed_on_the_payslip(self):
        self._payslip(self.employee, NEXT_FROM, NEXT_TO)
        line = self._correction(self.employee, self.paid).adjustment_id

        with self.assertRaisesRegex(UserError, "change or cancel the correction"):
            line.amount = 1.0
        with self.assertRaisesRegex(UserError, "change or cancel the correction"):
            line.unlink()
        with self.assertRaisesRegex(UserError, "puts its own line"):
            self.env['retail.payslip.adjustment'].create({
                'payslip_id': line.payslip_id.id, 'kind': 'addition', 'amount': 5.0,
                'reason': "x", 'correction_id': line.correction_id.id})

    def test_a_payslip_deleted_or_cancelled_under_it_lets_it_wait_for_the_next(self):
        following = self._payslip(self.employee, NEXT_FROM, NEXT_TO)
        correction = self._correction(self.employee, self.paid)

        following.unlink()
        self.assertEqual(correction.stage, 'waiting')
        again = self._payslip(self.employee, NEXT_FROM, NEXT_TO)
        self.assertEqual(correction.payslip_id, again)

        again.action_payslip_cancel()
        self.assertEqual(correction.stage, 'waiting')
        self.assertEqual(again.retail_adjustment_ids.correction_id, correction,
                         "the cancelled payslip keeps its line as history")

    def test_the_payroll_sheet_names_the_corrections_its_payslip_pays(self):
        following = self._payslip(self.employee, NEXT_FROM, NEXT_TO)
        owed = self._correction(self.employee, self.paid, 300.0)
        owing = self._correction(self.employee, self.paid, 120.0, 'from_employee')
        following.compute_sheet()
        report = self.env['retail.salary.charge.report'].create({
            'date_from': NEXT_FROM, 'date_to': NEXT_TO,
            'scope_kind': 'department', 'department_ids': [(6, 0, self.branch.ids)]})

        row = next(row for rows in report._salary_sheet_rows().values() for row in rows
                   if row['name'] == self.employee.name)

        self.assertAlmostEqual(row['other_earnings'], 300.0)
        self.assertAlmostEqual(row['other_deductions'], 120.0)
        self.assertIn("تسوية %s عن 09/2026: +300.00" % owed.name, row['notes'])
        self.assertIn("تسوية %s عن 09/2026: -120.00" % owing.name, row['notes'])

    def test_what_it_says_is_frozen_once_approved(self):
        correction = self._correction(self.employee, self.paid).with_user(self.hr)

        with self.assertRaisesRegex(UserError, "no longer a draft"):
            correction.amount = 999.0
        with self.assertRaisesRegex(UserError, "with its buttons"):
            correction.state = 'draft'
        with self.assertRaisesRegex(UserError, "Only a draft"):
            correction.unlink()

    def test_it_is_against_one_of_the_employees_own_confirmed_payslips(self):
        other = self._employee(wage=6000.0)
        with self.assertRaisesRegex(UserError, "own confirmed payslips"):
            self._correction(other, self.paid, approve=False)
        open_one = self._payslip(self.employee, NEXT_FROM, NEXT_TO)
        with self.assertRaisesRegex(UserError, "own confirmed payslips"):
            self._correction(self.employee, open_one, approve=False)
        with self.assertRaisesRegex(UserError, "positive amount"):
            self._correction(self.employee, self.paid, amount=0.0, approve=False)

    def test_only_hr_approves(self):
        correction = self._correction(self.employee, self.paid, approve=False)
        finance = self._user_in('ar_hr.group_finance_manager', 'rc_correction_finance')

        with self.assertRaisesRegex(UserError, "approved and cancelled by HR"):
            correction.with_user(finance).action_approve()
        correction.with_user(self.hr).action_approve()
        self.assertEqual((correction.state, correction.approved_by_id), ('approved', self.hr))


@tagged('post_install', '-at_install')
class TestFinalSettlementTakesWhatIsLeft(CorrectionCase):

    def setUp(self):
        super().setUp()
        self.leaver = self._employee(wage=6000.0)
        self.paid = self._paid_month(self.leaver)

    def _settlement(self, **extra):
        # Its final month was paid with the payroll; nothing is waiting for a payslip.
        values = {'employee_id': self.leaver.id, 'last_working_day': LAST_DAY,
                  'final_month_paid': 'paid'}
        values.update(extra)
        settlement = self.Settlement.create(values)
        settlement.action_retail_attach_final_payslip()
        self.assertEqual(settlement.final_payslip_id, self.paid)
        return settlement

    def test_it_is_paid_on_the_10th_after_the_financial_month_of_the_last_day(self):
        settlement = self._settlement()
        self.assertEqual(settlement.pay_date, date(2026, 10, 10))
        later = self.Settlement.create({'employee_id': self._employee(wage=6000.0).id,
                                        'last_working_day': date(2026, 9, 21)})
        self.assertEqual(later.pay_date, date(2026, 11, 10),
                         "the 21st opens the next financial month")

    def test_a_correction_nobody_carries_is_settled_with_it(self):
        settlement = self._settlement()
        owed = self._correction(self.leaver, self.paid, 300.0)
        owing = self._correction(self.leaver, self.paid, 100.0, 'from_employee')

        self.assertEqual(settlement.payroll_correction_ids, owed | owing)
        self.assertAlmostEqual(settlement.payroll_correction_amount, 200.0)
        before = settlement.total_amount
        settlement.action_retail_settle()

        self.assertAlmostEqual(settlement.total_amount, before)
        self.assertEqual((owed.final_settlement_id, owed.stage), (settlement, 'settled'))
        with self.assertRaisesRegex(UserError, "another correction"):
            owed.action_cancel()

    def test_undoing_the_settlement_lets_the_correction_go(self):
        settlement = self._settlement()
        correction = self._correction(self.leaver, self.paid)
        settlement.action_retail_settle()

        settlement.action_retail_draft()

        self.assertFalse(correction.final_settlement_id)
        self.assertEqual(correction.stage, 'waiting')

    def test_a_deduction_never_taken_is_taken_off_and_given_back_on_undo(self):
        settlement = self._settlement()
        charge = self._deduction(self.leaver, 250.0, date(2026, 9, 25))

        self.assertEqual(settlement.deduction_charge_ids, charge)
        self.assertAlmostEqual(settlement.deductions_amount, 250.0)
        before = settlement.total_amount
        settlement.action_retail_settle()

        self.assertEqual((charge.state, charge.final_settlement_id), ('posted', settlement))
        self.assertAlmostEqual(settlement.total_amount, before)

        settlement.action_retail_draft()
        self.assertEqual((charge.state, charge.final_settlement_id.id), ('approved', False))

    def test_nothing_new_is_recorded_on_somebody_already_settled(self):
        self._settlement().action_retail_settle()

        with self.assertRaisesRegex(UserError, "already settled"):
            self._deduction(self.leaver, 50.0, date(2026, 9, 25))
        with self.assertRaisesRegex(UserError, "already settled"):
            self._correction(self.leaver, self.paid, approve=False)


@tagged('post_install', '-at_install')
class TestFinalSettlementPaid(CorrectionCase):

    def setUp(self):
        super().setUp()
        self.leaver = self._employee(wage=6000.0)
        self.leaver.version_id.sudo().write({'retail_payment_method': 'cash'})

    def _settled(self):
        settlement = self.Settlement.create({
            'employee_id': self.leaver.id, 'last_working_day': LAST_DAY})
        settlement.action_retail_settle()
        return settlement

    def _wizard(self, settlements):
        action = settlements.with_user(self.gm).action_retail_final_approval()
        return self.env[action['res_model']].with_user(self.gm).browse(action['res_id'])

    def _approve(self, settlements):
        wizard = self._wizard(settlements)
        wizard.action_confirm()
        return wizard

    def test_the_general_manager_pays_it_and_its_final_month_on_the_pay_date(self):
        settlement = self._settled()
        self.assertEqual(settlement.retail_pay_state, 'waiting')

        wizard = self._wizard(settlement)
        self.assertEqual(wizard.date, date(2026, 10, 10))
        self.assertEqual((wizard.count, wizard.cash_count), (1, 1))
        self.assertAlmostEqual(wizard.amount, settlement.total_amount)

        wizard.action_confirm()

        self.assertEqual((settlement.retail_pay_state, settlement.retail_paid_method,
                          settlement.retail_paid_by_id), ('paid', 'cash', self.gm))
        payslip = settlement.final_payslip_id
        self.assertEqual((payslip.retail_pay_state, payslip.retail_paid_on),
                         ('paid', date(2026, 10, 10)), "the final month is paid with it")

    def test_a_draft_is_not_paid(self):
        settlement = self.Settlement.create({
            'employee_id': self.leaver.id, 'last_working_day': LAST_DAY})
        self.assertFalse(settlement.retail_pay_state)
        with self.assertRaises(UserError):
            settlement.with_user(self.gm).action_retail_final_approval()

    def test_only_the_general_manager_pays_it(self):
        settlement = self._settled()
        with self.assertRaises(UserError):
            settlement.with_user(self.hr).action_retail_final_approval()

    def test_a_paid_one_is_not_undone_until_the_payment_is_taken_back(self):
        settlement = self._settled()
        self._approve(settlement)

        with self.assertRaisesRegex(UserError, "takes the payment back"):
            settlement.action_retail_draft()
        with self.assertRaisesRegex(UserError, "takes the payment back"):
            settlement.action_retail_cancel()

        action = settlement.with_user(self.gm).action_retail_unpay()
        takeback = self.env[action['res_model']].with_user(self.gm).with_context(
            action['context']).create({'reason': "Paid to the wrong account."})
        takeback.action_confirm()

        self.assertEqual(settlement.retail_pay_state, 'waiting')
        self.assertFalse(settlement.final_payslip_id.retail_paid_on)
        settlement.action_retail_draft()
        self.assertEqual(settlement.state, 'draft')

    def test_the_final_settlements_sheet_is_the_payroll_sheet_with_the_settlement(self):
        settlement = self._settled()
        action = settlement.action_retail_settlement_sheet()
        attachment = self.env['ir.attachment'].browse(int(
            action['url'].split('/web/content/')[1].split('?')[0]))
        self.assertIn("التصفيات", attachment.name)
        self.assertIn("2026-10-10", attachment.name)

        from openpyxl import load_workbook
        book = load_workbook(io.BytesIO(base64.b64decode(attachment.datas)))
        cells = [cell.value for sheet in book for row in sheet.iter_rows() for cell in row
                 if cell.value is not None]
        self.assertIn(self.leaver.name, cells)
        self.assertIn(settlement.total_amount, cells)
        self.assertIn("صافي الشهر الأخير", cells)


@tagged('post_install', '-at_install')
class TestCorrectionPaidWithItsPayslip(CorrectionCase):
    """the November corrections were recorded the day before November was paid.
    A correction of a payslip confirmed and not paid yet is paid with it, by the same final
    approval; one of a payslip already paid still goes on the next."""

    def setUp(self):
        super().setUp()
        self.employee = self._employee(wage=6000.0)
        self.unpaid = self._payslip(self.employee)
        self.unpaid.action_payslip_done()

    def test_it_is_paid_with_the_payslip_and_no_later_one_carries_it(self):
        net = self.unpaid._retail_payable_amount()
        owed = self._correction(self.employee, self.unpaid, 300.0)
        owing = self._correction(self.employee, self.unpaid, 50.0, 'from_employee')

        self.assertEqual((owed.stage, owing.stage), ('with_payslip', 'with_payslip'))
        self.assertAlmostEqual(self.unpaid._retail_payable_amount(), net + 250.0,
                               msg="the final approval pays the net and the corrections")
        following = self._payslip(self.employee, NEXT_FROM, NEXT_TO)
        self.assertFalse(following.retail_adjustment_ids, "not carried a second time")

        self.unpaid._retail_stamp_paid(MONTH_TO, 'cash')

        self.assertEqual(owed.paid_with_payslip_id, self.unpaid)
        self.assertEqual((owed.stage, owing.stage), ('paid', 'paid'))
        self.assertAlmostEqual(self.unpaid._retail_payable_amount(), net + 250.0,
                               msg="what it paid, for the bank letter printed after")
        following.compute_sheet()
        self.assertFalse(following.retail_adjustment_ids)
        with self.assertRaisesRegex(UserError, "another correction the other way"):
            owed.action_cancel()

    def test_one_recorded_after_the_payslip_is_paid_goes_on_the_next(self):
        self.unpaid._retail_stamp_paid(MONTH_TO, 'cash')
        following = self._payslip(self.employee, NEXT_FROM, NEXT_TO)

        correction = self._correction(self.employee, self.unpaid, 300.0)

        self.assertEqual((correction.stage, correction.payslip_id), ('on_payslip', following))

    def test_the_payment_taken_back_it_waits_with_its_payslip_again(self):
        correction = self._correction(self.employee, self.unpaid, 300.0)
        self.unpaid._retail_stamp_paid(MONTH_TO, 'cash')

        self.unpaid._retail_unpay("Paid to the wrong account.")

        self.assertFalse(correction.paid_with_payslip_id)
        self.assertEqual(correction.stage, 'with_payslip')

    def test_nobody_marks_it_paid_by_hand(self):
        correction = self._correction(self.employee, self.unpaid, 300.0)
        with self.assertRaisesRegex(UserError, "approved and cancelled with its buttons"):
            correction.with_user(self.hr).write({'paid_with_payslip_id': self.unpaid.id})

    def test_the_payroll_sheet_shows_it_beside_the_net(self):
        correction = self._correction(self.employee, self.unpaid, 300.0)
        report = self.env['retail.salary.charge.report'].create({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO,
            'scope_kind': 'department', 'department_ids': [(6, 0, self.branch.ids)]})

        row = next(row for rows in report._salary_sheet_rows().values() for row in rows
                   if row['name'] == self.employee.name)

        self.assertAlmostEqual(row['corrections_with'], 300.0)
        self.assertAlmostEqual(row['to_pay'], row['net'] + 300.0)
        self.assertFalse(row['mismatch'], "the payslip's own figures are untouched")
        self.assertIn("تسوية %s" % correction.name, row['notes'])
        content = report._salary_sheet_xlsx()
        self.assertTrue(content)
