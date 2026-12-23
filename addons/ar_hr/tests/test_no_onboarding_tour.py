"""Odoo's onboarding tour stays off, for everybody, on this production system.

Odoo turns it on for every administrator of a database without demo data. The owner met it on
the Recruitment app -- a guided tour drawn over the job positions with a "Stop tour" button -- and
read it, reasonably, as the app not opening. The same tour machinery exists for Time Off and
Discuss, so it is switched off here rather than app by app.
"""
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestNoOnboardingTour(TransactionCase):

    def test_no_user_is_left_with_the_tour_on(self):
        self.assertFalse(self.env['res.users'].with_context(active_test=False).search(
            [('tour_enabled', '=', True)]))

    def test_a_new_administrator_does_not_get_it_either(self):
        user = new_test_user(self.env, login='rc_tour_admin', groups='base.group_system')

        user._compute_tour_enabled()

        self.assertFalse(user.tour_enabled)
