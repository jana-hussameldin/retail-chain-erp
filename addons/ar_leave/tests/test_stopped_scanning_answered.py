"""Somebody who stopped scanning costs a day until HR answers the absence, and a day and a half once
the answer is "without permission" -- through the real rebuild, which used to put the day back."""
from datetime import date, datetime, time, timedelta

from odoo import fields
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase

D = date(2026, 11, 23)


@tagged('post_install', '-at_install')
class TestStoppedScanningAnswered(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        branch = self._department(
            "Answered Branch", parent_id=self.env.ref('ar_hr.branches_department').id)
        self.env['retail.branch.policy'].create({
            'department_id': branch.id, 'shift_policy': 'roster'})
        device = self._device(department=branch)
        device.sudo().last_seen = fields.Datetime.now()
        self.employee = self._employee("Answered Worker", department_id=branch.id,
                                       hire_date=date(2026, 1, 1))
        self._enrol(device, '902', self.employee)
        # Worked on the 22nd and the 26th; the three days between name nothing.
        for day in (D - timedelta(days=1), D + timedelta(days=3)):
            self.env['retail.shift.roster'].create({
                'employee_id': self.employee.id, 'date': day,
                'shift_type_id': self.env.ref('ar_attendance.shift_morning_9_6').id})
            self.env['hr.attendance'].create({
                'employee_id': self.employee.id, 'retail_shift_day': day,
                'check_in': datetime.combine(day, time(7)),
                'check_out': datetime.combine(day, time(16))})
        self.Day = self.env['retail.attendance.day'].sudo()
        self._build()
        self.env['retail.absence.review']._retail_sync(employee_ids=self.employee.ids)

    def _build(self):
        self.Day._cron_build_days(employee_ids=self.employee.ids, date_from=D - timedelta(days=1),
                                  date_to=D + timedelta(days=3))

    def _price(self, n):
        day = self.Day.search([('employee_id', '=', self.employee.id),
                               ('date', '=', D + timedelta(days=n))])
        self.assertTrue(day.stopped_scanning)
        return day.deduction_days

    def _review(self, n):
        return self.env['retail.absence.review'].search([
            ('employee_id', '=', self.employee.id), ('date', '=', D + timedelta(days=n))])

    def test_the_answer_sets_the_price_and_every_rebuild_keeps_it(self):
        self.assertEqual([self._price(n) for n in range(3)], [1.0] * 3)
        for n, answer in ((0, 'unexcused'), (1, 'permission')):
            review = self._review(n)
            review.write({'classification': answer, 'reason': "Asked the branch"})
            review.action_approve()
        for _again in range(2):
            self.assertEqual([self._price(n) for n in range(3)], [1.5, 1.0, 1.0])
            self._build()

    def test_refusing_and_reopening_price_the_day_at_once(self):
        review = self._review(0)
        review.write({'refusal_reason': "The branch did not know"})
        review.action_refuse()
        self.assertEqual([self._price(n) for n in range(3)], [1.5, 1.0, 1.0])
        review.action_reset()
        self.assertEqual([self._price(n) for n in range(3)], [1.0] * 3)
