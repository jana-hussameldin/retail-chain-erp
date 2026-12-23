"""Somebody on a working terminal who has not scanned for a week."""
from datetime import timedelta

from odoo import fields
from odoo.tests import tagged

from odoo.addons.ar_attendance.models.retail_no_scans import NO_SCAN_DAYS
from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestNoScans(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.today = fields.Date.context_today(self.env['hr.employee'])
        self.branch = self._department("No Scans Branch")
        self.device = self._device(department=self.branch)
        self.device.sudo().last_seen = fields.Datetime.now()
        self.person = self._employee("Quiet Person", department_id=self.branch.id,
                                     hire_date=self.today - timedelta(days=60))
        enrolment = self._enrol(self.device, '701', self.person)
        self.env.cr.execute("UPDATE retail_device_enrolment SET create_date = %s WHERE id = %s",
                            [fields.Datetime.now() - timedelta(days=30), enrolment.id])
        enrolment.invalidate_recordset(['create_date'])

    def _listed(self):
        return self.person in self.env['hr.employee']._retail_no_scans()

    def test_a_week_without_a_scan_is_listed(self):
        self._punch(self.device, '701', fields.Datetime.now() - timedelta(days=NO_SCAN_DAYS + 2),
                    employee_id=self.person.id)
        self.assertTrue(self._listed())
        task = next(t for t in self.env['retail.task.board']._retail_tasks()
                    if t['key'] == 'no_scans')
        self.assertIn(self.person.id, task['domain'][0][2])

    def test_a_scan_inside_the_week_is_not(self):
        self._punch(self.device, '701', fields.Datetime.now() - timedelta(days=2),
                    employee_id=self.person.id)
        self.assertFalse(self._listed())

    def test_no_fingerprint_and_a_silent_terminal_are_not(self):
        self.person.no_fingerprint_expected = True
        self.assertFalse(self._listed())
        self.person.no_fingerprint_expected = False
        self.device.sudo().last_seen = fields.Datetime.now() - timedelta(days=3)
        self.assertFalse(self._listed(), "the silent-terminal task says that")

    def test_their_own_branch_terminal_silent_is_not_though_another_branch_works(self):
        """Enrolled on another branch's working terminal too: their own
        terminal is the one that would hold their scans, and it is off."""
        other = self._device(department=self._department("No Scans Elsewhere"))
        other.sudo().last_seen = fields.Datetime.now()
        enrolment = self._enrol(other, '701', self.person)
        self.env.cr.execute("UPDATE retail_device_enrolment SET create_date = %s WHERE id = %s",
                            [fields.Datetime.now() - timedelta(days=30), enrolment.id])
        enrolment.invalidate_recordset(['create_date'])
        self.assertTrue(self._listed(), "both terminals working")
        self.device.sudo().last_seen = fields.Datetime.now() - timedelta(days=3)
        self.assertFalse(self._listed(), "the silent-terminal task says that")

    def test_a_new_hire_and_an_errand_are_not(self):
        self.person.hire_date = self.today - timedelta(days=3)
        self.assertFalse(self._listed())
        self.person.hire_date = self.today - timedelta(days=60)
        self.env['retail.attendance.mission'].sudo().create({
            'employee_id': self.person.id, 'date_from': self.today - timedelta(days=2),
            'date_to': self.today - timedelta(days=1), 'destination': "Head office",
            'reason': "Stock count"})
        self.assertFalse(self._listed())
