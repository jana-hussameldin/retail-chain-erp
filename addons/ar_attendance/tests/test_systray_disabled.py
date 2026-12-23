import json

from odoo.tests import HttpCase, tagged


@tagged('post_install', '-at_install')
class TestSystrayDisabled(HttpCase):
    """The top-bar check-in button is closed, and the route behind it refuses.

    Attendance comes off the terminals. A clock in the corner of the web client records when
    somebody opened Odoo, not when they walked in, and an open self check-in can stop the pairing
    cron filing the real punch -- hr.attendance refuses overlapping records for one employee.
    The one way a person may still decide an attendance is the manual route, which asks for a
    reason and stamps who decided.
    """

    def setUp(self):
        super().setUp()
        self.user = self.env['res.users'].create({
            'name': "Systray Clicker",
            'login': 'systray.clicker',
            'password': 'systray.clicker',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id])],
        })
        self.employee = self.env['hr.employee'].create({
            'name': "Systray Clicker",
            'private_phone': '01012345678',
            'identification_id': '29801029777111',
            'user_id': self.user.id,
        })
        self.env.cr.flush()

    def _jsonrpc(self, path, params=None):
        return self.url_open(
            path,
            data=json.dumps({'jsonrpc': '2.0', 'method': 'call', 'params': params or {}}),
            headers={'Content-Type': 'application/json'},
            timeout=30,
        ).json()

    # ---------------------------------------------------------------- the write

    def test_checking_in_from_the_systray_is_refused(self):
        self.authenticate('systray.clicker', 'systray.clicker')

        answer = self._jsonrpc('/hr_attendance/systray_check_in_out')

        self.assertIn('error', answer, "the endpoint answered as if the check-in had worked")
        self.assertEqual(
            self.env['hr.attendance'].search_count([('employee_id', '=', self.employee.id)]), 0,
            "a check-in was recorded from the systray")

    def test_the_employee_is_not_left_checked_in(self):
        """The failure that matters is not the refusal, it is a half-open record: an attendance
        with no check-out blocks the cron from filing the scan the reader actually saw."""
        self.authenticate('systray.clicker', 'systray.clicker')

        self._jsonrpc('/hr_attendance/systray_check_in_out')

        self.employee.invalidate_recordset(['attendance_state'])
        self.assertEqual(self.employee.attendance_state, 'checked_out')

    # ---------------------------------------------------------------- the button

    def test_the_button_is_not_displayed(self):
        self.authenticate('systray.clicker', 'systray.clicker')

        data = self._jsonrpc('/hr_attendance/attendance_user_data').get('result') or {}

        self.assertTrue(data, "the read endpoint should still answer")
        self.assertFalse(data.get('display_systray'), "the check-in button is still on screen")

    def test_the_button_is_not_displayed_on_page_load_either(self):
        """The web client reads this before it asks the route, so hiding only the route leaves
        the button clickable for the first seconds of every page load."""
        info = self.env['ir.http'].with_user(self.user).lazy_session_info()

        self.assertFalse(
            info.get('attendance_user_data', {}).get('display_systray'),
            "the lazy session still advertises the check-in button")

    def test_the_company_setting_cannot_put_it_back(self):
        """display_systray normally comes from a company toggle in Settings. It is forced here
        precisely so that flipping that toggle does not reopen a closed door."""
        self.env.company.attendance_from_systray = True

        info = self.env['ir.http'].with_user(self.user).lazy_session_info()

        self.assertFalse(info.get('attendance_user_data', {}).get('display_systray'))

    # ---------------------------------------------------------------- what must still work

    def test_the_manual_route_is_untouched(self):
        """Closing the button must not close the one way a person may still decide a day."""
        attendance = self.env['hr.attendance'].create({
            'employee_id': self.employee.id,
            'check_in': '2026-08-01 06:00:00',
            'check_out': '2026-08-01 15:00:00',
            'retail_manually_confirmed': True,
        })

        self.assertTrue(attendance.exists())
        self.assertEqual(attendance.worked_hours, 9.0)
