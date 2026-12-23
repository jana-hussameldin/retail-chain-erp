from datetime import timedelta

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestPeoplePage(TransactionCase):

    def test_a_departure_is_counted_with_its_reason(self):
        reason = self.env.ref('ar_hr.departure_reason_salary')
        employee = self.env['hr.employee'].create({'name': "Left For Salary",
                                                   'identification_id': '29001011234567'})
        employee.write({'departure_reason_id': reason.id,
                        'departure_date': self.env['retail.dashboard']._retail_today()})
        employee.with_context(no_wizard=True).action_archive()

        data = self.env['retail.attendance.analytics'].get_page_data(
            'people', {'period': 'month'})

        cards = {card['key']: card['value'] for card in data['cards']}
        self.assertGreaterEqual(cards['departures'], 1)
        by_reason = next(b for b in data['blocks'] if b['key'] == 'by_reason')
        self.assertIn(reason.name, by_reason['labels'])

    def test_somebody_who_came_back_keeps_the_reason_they_left_for(self):
        today = self.env['retail.dashboard']._retail_today()
        reason = self.env['hr.departure.reason'].create({'name': "Came Back Reason"})
        employee = self.env['hr.employee'].create({'name': "Came Back",
                                                   'identification_id': '29001011234568'})
        employee.write({'departure_reason_id': reason.id, 'departure_date': today})
        employee.with_context(no_wizard=True).action_archive()
        cycle_end = self.env.company._retail_financial_month(today)[1]
        request = self.env['retail.employee.return'].create({
            'employee_id': employee.id, 'return_date': cycle_end + timedelta(days=1)})
        request.action_hr_approve()
        self.assertFalse(employee.departure_reason_id)

        by_reason = next(block for block in self.env['retail.attendance.analytics'].get_page_data(
            'people', {'period': 'month'})['blocks'] if block['key'] == 'by_reason')

        position = by_reason['labels'].index(reason.name)
        self.assertEqual(by_reason['series'][0]['data'][position], 1)

    def test_who_left_is_shown_only_to_those_who_read_departures(self):
        """A branch manager and finance opened Turnover on an AccessError:
        the page is not offered to them, and asked for anyway it is empty. The Operations
        Manager reads it."""
        from odoo.tests import new_test_user
        Analytics = self.env['retail.attendance.analytics']
        for group in ('ar_hr.group_finance_manager', 'ar_hr.group_team_leader'):
            user = new_test_user(self.env, login='rc_people_%s' % group.split('.')[1],
                                 groups='base.group_user,' + group)
            mine = Analytics.with_user(user)
            self.assertNotIn('people', mine.get_filter_options()['pages'], group)
            mine.get_page_data('people', {})
        gm = new_test_user(self.env, login='rc_people_gm', groups='base.group_user,ar_hr.group_ceo')
        self.assertIn('people', Analytics.with_user(gm).get_filter_options()['pages'])
        ops = new_test_user(self.env, login='rc_people_ops',
                            groups='base.group_user,ar_hr.group_operations_manager')
        self.assertIn('people', Analytics.with_user(ops).get_filter_options()['pages'])
        Analytics.with_user(ops).get_page_data('people', {})
