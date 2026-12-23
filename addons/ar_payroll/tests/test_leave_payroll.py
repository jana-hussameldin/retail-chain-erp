"""Leave reaching pay: unpaid leave is not paid, sick leave is paid 75/85/0 over the leave year
(work regulation clause 12), and unused annual leave HR decided to pay in cash is added once."""
from datetime import date, timedelta
from itertools import count

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged

_SERIAL = count(1)


@tagged('post_install', '-at_install')
class TestLeavePayroll(TransactionCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self.env['hr.department'].create({'name': "Leave Pay Branch",
                                                        'parent_id': root.id})
        self.structure = self.env.ref('ar_payroll.structure_retail')
        self._hire()

    def _hire(self):
        n = next(_SERIAL)
        self.employee = self.env['hr.employee'].create({
            'name': "Leave Pay Person %s" % n, 'department_id': self.branch.id,
            'retail_insurance_status': 'uninsured', 'private_phone': '01012345678',
            'identification_id': '29701019%06d' % n,
        })
        self.employee.sudo().write({
            'wage': 9000.0, 'contract_date_start': date(2020, 1, 1),
            'struct_id': self.structure.id, 'hire_date': date(2020, 1, 1)})

    def _leave(self, xmlid, start, end, with_document=False):
        values = {'employee_id': self.employee.id,
                  'holiday_status_id': self.env.ref(xmlid).id,
                  'request_date_from': start, 'request_date_to': end, 'state': 'validate'}
        if xmlid == 'ar_leave.leave_type_unpaid':
            values['retail_unpaid_reason'] = 'personal'
        if with_document:
            attachment = self.env['ir.attachment'].create({'name': 'report.pdf',
                                                           'datas': 'cmVwb3J0'})
            values['supported_attachment_ids'] = [(6, 0, attachment.ids)]
        return self.env['hr.leave'].sudo().with_context(leave_skip_state_check=True).create(
            values)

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

    def test_unpaid_leave_days_are_not_paid(self):
        # A 30-day month, 21 September to 20 October, where the days kept are 30 less the unpaid
        # ones (test_a_month_with_unpaid_leave_pays_the_days_kept).
        slip = self._payslip_for(date(2026, 9, 21), date(2026, 10, 20))
        net_before = slip.retail_net_amount
        self._leave('ar_leave.leave_type_unpaid', date(2026, 10, 5), date(2026, 10, 6))
        slip.invalidate_recordset()
        slip.compute_sheet()
        self.assertEqual(slip.retail_unpaid_leave_days, 2.0)
        self.assertAlmostEqual(slip.retail_unpaid_leave_amount,
                               round(2 * slip.retail_daily_rate, 2), places=2)
        self.assertAlmostEqual(self._line(slip, 'UNPAID'), -slip.retail_unpaid_leave_amount,
                               places=2)
        self.assertAlmostEqual(slip.retail_net_amount,
                               net_before - slip.retail_unpaid_leave_amount, places=2)

    def test_unpaid_leave_counts_every_day_it_covers_friday_included(self):
        """A day is the wage over 30, so the days it is taken from are
        calendar days: Thursday 1 to Saturday 3 October is three days, Friday among them --
        9,000 / 30 x 3 = 900. Over working days the Friday was free and a week cost six days."""
        self._leave('ar_leave.leave_type_unpaid', date(2026, 10, 1), date(2026, 10, 3))
        slip = self._payslip_for(date(2026, 9, 21), date(2026, 10, 20))
        self.assertEqual(slip.retail_unpaid_leave_days, 3.0)
        self.assertAlmostEqual(slip.retail_unpaid_leave_amount, 900.0, places=2)

    def test_an_advance_gives_way_to_unpaid_leave_and_is_still_owed(self):
        """Review (PAY-3): the net floor ran before unpaid leave was taken off. A month
        of unpaid leave took the advance whole and then went below zero, refused for a recovery
        charge that did not exist. Applied last, the advance gives way and stays owed."""
        self._leave('ar_leave.leave_type_unpaid', date(2026, 7, 21), date(2026, 8, 20))
        advance = self.env['retail.salary.charge'].sudo().create({
            'employee_id': self.employee.id, 'charge_type': 'advance', 'reason_type': 'advance',
            'reason': "Advance.", 'amount': 900.0, 'date': date(2026, 7, 25)})
        advance.state = 'approved'

        slip = self._payslip()

        self.assertAlmostEqual(slip.retail_net_amount, 0.0)
        self.assertAlmostEqual(slip.retail_advance_amount, 0.0, msg="nothing was paid")

        # Owed once the month is confirmed too: repayments are written then, so an unconfirmed
        # payslip proves nothing about it.
        slip.action_payslip_done()
        self.assertFalse(self.env['retail.advance.repayment'].search(
            [('payslip_id', '=', slip.id), ('amount', '>', 0)]))
        self.assertAlmostEqual(advance.residual, 900.0)
        self.assertAlmostEqual(advance._retail_installment_due(date(2026, 9, 20)), 900.0)

    def test_unpaid_leave_over_the_whole_month_is_exactly_thirty_days(self):
        """21 July to 20 August is 31 days. All of it unpaid is the whole wage, not 31/30 of it --
        the basic was never more than 30 days to begin with. The 31 days of leave show as they
        are, and the month's length beside them."""
        self._leave('ar_leave.leave_type_unpaid', date(2026, 7, 21), date(2026, 8, 20))
        slip = self._payslip()
        self.assertEqual(slip.retail_unpaid_leave_days, 31.0)
        self.assertEqual(slip.retail_unpaid_month_days_difference, -1.0)
        self.assertAlmostEqual(slip.retail_unpaid_leave_amount, 9000.0, places=2)

    # ------------------------------------------------------------------ a 30-day month (owner): a
    # day is a thirtieth whatever the month's length, and nothing takes more than the month. With
    # unpaid leave in it, the days kept are what is paid, at most 30.

    def _payslip_for(self, date_from, date_to):
        slip = self.env['hr.payslip'].create({
            'employee_id': self.employee.id, 'date_from': date_from, 'date_to': date_to,
            'contract_id': self.employee.sudo().version_id.id, 'struct_id': self.structure.id,
        })
        slip.compute_sheet()
        return slip

    def test_a_short_month_with_unpaid_leave_pays_the_days_kept(self):
        # 21 February to 20 March 2027 is 28 days: one unpaid day keeps 27, and 27 of them keep
        # the one worked -- 300, not the 900 that 30 less 27 paid.
        self._leave('ar_leave.leave_type_unpaid', date(2027, 3, 1), date(2027, 3, 1))
        slip = self._payslip_for(date(2027, 2, 21), date(2027, 3, 20))
        self.assertEqual(self._basic_days_paid(slip), 27.0)
        self.assertEqual(slip.retail_unpaid_leave_days, 1.0)
        self.assertEqual(slip.retail_unpaid_month_days_difference, 2.0)
        slip.action_payslip_cancel()  # one open payslip a month
        self._leave('ar_leave.leave_type_unpaid', date(2027, 2, 21), date(2027, 2, 28))
        self._leave('ar_leave.leave_type_unpaid', date(2027, 3, 2), date(2027, 3, 19))
        slip = self._payslip_for(date(2027, 2, 21), date(2027, 3, 20))
        self.assertEqual(slip.retail_unpaid_leave_days, 27.0)
        self.assertEqual(slip.retail_unpaid_month_days_difference, 2.0)
        self.assertAlmostEqual(slip.retail_unpaid_leave_amount, 8700.0, places=2)
        self.assertAlmostEqual(slip.retail_net_amount, 300.0, places=2)

    def test_leave_and_absences_never_take_more_than_the_month(self):
        # 15 unpaid days and 16 absent ones (a day each) in a 31-day month: 31 thirtieths were
        # taken, more than the wage, and the payslip could not be confirmed.
        self._leave('ar_leave.leave_type_unpaid', date(2026, 7, 21), date(2026, 8, 4))
        Day = self.env['retail.attendance.day']
        for offset in range(16):
            Day.create({'employee_id': self.employee.id, 'date': date(2026, 8, 5 + offset),
                        'state': 'absent', 'deduction_days': 1.0})
        slip = self._payslip()
        self.assertEqual(slip.retail_unpaid_leave_days, 15.0)
        self.assertEqual(slip.retail_unpaid_month_days_difference, -1.0)
        self.assertLessEqual(slip.retail_unpaid_leave_days
                             + slip.retail_unpaid_month_days_difference
                             + slip.retail_absence_days, 30.0)

    # ------------------------------------------------------------------ the days worked are paid
    # The financial months of 28, 30 and 31 days: 21 February to 20 March 2027, 21 September to
    # 20 October 2026, 21 July to 20 August 2026.
    _MONTHS = ((date(2027, 2, 21), date(2027, 3, 20)),
               (date(2026, 9, 21), date(2026, 10, 20)),
               (date(2026, 7, 21), date(2026, 8, 20)))

    def _basic_days_paid(self, slip):
        """The days of basic the payslip pays, after unpaid leave and absence, in thirtieths."""
        rate = slip.retail_daily_rate
        kept = (slip.retail_basic_amount - slip.retail_unpaid_leave_amount
                - slip.retail_absence_amount)
        return round(kept / rate, 2)

    def _absent(self, day):
        self.env['retail.attendance.day'].create({
            'employee_id': self.employee.id, 'date': day, 'state': 'absent',
            'deduction_days': 1.0})

    def test_one_day_worked_and_the_rest_unpaid_pays_that_day(self):
        """One day worked and the rest of the month on unpaid leave was paid nothing in a 31-day
        month -- the 30 unpaid days took the whole 30 -- and three days in a 28-day one. It is
        paid the one day, whatever the month's length."""
        for (start, end), paid in zip(self._MONTHS, (1.0, 1.0, 1.0)):
            with self.subTest(days=(end - start).days + 1):
                self._hire()
                self._leave('ar_leave.leave_type_unpaid', start, end - timedelta(days=1))
                slip = self._payslip_for(start, end)
                self.assertEqual(self._basic_days_paid(slip), paid)
                self.assertAlmostEqual(slip.retail_net_amount, paid * 300.0, places=2)
                self.assertGreaterEqual(slip.retail_net_amount, 300.0)

    def test_no_day_worked_pays_nothing_and_never_less(self):
        for start, end in self._MONTHS:
            with self.subTest(days=(end - start).days + 1):
                self._hire()
                self._leave('ar_leave.leave_type_unpaid', start, end)
                slip = self._payslip_for(start, end)
                length = (end - start).days + 1
                self.assertEqual(slip.retail_unpaid_leave_days, length)
                self.assertEqual(slip.retail_unpaid_month_days_difference, 30.0 - length)
                self.assertEqual(self._basic_days_paid(slip), 0.0)
                self.assertAlmostEqual(slip.retail_net_amount, 0.0, places=2)

    def test_days_worked_beside_unpaid_leave_and_an_absence_are_paid(self):
        """Five days worked, an unexcused absence, unpaid leave for the rest: the absence takes
        its day once and the five worked are paid, whatever the month's length. A 31-day month
        paid four (its 25 unpaid days and the absence took 26 of the 30), a 28-day one seven."""
        for (start, end), paid in zip(self._MONTHS, (5.0, 5.0, 5.0)):
            length = (end - start).days + 1
            with self.subTest(days=length):
                self._hire()
                worked_from = end - timedelta(days=4)
                absent_on = worked_from - timedelta(days=1)
                self._leave('ar_leave.leave_type_unpaid', start, absent_on - timedelta(days=1))
                self._absent(absent_on)
                slip = self._payslip_for(start, end)
                self.assertEqual(self._basic_days_paid(slip), paid)
                self.assertGreaterEqual(slip.retail_net_amount, 5 * 300.0 - 0.01)
                self.assertLessEqual(slip.retail_net_amount, 9000.0)
                self.assertLessEqual(slip.retail_unpaid_leave_days
                                     + slip.retail_unpaid_month_days_difference
                                     + slip.retail_absence_days, 30.0)

    def test_a_month_with_unpaid_leave_pays_the_days_kept(self):
        """The days neither unpaid nor absent, at most 30: one unpaid day keeps 27 of a 28-day
        month and 29 of a 30-day one; two keep 29 of a 31-day month, where 30 less two paid 28,
        and three keep 28."""
        months = dict(zip((28, 30, 31), self._MONTHS))
        for length, unpaid, paid in ((28, 1, 27.0), (30, 1, 29.0), (31, 2, 29.0), (31, 3, 28.0)):
            with self.subTest(days=length, unpaid=unpaid):
                self._hire()
                start, end = months[length]
                first = start + timedelta(days=10)
                self._leave('ar_leave.leave_type_unpaid', first,
                            first + timedelta(days=unpaid - 1))
                slip = self._payslip_for(start, end)
                self.assertEqual(self._basic_days_paid(slip), paid)
                self.assertAlmostEqual(slip.retail_net_amount, paid * 300.0, places=2)

    def test_the_leave_shows_its_own_days_and_the_month_beside_them(self):
        """The
        unpaid leave days are the leave's own, on the payslip and the salary sheet; the month
        days difference beside them is what the month's length makes of them, and the amount is
        the two together: one day in a 28-day month is +2, two in a 31-day month -1."""
        months = dict(zip((28, 30, 31), self._MONTHS))
        for length, unpaid, difference in ((28, 1, 2.0), (31, 2, -1.0), (30, 1, 0.0)):
            with self.subTest(days=length, unpaid=unpaid):
                self._hire()
                start, end = months[length]
                first = start + timedelta(days=10)
                self._leave('ar_leave.leave_type_unpaid', first,
                            first + timedelta(days=unpaid - 1))
                slip = self._payslip_for(start, end)
                self.assertEqual(slip.retail_unpaid_leave_days, float(unpaid))
                self.assertEqual(slip.retail_unpaid_month_days_difference, difference)
                self.assertAlmostEqual(slip.retail_unpaid_leave_amount,
                                       (unpaid + difference) * 300.0, places=2)
                row = self.env['retail.salary.charge.report'].create({
                    'date_from': start, 'date_to': end, 'scope_kind': 'department',
                    'department_ids': [(6, 0, self.branch.ids)]})._salary_sheet_row(slip)
                self.assertEqual(row['unpaid_days'], float(unpaid))
                self.assertEqual(row['unpaid_month_diff'], difference)
                self.assertAlmostEqual(row['unpaid'], (unpaid + difference) * 300.0, places=2)
                self.assertFalse(row['mismatch'])

    def test_a_normal_month_pays_the_whole_wage(self):
        for start, end in self._MONTHS:
            with self.subTest(days=(end - start).days + 1):
                self._hire()
                slip = self._payslip_for(start, end)
                self.assertEqual(slip.retail_unpaid_leave_days, 0.0)
                self.assertAlmostEqual(slip.retail_basic_amount, 9000.0, places=2)
                self.assertAlmostEqual(slip.retail_net_amount, 9000.0, places=2)

    def test_leave_after_the_last_day_is_not_deducted_from_a_leaver(self):
        """The basic stops at the last day, so the unpaid and sick days after it are not this
        person's to lose: only those inside the employment count."""
        slip = self._payslip()
        self._leave('ar_leave.leave_type_unpaid', date(2026, 8, 3), date(2026, 8, 7))
        self._leave('ar_leave.leave_type_sick', date(2026, 8, 10), date(2026, 8, 12))
        slip.invalidate_recordset()
        slip.compute_sheet()
        unpaid_before = slip.retail_unpaid_leave_days
        self.assertGreater(unpaid_before, 1.0)
        self.assertTrue(slip.retail_sick_leave_days)

        self.employee.sudo().departure_date = date(2026, 8, 3)
        slip.invalidate_recordset()
        slip.compute_sheet()
        self.assertEqual(slip.retail_unpaid_leave_days, 1.0, "3 August only")
        self.assertEqual(slip.retail_sick_leave_days, 0.0)

    def test_the_first_90_days_of_sick_leave_are_paid_at_75_percent(self):
        self._leave('ar_leave.leave_type_sick', date(2026, 8, 3), date(2026, 8, 5),
                    with_document=True)
        slip = self._payslip()
        self.assertAlmostEqual(slip.retail_sick_leave_amount,
                               round(slip.retail_sick_leave_days * 0.25
                                     * slip.retail_daily_rate, 2), places=2)

    def test_sick_days_still_charged_as_absent_are_not_charged_again(self):
        """(#36): sick leave approved after its month closed leaves the days
        locked absent at a day and a half. The payslip charged them as absences and again as
        sick pay's unpaid share; HR's settlement assumes the absence alone."""
        for offset in range(3):
            self._absent_and_a_half(date(2026, 8, 3 + offset))
        self._leave('ar_leave.leave_type_sick', date(2026, 8, 3), date(2026, 8, 5),
                    with_document=True)
        slip = self._payslip()
        self.assertEqual(slip.retail_sick_leave_days, 0.0)
        self.assertEqual(slip.retail_sick_leave_amount, 0.0)
        self.assertEqual(slip.retail_absence_days, 4.5, "the absence stands, once")

    def _absent_and_a_half(self, day):
        self.env['retail.attendance.day'].create({
            'employee_id': self.employee.id, 'date': day, 'state': 'absent',
            'deduction_days': 1.5})

    def test_sick_leave_after_90_days_is_paid_at_85_percent(self):
        # 100 calendar days of sick leave in the leave year before the payslip period: the next
        # day falls in the second tier, 85% paid.
        self._leave('ar_leave.leave_type_sick', date(2026, 1, 1), date(2026, 4, 10),
                    with_document=True)
        self._leave('ar_leave.leave_type_sick', date(2026, 8, 3), date(2026, 8, 3),
                    with_document=True)
        slip = self._payslip()
        self.assertEqual(slip.retail_sick_leave_days, 1.0)
        self.assertAlmostEqual(slip.retail_sick_leave_amount,
                               round(0.15 * slip.retail_daily_rate, 2), places=2)

    def test_1_january_does_not_restart_the_sick_days(self):
        """The annual balance is renewed on 1 January; the sick days are still
        counted over the year of service."""
        self.employee.sudo().hire_date = date(2020, 7, 1)
        self._leave('ar_leave.leave_type_sick', date(2026, 9, 1), date(2026, 12, 9),
                    with_document=True)
        slip = self.env['hr.payslip'].new({'employee_id': self.employee.id})
        self.assertEqual(slip._retail_sick_share_unpaid(date(2027, 1, 5)), 0.15)
        self.assertEqual(slip._retail_sick_share_unpaid(date(2027, 7, 1)), 0.25)

    def test_sick_leave_after_180_days_is_unpaid(self):
        # 190 calendar days of sick leave in the leave year before the period: both tiers used.
        self._leave('ar_leave.leave_type_sick', date(2026, 1, 1), date(2026, 7, 9),
                    with_document=True)
        self._leave('ar_leave.leave_type_sick', date(2026, 8, 3), date(2026, 8, 3),
                    with_document=True)
        slip = self._payslip()
        self.assertEqual(slip.retail_sick_leave_days, 1.0)
        self.assertAlmostEqual(slip.retail_sick_leave_amount,
                               round(slip.retail_daily_rate, 2), places=2)

    def test_an_insured_employee_can_be_paid_in_full_and_repay_from_insurance(self):
        """Owner: a benefit, off by default -- full pay through sick leave for an
        insured employee, owed back from the social insurance compensation."""
        # The leave rebuilds the month, and with no roster its other days come back with no shift
        # and no fingerprint, which holds the payslip (test_unjudged_days). Not fingerprinted,
        # the person is paid, and what is tested is the sick pay.
        self.employee.sudo().retail_fingerprint_mode = 'none'
        self.employee.sudo().retail_insurance_status = 'insured'
        self.employee.sudo().version_id.retail_insurance_wage = 5000.0
        self.employee.company_id.retail_sick_full_pay_insured = True
        self._leave('ar_leave.leave_type_sick', date(2026, 8, 3), date(2026, 8, 5),
                    with_document=True)
        slip = self._payslip()
        self.assertEqual(slip.retail_sick_leave_amount, 0.0, "paid in full")
        self.assertGreater(slip.retail_sick_refund_due, 0.0)
        slip.action_payslip_done()
        refund = self.env['retail.sick.refund'].search([('payslip_id', '=', slip.id)])
        self.assertEqual(refund.amount, slip.retail_sick_refund_due)
        self.assertEqual(refund.state, 'due')

    def test_cancelling_the_payslip_takes_its_sick_refund_with_it(self):
        """A cancelled payslip advanced nothing, so the employee owes nothing back for it."""
        # The leave rebuilds the month, and with no roster its other days come back with no shift
        # and no fingerprint, which holds the payslip (test_unjudged_days). Not fingerprinted,
        # the person is paid, and what is tested is the sick pay.
        self.employee.sudo().retail_fingerprint_mode = 'none'
        self.employee.sudo().retail_insurance_status = 'insured'
        self.employee.sudo().version_id.retail_insurance_wage = 5000.0
        self.employee.company_id.retail_sick_full_pay_insured = True
        self._leave('ar_leave.leave_type_sick', date(2026, 8, 3), date(2026, 8, 5),
                    with_document=True)
        slip = self._payslip()
        slip.action_payslip_done()
        Refund = self.env['retail.sick.refund']
        self.assertTrue(Refund.search([('payslip_id', '=', slip.id)]))
        self.env['ir.config_parameter'].sudo().set_param('payroll.allow_cancel_payslips', 'True')

        slip.action_payslip_cancel()

        self.assertFalse(Refund.search([('payslip_id', '=', slip.id)]))

    def test_unused_leave_paid_in_cash_is_added_once(self):
        record = self.env['retail.leave.carryover'].create({
            'employee_id': self.employee.id, 'year_start': date(2025, 1, 1),
            'year_end': date(2025, 12, 31), 'next_year_start': date(2026, 1, 1),
            'days': 3.0, 'decision': 'cash', 'state': 'decided'})
        slip = self._payslip()
        self.assertAlmostEqual(slip.retail_leave_cash_amount,
                               round(3 * slip.retail_daily_rate, 2), places=2)
        self.assertAlmostEqual(self._line(slip, 'LEAVE_CASH'), slip.retail_leave_cash_amount,
                               places=2)
        slip.action_payslip_done()
        self.assertTrue(record.paid)
        self.assertEqual(record.payslip_id, slip)

    def test_hr_cannot_repoint_a_paid_carryover_at_another_payslip(self):
        """Cancelling a payslip unpays the carryovers pointing at it: repointing a paid one at a
        payslip later cancelled would pay its days a second time."""
        record = self.env['retail.leave.carryover'].create({
            'employee_id': self.employee.id, 'year_start': date(2025, 1, 1),
            'year_end': date(2025, 12, 31), 'next_year_start': date(2026, 1, 1),
            'days': 3.0, 'decision': 'cash', 'state': 'decided'})
        slip = self._payslip()
        slip.action_payslip_done()
        self.assertEqual(record.payslip_id, slip)
        other = self.env['hr.payslip'].create({
            'employee_id': self.employee.id,
            'date_from': date(2026, 8, 21), 'date_to': date(2026, 9, 20),
            'contract_id': self.employee.sudo().version_id.id, 'struct_id': self.structure.id})
        hr = new_test_user(self.env, login='rc_leave_pay_hr', groups='hr.group_hr_user')
        with self.assertRaises(UserError):
            record.with_user(hr).write({'payslip_id': other.id})
        with self.assertRaises(UserError):
            record.with_user(hr).write({'payslip_id': False})
        self.assertEqual(record.payslip_id, slip)
        self.assertTrue(record.paid)

    def test_leave_cash_is_taxed_for_what_it_adds_to_the_year_not_as_monthly_pay(self):
        """Paid once, so taxed once: the year's tax with it less the year's tax
        without it -- never the month annualised, which read 20 days' cash as 12 months of it."""
        from odoo.addons.ar_payroll.models.retail_payroll_law import (
            PERSONAL_EXEMPTION, annual_income_tax, monthly_income_tax,
            monthly_income_tax_grossed_up)
        # 15,000 a month is 160,000 a year after the exemption, in the 20% bracket; 20 days'
        # cash adds 10,000 and stays there. Annualised with the month it read 280,000 and
        # crossed into 22.5% -- the difference this test exists for.
        self.employee.sudo().wage = 15000.0
        base = self._payslip()
        salary = base.retail_taxable_amount
        settings = base._retail_settings()
        base.action_payslip_cancel()  # one open payslip a month
        self.env['retail.leave.carryover'].create({
            'employee_id': self.employee.id, 'year_start': date(2025, 1, 1),
            'year_end': date(2025, 12, 31), 'next_year_start': date(2026, 1, 1),
            'days': 20.0, 'decision': 'cash', 'state': 'decided'})
        for gross_up in (False, True):
            settings.retail_tax_gross_up = gross_up
            slip = self._payslip()
            cash = slip.retail_leave_cash_amount
            self.assertTrue(cash)
            self.assertAlmostEqual(slip.retail_taxable_amount, salary + cash, places=2)
            naive = (monthly_income_tax_grossed_up if gross_up else monthly_income_tax)(
                salary + cash)
            self.assertLess(slip.retail_income_tax, naive, gross_up)
            if not gross_up:
                year = salary * 12 - PERSONAL_EXEMPTION
                expected = monthly_income_tax(salary) + round(
                    annual_income_tax(year + cash) - annual_income_tax(year), 2)
                self.assertAlmostEqual(slip.retail_income_tax, expected, places=2)
            self.assertAlmostEqual(abs(self._line(slip, 'TAX')), slip.retail_income_tax,
                                   places=2)
            slip.action_payslip_cancel()  # one open payslip a month
