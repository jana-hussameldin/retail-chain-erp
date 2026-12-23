from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestPunchSecurity(RetailAttendanceCase):
    """Punches are movement records: where a named person was, and when. They deserve the same
    boundaries as the employee file, so these mirror ar_hr's record rule tests."""

    def test_a_team_leader_sees_only_their_own_reports(self):
        leader = self._employee(name="Leader", badge='TL1')
        user = self._user_in('ar_hr.group_team_leader', 'rc_att_tl')
        leader.user_id = user
        mine = self._employee(name="Mine", badge='TLMINE', parent_id=leader.id)
        theirs = self._employee(name="Theirs", badge='TLTHEIRS')

        device = self._device()
        # Enrolled explicitly: matching is on (device, number), so a badge alone attaches nobody.
        self._enrol(device, 'TLMINE', mine)
        self._enrol(device, 'TLTHEIRS', theirs)
        my_punch = self._punch(device, 'TLMINE', when='2026-08-01 08:00:00')
        their_punch = self._punch(device, 'TLTHEIRS', when='2026-08-01 08:05:00')
        self.env.flush_all()

        visible = self.env['retail.attendance.punch'].with_user(user).search([])

        self.assertIn(my_punch, visible)
        self.assertNotIn(their_punch, visible)

    def test_an_unlinked_team_leader_sees_nothing(self):
        """The hole closed in ar_hr, guarded here before it can be reintroduced: with
        `= user.employee_id.id` an unlinked user matches every punch whose employee is blank, and
        unmatched punches are exactly the ones with a blank employee."""
        user = self._user_in('ar_hr.group_team_leader', 'rc_att_tl_unlinked')
        self.assertFalse(user.employee_id, "the point of the test is that there is no employee")

        device = self._device()
        self._punch(device, 'NOBODYKNOWS', when='2026-08-01 08:00:00')
        self._employee(name="Managerless", badge='NOMANAGER')
        self._punch(device, 'NOMANAGER', when='2026-08-01 08:10:00')
        self.env.flush_all()

        self.assertFalse(self.env['retail.attendance.punch'].with_user(user).search([]))

    def test_supervisors_cannot_edit_punches(self):
        """A punch is a record of what a machine observed. A supervisor who could edit it could
        rewrite somebody's attendance, so the supervision role is read-only by ACL."""
        user = self._user_in('ar_hr.group_team_leader', 'rc_att_tl_ro')
        access = self.env['retail.attendance.punch'].with_user(user)
        self.assertFalse(access.has_access('write'))
        self.assertFalse(access.has_access('unlink'))
        self.assertFalse(access.has_access('create'))

    def test_a_device_administrator_gets_no_employee_data(self):
        """Wiring up the terminals is an IT job. It must not become a way to read the staff file."""
        user = self._user_in('ar_attendance.group_device_administrator', 'rc_att_devadmin')

        self.assertTrue(
            self.env['retail.biometric.device'].with_user(user).has_access('write'))
        self.assertFalse(user.has_group('hr.group_hr_user'))
        self.assertFalse(user.has_group('hr.group_hr_manager'))

    def test_hr_cannot_bring_an_archived_punch_back(self):
        """House rule 2: the archived punches stay out of the calculations until the owner says
        otherwise. HR may write punches and the list offers Unarchive, and pairing has no date
        limit, so one click put a 2025 scan back into this month's attendance."""
        device = self._device()
        punch = self._punch(device, 'ARCHIVED1', when='2025-03-01 08:00:00')
        punch.active = False
        officer = self._user_in('hr.group_hr_user', 'rc_att_unarchive')

        with self.assertRaises(UserError):
            punch.with_user(officer).action_unarchive()
        with self.assertRaises(UserError):
            punch.with_user(officer).write({'active': True})
        self.assertFalse(punch.active)

        # The key alone, sent by a client, is no way past it.
        with self.assertRaises(UserError):
            punch.with_user(officer).with_context(
                retail_restore_archived_punches=True).action_unarchive()
        punch.with_context(retail_restore_archived_punches=True).action_unarchive()
        self.assertTrue(punch.active, "a deliberate restore still works")
