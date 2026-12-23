"""A change of overtime multiplier never reaches back into overtime a payslip has already paid.

Overtime still waiting to be paid follows the rule in force. Overtime a confirmed payslip has
already paid is money that has left, and re-stamping it would make the payslip disagree with the
attendance it was paid from.

The multiplier is pinned here and the
fixtures are stamped at one ordinary hour, so the tests do not move when the default does. The
re-judging window is pinned too: the fixtures carry fixed dates, and the window follows the clock.
"""
from datetime import date, datetime, timedelta
from unittest.mock import patch

from odoo.tests import tagged
from odoo.tools import convert_file

from .test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase

BASE = round(5200.0 / 30 / 9, 4)


@tagged('post_install', '-at_install')
class TestOvertimeRestampLeavesPaidMonthsAlone(PayrollCase):

    def setUp(self):
        super().setUp()
        self.env['ir.config_parameter'].sudo().set_param('ar_attendance.overtime_multiplier', '1.5')
        Day = type(self.env['retail.attendance.day'])
        if hasattr(Day, '_retail_live_floor'):
            floor = patch.object(Day, '_retail_live_floor', lambda self: date(2026, 7, 21))
            floor.start()
            self.addCleanup(floor.stop)

    def _approved_overtime_at_one(self, employee, shift_day):
        """Approved overtime as the 1x rule stamped it: three hours at the base rate."""
        start = datetime.combine(shift_day, datetime.min.time()) + timedelta(hours=6)
        record = self.env['hr.attendance'].sudo().create({
            'employee_id': employee.id,
            'check_in': start,
            'check_out': start + timedelta(hours=12),
        })
        record.write({
            'retail_shift_day': shift_day,
            'retail_overtime_state': 'approved',
            'retail_overtime_hours': 3.0,
            'retail_overtime_base_hours': 9.0,
            'retail_overtime_rate': BASE,
            'retail_overtime_multiplier': 1.0,
            'retail_overtime_amount': 3.0 * BASE,
        })
        return record

    def test_overtime_inside_a_confirmed_payslip_keeps_the_rate_it_was_paid_at(self):
        employee = self._employee(wage=5200.0)
        paid = self._approved_overtime_at_one(employee, MONTH_FROM + timedelta(days=3))
        payslip = self._payslip(employee)
        payslip.action_payslip_done()
        paid_rate, paid_amount = paid.retail_overtime_rate, paid.retail_overtime_amount

        self.env['hr.attendance']._retail_restamp_overtime_multiplier()

        self.assertEqual(paid.retail_overtime_rate, paid_rate,
                         "overtime a confirmed payslip already paid was re-stamped")
        self.assertEqual(paid.retail_overtime_amount, paid_amount)
        self.assertEqual(paid.retail_overtime_multiplier, 1.0)

    def test_overtime_outside_any_confirmed_payslip_follows_the_new_rule(self):
        employee = self._employee(wage=5200.0)
        self._payslip(employee).action_payslip_done()
        waiting = self._approved_overtime_at_one(employee, MONTH_TO + timedelta(days=5))

        self.env['hr.attendance']._retail_restamp_overtime_multiplier()

        # The re-stamp recomputes from the salary, so it can differ from the rounded BASE in the last place.
        self.assertAlmostEqual(waiting.retail_overtime_rate, BASE * 1.5, places=3)
        self.assertEqual(waiting.retail_overtime_multiplier, 1.5)
        self.assertEqual(waiting.retail_overtime_state, 'approved')

    def test_a_cancelled_payslip_does_not_protect_its_month(self):
        """Only money that left is settled. A cancelled payslip paid nothing."""
        employee = self._employee(wage=5200.0)
        record = self._approved_overtime_at_one(employee, MONTH_FROM + timedelta(days=4))
        payslip = self._payslip(employee)
        payslip.action_payslip_cancel()
        self.assertEqual(payslip.state, 'cancel')

        self.env['hr.attendance']._retail_restamp_overtime_multiplier()

        self.assertEqual(record.retail_overtime_multiplier, 1.5)

    def test_an_open_payslip_carries_the_restamped_overtime_after_the_upgrade(self):
        """The upgrade re-stamped after it had recomputed every open payslip, so an open payslip
        kept the old overtime line until something touched it. Three hours at BASE x 1.5."""
        employee = self._employee(wage=5200.0)
        self._approved_overtime_at_one(employee, MONTH_FROM + timedelta(days=3))
        payslip = self._payslip(employee)
        self.assertAlmostEqual(self._lines(payslip)['OT'], round(3.0 * BASE, 2), places=2)

        convert_file(self.env, 'ar_payroll', 'data/retail_salary_structure.xml', {},
                     mode='update')

        self.assertAlmostEqual(self._lines(payslip)['OT'], round(3.0 * BASE * 1.5, 2), places=2)
