"""Only HR gives out a number on a fingerprint terminal.

An employee could write their own badge from their preferences, and the badge enrolled them on
the terminal that number scans on: the scans of somebody else, in any branch, became theirs."""
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestEnrolHrOnly(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.device = self._device(serial_number='ENROLHR001')
        self.code = self._unique_badge_prefix() + '777'
        self.waiting = self._punch(self.device, self.code)
        self.waiting.action_resolve_employee()
        self.user = self._user_in('base.group_user', 'rc_enrol_self')
        self.employee = self._employee(name="Self Enrol", badge=False, user_id=self.user.id)

    def test_an_employee_cannot_write_their_own_badge(self):
        with self.assertRaises(AccessError):
            self.user.with_user(self.user).write({'barcode': self.code})
        self.assertFalse(self.env['retail.device.enrolment'].search(
            [('device_user_id', '=', self.code)]))

    def test_a_badge_written_as_superuser_for_a_non_hr_user_enrols_nobody(self):
        """The preferences path writes the employee as superuser on the user's behalf; the
        check is on who asked, so even that route, and a terminal named in the context, does
        nothing."""
        self.employee.with_user(self.user).sudo().with_context(
            retail_enrol_device_id=self.device.id).write({'barcode': self.code})
        self.assertFalse(self.env['retail.device.enrolment'].search(
            [('device_user_id', '=', self.code)]))
        self.assertEqual(self.waiting.state, 'unmatched')

    def test_hr_still_enrols_from_the_badge(self):
        hr = self._user_in('hr.group_hr_user', 'rc_enrol_hr')
        self.employee.with_user(hr).write({'barcode': self.code})
        enrolment = self.env['retail.device.enrolment'].search(
            [('device_user_id', '=', self.code)])
        self.assertEqual(enrolment.employee_id, self.employee)
