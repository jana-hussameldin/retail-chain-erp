"""Unknown numbers, a line each: the count on the button, the strip, the row
per number, and "not an employee" taking a number out of every unknown count until it is enrolled."""
from odoo.tests import new_test_user, tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestUnknownNumbers(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Unknown Rows Branch")
        self.device = self._device(department=self.branch, serial_number='UNKROW0001')
        prefix = self._unique_badge_prefix()
        self.n47, self.n903 = prefix + '47', prefix + '903'
        for day in range(1, 10):
            self._punch(self.device, self.n47, when='2026-10-%02d 06:00:00' % day)
        for day in range(1, 5):
            self._punch(self.device, self.n903, when='2026-10-%02d 07:00:00' % day)
        (self.env['retail.attendance.punch'].search(
            [('device_id', '=', self.device.id)])).action_resolve_employee()
        self.Number = self.env['retail.unknown.number']

    def _row(self, number):
        return self.Number.search([('device_id', '=', self.device.id),
                                   ('device_user_id', '=', number)])

    def test_one_row_per_number_with_its_scans(self):
        row = self._row(self.n47)
        self.assertEqual(len(row), 1)
        self.assertEqual(row.punch_count, 9)
        self.assertEqual(str(row.first_seen.date()), '2026-10-01')
        self.assertEqual(self._row(self.n903).punch_count, 4)

    def test_archived_scans_are_not_counted(self):
        """The 10,492 archived scans stay out of every count (house rule 2). Counted here, they
        listed numbers that link and "not an employee" could not reach."""
        Punch = self.env['retail.attendance.punch']
        Punch.search([('device_user_id', '=', self.n47)], limit=3).write({'active': False})
        self.assertEqual(self._row(self.n47).punch_count, 6)
        Punch.search([('device_user_id', '=', self.n903)]).write({'active': False})
        self.assertFalse(self._row(self.n903))

    def test_the_strip_and_the_button_count_numbers(self):
        notice = self.env['retail.attendance.punch'].retail_quick_notice()
        self.assertGreaterEqual(notice['badges']['unknown'], 2)
        self.assertEqual(notice['action'], 'ar_attendance.action_unknown_numbers')

    def test_not_an_employee_leaves_the_counts_and_comes_back_when_enrolled(self):
        Punch = self.env['retail.attendance.punch']
        row = self._row(self.n903)
        row.action_ignore()
        self.assertFalse(Punch.search_count([('device_user_id', '=', self.n903),
                                             ('state', '=', 'unmatched')]))
        self.assertTrue(self._row(self.n903).ignored)
        # A new scan from it stays out too.
        later = self._punch(self.device, self.n903, when='2026-10-11 07:00:00')
        later.action_resolve_employee()
        self.assertEqual(later.state, 'ignored')
        # Enrolled after all: every scan is that person's.
        person = self._employee(name="Was Ignored", badge=False)
        self._enrol(self.device, self.n903, person)
        self.assertEqual(set(Punch.search([('device_user_id', '=', self.n903)]).mapped(
            'employee_id')), {person})
        # The mark goes with it: the next holder of the number is not set aside either.
        self.assertFalse(self.env['retail.ignored.number'].search(
            [('device_id', '=', self.device.id), ('device_user_id', '=', self.n903)]))

    def test_put_back_returns_it_to_the_unknown(self):
        row = self._row(self.n903)
        row.action_ignore()
        self._row(self.n903).action_unignore()
        self.assertFalse(self._row(self.n903).ignored)
        self.assertEqual(self.env['retail.attendance.punch'].search_count(
            [('device_user_id', '=', self.n903), ('state', '=', 'unmatched')]), 4)

    def test_link_opens_the_link_screen_for_every_scan(self):
        action = self._row(self.n47).action_link()
        self.assertEqual(action['res_model'], 'retail.punch.link.wizard')
        self.assertEqual(len(action['context']['active_ids']), 9)

    def test_a_branch_manager_has_no_such_screen(self):
        manager = new_test_user(self.env, login='rc_unknown_rows_bm',
                                groups='base.group_user,ar_hr.group_team_leader')
        self.assertFalse(self.Number.with_user(manager).has_access('read'))
        self.assertEqual(self.env['retail.attendance.punch'].with_user(manager)
                         .retail_quick_notice(), {})

    def test_the_list_opens_on_numbers_scanned_this_month_or_last(self):
        """numbers nobody has scanned since 2025 filled the list."""
        action = self.env['ir.actions.act_window']._for_xml_id(
            'ar_attendance.action_unknown_numbers')
        self.assertIn("'search_default_this_month': 1", action['context'])
        self.assertIn("'search_default_this_month_previous': 1", action['context'])
        arch = self.Number.get_view(view_type='search')['arch']
        self.assertIn('name="this_month"', arch)
        self.assertIn('name="this_month_previous"', arch)
        self.assertIn("last_seen", arch)
