"""«وقت متمم» on the payslip: the month's المتمم minutes at basic / 30 / full-day hours / 60
. HR's form 4: 73 minutes of a basic of 11,625 is 52.38."""
import json
from datetime import date
from itertools import count
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

from odoo.addons.ar_payroll.models.hr_payslip import FIGURES_ADDED_SINCE

_SERIAL = count(1)


@tagged('post_install', '-at_install')
class TestMotammemPay(TransactionCase):

    def setUp(self):
        super().setUp()
        self.structure = self.env.ref('ar_payroll.structure_retail')
        n = next(_SERIAL)
        self.employee = self.env['hr.employee'].create({
            'retail_insurance_status': 'uninsured', 'name': "Motammem Pay %s" % n,
            'private_phone': '01012345678', 'identification_id': '29801130%06d' % n,
        })
        self.employee.sudo().write({'wage': 11625.0, 'contract_date_start': date(2024, 1, 1),
                                    'struct_id': self.structure.id})
        self.Day = self.env['retail.attendance.day'].sudo()

    def _day(self, day, minutes, **values):
        return self.Day.create({'employee_id': self.employee.id, 'date': day, 'state': 'ok',
                                'motammem_minutes': minutes, **values})

    def _payslip(self, date_from=date(2026, 9, 21), date_to=date(2026, 10, 20)):
        return self.env['hr.payslip'].create({
            'employee_id': self.employee.id, 'date_from': date_from, 'date_to': date_to,
            'contract_id': self.employee.sudo().version_id.id, 'struct_id': self.structure.id})

    def _line(self, slip, code):
        return sum(slip.line_ids.filtered(lambda line: line.code == code).mapped('total'))

    def test_form_4_seventy_three_minutes_of_11625_is_52_38(self):
        self._day(date(2026, 10, 10), 22)
        self._day(date(2026, 10, 12), 42)
        self._day(date(2026, 10, 18), 9)
        self._day(date(2026, 9, 20), 500)             # the cycle before: not this payslip's
        self._day(date(2026, 10, 21), 500)            # the cycle after
        slip = self._payslip()

        self.assertEqual(slip.retail_motammem_minutes, 73)
        self.assertAlmostEqual(slip.retail_motammem_amount, 52.38, places=2)
        slip.compute_sheet()
        self.assertAlmostEqual(self._line(slip, 'MOTAMMEM'), -52.38, places=2)
        self.assertAlmostEqual(self._line(slip, 'NET'), 11625 - 52.38, places=2)
        self.assertEqual(slip._retail_report_figures()['lateness'], 52.38,
                         "the report's lateness column is «التأخير والمتمم»")

    def test_eight_hours_for_an_accountant(self):
        self.employee.job_id = self.env['hr.job'].create(
            {'name': "Motammem Pay Accountant", 'retail_full_day_hours': 8})
        self._day(date(2026, 10, 10), 73)
        self.assertAlmostEqual(self._payslip().retail_motammem_amount,
                               round(73 * 11625 / 30 / 8 / 60, 2), places=2)

    def test_outside_the_five_day_penalty_cap(self):
        self._day(date(2026, 10, 10), 540 * 6)        # six days' worth of minutes
        slip = self._payslip()
        self.assertEqual(slip.retail_disciplinary_amount, 0.0)
        self.assertEqual(slip.retail_penalty_cap_relief, 0.0)
        self.assertAlmostEqual(slip.retail_motammem_amount, 6 * 11625 / 30, places=2)

    def test_no_minutes_no_line(self):
        slip = self._payslip()
        slip.compute_sheet()
        self.assertFalse(slip.line_ids.filtered(lambda line: line.code == 'MOTAMMEM'))

    def test_one_query_however_many_days(self):
        """Summed by the database, not read a day at a time."""
        slip = self._payslip()
        first, last = slip._retail_employed_span()
        self._day(date(2026, 10, 1), 20)
        self.env.flush_all()
        with self.assertQueryCount(1):
            self.assertEqual(slip._retail_motammem_minutes(first, last), 20)
        for day in range(2, 20):
            self._day(date(2026, 10, day), 20)
        self.env.flush_all()
        with self.assertQueryCount(1):
            self.assertEqual(slip._retail_motammem_minutes(first, last), 19 * 20)

    def test_a_waived_day_charges_no_motammem(self):
        """HR's waiver takes the day off the payslip, its time not worked with it, as it does for
        the other deductions."""
        waived = self._day(date(2026, 10, 10), 40, state='deduction', deduction_days=0.25,
                           late_arrival=True, late_minutes=30, early_leave_minutes=40,
                           excess_minutes=30)
        self._day(date(2026, 10, 11), 22)
        self.env['retail.deduction.waiver'].create(
            {'day_id': waived.id, 'reason': "Sent out by the branch manager"})
        slip = self._payslip()
        self.assertEqual(slip.retail_motammem_minutes, 22)
        self.assertEqual(slip._retail_motammem_days().mapped('date'), [date(2026, 10, 11)])

    def test_an_old_waived_early_leave_is_not_called_lateness(self):
        """A day judged, its early leave on the ladder: it is 'early', not
        «تأخير»."""
        early = self._day(date(2026, 10, 12), 0, state='deduction', deduction_days=0.25,
                          late_minutes=5, early_leave_minutes=40, excess_minutes=40)
        both = self._day(date(2026, 10, 13), 0, state='deduction', deduction_days=0.25,
                         late_arrival=True, late_minutes=30, early_leave_minutes=40,
                         excess_minutes=70)
        late = self._day(date(2026, 10, 14), 40, state='deduction', deduction_days=0.25,
                         late_arrival=True, late_minutes=30, early_leave_minutes=40,
                         excess_minutes=30)
        self.assertEqual([early._retail_ladder_sides(), both._retail_ladder_sides(),
                          late._retail_ladder_sides()], ['early', 'both', 'late'])

    def test_the_open_month_stamp_counts_a_day_of_motammem_alone(self):
        self._day(date(2026, 10, 10), 22)
        slip = self._payslip()
        self.assertEqual(slip._retail_open_deduction_day_count(), 1)
        self.assertFalse(slip.retail_deduction_month_closed)

    def test_a_payslip_confirmed_before_motammem_reads_none(self):
        """Its recorded figures lack the field: 0, not today's minutes recomputed on every read."""
        self._day(date(2026, 10, 10), 22)
        slip = self._payslip()
        slip.compute_sheet()
        slip.action_payslip_done()
        recorded = dict(slip.retail_confirmed_figures)
        for name in FIGURES_ADDED_SINCE:
            recorded.pop(name)
        self.env.flush_all()
        self.env.cr.execute("UPDATE hr_payslip SET retail_confirmed_figures = %s WHERE id = %s",
                            (json.dumps(recorded), slip.id))
        slip.invalidate_recordset()
        with patch.object(type(slip), '_retail_pay', side_effect=AssertionError("live")):
            self.assertEqual(slip.retail_motammem_minutes, 0)
            self.assertEqual(slip.retail_manual_day_days, 0.0)

    def test_the_statement_and_the_regulation_check_show_it(self):
        self._day(date(2026, 10, 10), 22)
        self._day(date(2026, 10, 12), 51)
        slip = self._payslip()
        slip.compute_sheet()
        label = "Deductions match the judged attendance days"
        checks = {name: (ok, detail) for name, ok, detail in slip._retail_regulation_checks()}
        self.assertTrue(checks[label][0], checks[label])
        self._day(date(2026, 10, 14), 30)             # judged after the lines were computed
        checks = {name: (ok, detail) for name, ok, detail in slip._retail_regulation_checks()}
        self.assertFalse(checks[label][0])
        self.assertIn('MOTAMMEM', checks[label][1])
        Day = self.env['retail.attendance.day'].sudo()
        days = Day.search([('employee_id', '=', self.employee.id)], order='date')
        details = self.env['retail.salary.charge.report']._statement_details(
            slip, days, slip.retail_daily_rate, {})
        self.assertEqual(len(details['MOTAMMEM']), 3)
        self.assertIn('51', details['MOTAMMEM'][1])
