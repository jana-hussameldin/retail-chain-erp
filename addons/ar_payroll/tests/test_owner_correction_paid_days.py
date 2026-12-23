"""Scans moved to the person they belong to re-judge both people's days (ar_attendance, the scan
owner correction), so a day a confirmed payslip already paid stops the move, as it stops a
leave, a review, a waiver and HR's decision on the day: the payslip kept the old deduction and
the day said another, or the new owner's day was paid twice."""
from datetime import date

from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_audit_2026_10_26 import AuditCase


@tagged('post_install', '-at_install')
class TestOwnerCorrectionPaidDays(AuditCase):

    def setUp(self):
        super().setUp()
        self.khaled = self._employee(wage=6000.0)
        self.ali = self._employee(wage=6000.0)
        self.device = self.env['retail.biometric.device'].create({
            'name': "Paid Days Terminal", 'serial_number': 'PAIDDAYS01',
            'department_id': self.branch.id})
        self.Enrolment = self.env['retail.device.enrolment']
        self.Enrolment.create({'device_id': self.device.id, 'device_user_id': '60112',
                               'employee_id': self.khaled.id})
        self.scan = self.env['retail.attendance.punch'].create({
            'device_id': self.device.id, 'device_user_id': '60112',
            'punch_time': '2026-08-25 07:00:00'})
        self.assertEqual(self.scan.employee_id, self.khaled)

    def _plan(self):
        return self.Enrolment._retail_owner_plan(self.device, '60112', self.ali,
                                                     date(2026, 8, 25))

    def test_a_day_a_confirmed_payslip_paid_stops_the_move(self):
        self.assertFalse(self._plan()['refusal'])
        self._payslip(self.khaled).action_payslip_done()

        self.assertIn("already confirmed", self._plan()['refusal'])
        with self.assertRaises(UserError):
            self.Enrolment._retail_move_scans(self.device, '60112', self.ali,
                                                  date(2026, 8, 25))
        self.assertEqual(self.scan.employee_id, self.khaled)

    def test_the_new_owners_paid_day_stops_it_too(self):
        self._payslip(self.ali).action_payslip_done()
        self.assertIn(self.ali.name, self._plan()['refusal'])
