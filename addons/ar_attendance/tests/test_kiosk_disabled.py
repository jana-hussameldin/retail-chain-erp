import json

from odoo.tests import HttpCase, tagged


@tagged('post_install', '-at_install')
class TestKioskDisabled(HttpCase):
    """Odoo's attendance kiosk is closed here.

    The page is the smaller half. These endpoints ship `auth='public'`, guarded only by the
    company's kiosk token -- a value that lives in a URL and is meant to sit open on an unattended
    tablet. One of them writes hr.employee.barcode, which is half of what decides whose attendance
    a scan belongs to.
    """

    def setUp(self):
        super().setUp()
        self.company = self.env.company
        self.token = self.company.attendance_kiosk_key

    def _jsonrpc(self, path, params):
        return self.url_open(
            path,
            data=json.dumps({'jsonrpc': '2.0', 'method': 'call', 'params': params}),
            headers={'Content-Type': 'application/json'},
            timeout=30,
        )

    # ---------------------------------------------------------------- the page

    def test_the_kiosk_page_is_not_found(self):
        response = self.url_open(f'/hr_attendance/{self.token}', timeout=30)
        self.assertEqual(response.status_code, 404)

    def test_a_wrong_token_is_not_found_either(self):
        """Same answer for both, so the response cannot be used to test tokens."""
        response = self.url_open('/hr_attendance/not-the-real-token', timeout=30)
        self.assertEqual(response.status_code, 404)

    # ---------------------------------------------------------------- the endpoints behind it

    def test_set_badge_cannot_write_a_badge(self):
        """A badge number is half of what retail.device.enrolment matches on."""
        employee = self.env['hr.employee'].create({
            'name': "Kiosk Target",
            'private_phone': '01012345678',
            'identification_id': '29801029555111',
            'barcode': 'KIOSKKEEP',
        })
        self.env.cr.flush()

        self._jsonrpc('/hr_attendance/set_badge', {
            'employee_id': employee.id, 'badge': 'KIOSKHIJACK', 'token': self.token,
        })

        employee.invalidate_recordset(['barcode'])
        self.assertEqual(employee.barcode, 'KIOSKKEEP')

    def test_create_employee_cannot_create_anybody(self):
        """Easier to reach than it used to be: the national ID stopped being required at model
        level, so a name-only employee is no longer refused by the model itself."""
        before = self.env['hr.employee'].with_context(active_test=False).search_count([])

        self._jsonrpc('/hr_attendance/create_employee', {
            'name': "Ghost From The Kiosk", 'token': self.token,
        })

        after = self.env['hr.employee'].with_context(active_test=False).search_count([])
        self.assertEqual(before, after)
        self.assertFalse(self.env['hr.employee'].with_context(active_test=False).search(
            [('name', '=', "Ghost From The Kiosk")]))

    def test_the_employee_list_is_not_handed_out(self):
        response = self._jsonrpc('/hr_attendance/get_employees_without_badge',
                                 {'token': self.token})
        body = response.json().get('result') or {}
        self.assertNotIn('employees', body)

    def test_a_scanned_barcode_creates_no_attendance(self):
        before = self.env['hr.attendance'].search_count([])
        self._jsonrpc('/hr_attendance/attendance_barcode_scanned',
                      {'barcode': 'KIOSKKEEP', 'token': self.token})
        self.assertEqual(self.env['hr.attendance'].search_count([]), before)

    # ---------------------------------------------------------------- the doors in the UI

    def test_the_kiosk_menu_items_are_archived(self):
        for xmlid in ('hr_attendance.menu_action_open_form',
                      'hr_attendance.menu_hr_attendance_onboarding',
                      # The whole app, the administrator's too.
                      'hr_attendance.menu_hr_attendance_root'):
            menu = self.env.ref(xmlid, raise_if_not_found=False)
            self.assertTrue(menu, f'{xmlid} should still exist, archived rather than deleted')
            self.assertFalse(menu.active, f'{xmlid} should be archived')

    # ---------------------------------------------------------------- what must still work

    def test_the_attendance_model_itself_is_untouched(self):
        """Closing the kiosk must not cost us hr.attendance, which is the whole reason
        hr_attendance stays installed."""
        employee = self.env['hr.employee'].create({
            'name': "Still Works",
            'private_phone': '01012345678',
            'identification_id': '29801029555222',
        })
        attendance = self.env['hr.attendance'].create({
            'employee_id': employee.id,
            'check_in': '2026-08-01 06:00:00',
            'check_out': '2026-08-01 15:00:00',
        })
        self.assertTrue(attendance.exists())
        self.assertEqual(attendance.worked_hours, 9.0)

    def test_the_pairing_cron_still_runs(self):
        """The cron is the replacement for the kiosk, so it must not be collateral damage."""
        summary = self.env['retail.attendance.punch']._cron_build_attendances(
            employee_ids=[])   # scoped to nobody: this asserts the cron runs, not what it finds
        self.assertIn('attendances_created', summary)
