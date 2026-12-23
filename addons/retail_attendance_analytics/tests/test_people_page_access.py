"""senior management opened the people page and was refused the reasons
people left -- "You do not have permission to open Departure Reason"."""
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestPeoplePageAccess(TransactionCase):

    def test_senior_management_reads_why_people_left(self):
        reason = self.env['hr.departure.reason'].search([], limit=1)
        self.env['hr.employee'].create({
            'name': "Left With A Reason", 'active': False,
            'departure_date': '2026-09-25', 'departure_reason_id': reason.id})
        for groups in ('base.group_user,ar_hr.group_executive_viewer',
                       'base.group_user,ar_hr.group_ceo'):
            with self.subTest(groups=groups):
                user = new_test_user(self.env, login='rc_people_%s' % groups[-12:], groups=groups)
                self.env['retail.attendance.analytics'].with_user(user).get_page_data(
                    'people', {'period': 'month'})
