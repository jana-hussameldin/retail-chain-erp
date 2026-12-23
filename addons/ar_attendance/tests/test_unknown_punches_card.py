"""Last month's punches with no employee, and its forgotten punches, keep a card of their own
until that month closes."""
from datetime import date

from freezegun import freeze_time
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestUnknownPunchesCard(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.device = self._device(serial_number='UNKCARD001')
        self.hr = self._user_in('hr.group_hr_user', 'unknown.card.hr')
        badge = self._unique_badge_prefix()
        with freeze_time('2036-09-21 09:00:00'):        # a punch in the future is refused
            self.last = self._punch(self.device, badge + '1', when='2036-09-05 08:00:00')
            self.this = self._punch(self.device, badge + '2', when='2036-09-21 08:00:00')
        (self.last | self.this).write({'state': 'unmatched'})

    def _cards(self):
        board = self.env['retail.task.board'].with_user(self.hr)
        with freeze_time('2036-09-21 09:00:00'):
            return {task['key']: self.env['retail.attendance.punch'].search(task['domain'])
                    for task in board._retail_by_month(board._retail_tasks())
                    if task and task['key'].startswith('unknown_punches')}

    def test_an_open_last_month_keeps_its_own_card(self):
        cards = self._cards()
        self.assertIn(self.last, cards['unknown_punches_last_month'])
        self.assertNotIn(self.this, cards['unknown_punches_last_month'])
        self.assertIn(self.this, cards['unknown_punches'])
        self.assertNotIn(self.last, cards['unknown_punches'])

    def test_a_closed_last_month_leaves_this_months_only(self):
        self.env['retail.attendance.month.close'].sudo().create({
            'date_from': date(2036, 8, 21), 'date_to': date(2036, 9, 20), 'state': 'closed'})
        cards = self._cards()
        self.assertEqual(list(cards), ['unknown_punches'])
        self.assertIn(self.this, cards['unknown_punches'])
        self.assertNotIn(self.last, cards['unknown_punches'])

    def test_forgotten_punches_split_by_month(self):
        board = self.env['retail.task.board'].with_user(self.hr)
        with freeze_time('2036-09-21 09:00:00'):
            keys = [task['key'] for task in board._retail_by_month(board._retail_tasks())
                    if task and task['key'].startswith('forgotten_punches')]
            domain = next(task['domain'] for task in board._retail_by_month(
                board._retail_tasks()) if task and task['key'] == 'forgotten_punches_last_month')
        self.assertEqual(sorted(keys), ['forgotten_punches', 'forgotten_punches_last_month'])
        self.assertIn(('date', '>=', date(2036, 8, 21)), domain)
        self.assertIn(('date', '<', date(2036, 9, 21)), domain)
