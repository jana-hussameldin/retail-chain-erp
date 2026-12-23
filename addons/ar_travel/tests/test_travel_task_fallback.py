from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestTravelTaskFallback(TransactionCase):
    """HR holds the travel queue; the General Manager and the operations manager are asked
    nothing."""

    def _keys(self, user):
        return [task['key'] for task in
                self.env['retail.task.board'].with_user(user)._retail_tasks() if task]

    def test_hr_holds_the_travel_queue(self):
        hr = new_test_user(self.env, login='rc_travel_fallback_hr', groups='hr.group_hr_user')
        gm = new_test_user(self.env, login='rc_travel_fallback_gm', groups='ar_hr.group_ceo')
        ops = new_test_user(self.env, login='rc_travel_fallback_ops',
                            groups='ar_hr.group_operations_manager')
        self.assertIn('travel', self._keys(hr))
        self.assertNotIn('travel', self._keys(gm))
        self.assertNotIn('travel', self._keys(ops))
