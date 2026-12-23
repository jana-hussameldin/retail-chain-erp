"""The upgrade back to a day and a half for an absence without permission judges
the months since 21 November 2026 again, and leaves confirmed payslips as they are."""
import importlib.util
from datetime import date

from odoo.tests import tagged
from odoo.tools.misc import file_path

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase
from odoo.addons.ar_attendance.tests.test_absence import AbsenceSetup


@tagged('post_install', '-at_install')
class TestAbsencePriceOpenMonth(AbsenceSetup, RetailAttendanceCase):

    def _absent_at_one_day(self, employee, day):
        self.Roster.create({'employee_id': employee.id, 'date': day,
                            'shift_type_id': self.shift.id})
        self.Day._cron_build_days(employee_ids=employee.ids)
        record = self.Day.search([('employee_id', '=', employee.id), ('date', '=', day)])
        self.assertEqual(record.state, 'absent')
        record.write({'state': 'absent', 'deduction_days': 1.0})
        return record

    def test_open_days_move_to_a_day_and_a_half_and_paid_ones_stay(self):
        paid_person = self._employee(name="Price Paid", badge=False)
        paid_person.department_id = self.branch
        self._enrol(self.device, 'D2', paid_person)
        open_day = self._absent_at_one_day(self.employee, date(2026, 11, 23))
        paid = self._absent_at_one_day(paid_person, date(2026, 11, 23))
        slip = self.env['hr.payslip'].create({
            'employee_id': paid_person.id, 'date_from': date(2026, 11, 21),
            'date_to': date(2026, 12, 20)})
        self.env.flush_all()
        self.env.cr.execute("UPDATE hr_payslip SET state = 'done' WHERE id = %s", (slip.id,))
        self.env.invalidate_all()

        path = file_path('ar_payroll/migrations/19.0.1.68.0/post-absence_day_and_a_half.py')
        spec = importlib.util.spec_from_file_location('absence_day_and_a_half', path)
        script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(script)
        script.migrate(self.env.cr, '19.0.1.67.0')
        self.env.invalidate_all()

        self.assertEqual(open_day.deduction_days, 1.5)
        self.assertEqual(paid.deduction_days, 1.0, "a confirmed payslip paid it at one day")

    def test_the_regulation_check_prices_each_kind_of_absence(self):
        price = self.env['hr.payslip']._retail_absence_price
        unexcused = self.Day.create({
            'employee_id': self.employee.id, 'date': date(2026, 11, 24), 'state': 'absent',
            'deduction_days': 1.5})
        stopped = self.Day.create({
            'employee_id': self.employee.id, 'date': date(2026, 11, 25), 'state': 'absent',
            'deduction_days': 1.0, 'stopped_scanning': True})
        self.assertEqual(price(unexcused), 1.5)
        self.assertEqual(price(stopped), 1.0, "stopped scanning, not decided: the day alone")
        review = self.env['retail.absence.review'].sudo().create({'day_id': stopped.id})
        review.write({'state': 'approved', 'outcome': 'unexcused'})
        self.assertEqual(price(stopped), 1.5, "HR answered the review: without permission")
        review.unlink()
        stopped.write({'hr_decision': 'unexcused'})
        self.assertEqual(price(stopped), 1.5, "HR decided it without permission")
