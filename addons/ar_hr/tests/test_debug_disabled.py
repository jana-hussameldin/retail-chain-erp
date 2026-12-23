"""Developer mode is off for everybody, the administrator included."""
from odoo import http
from odoo.tests import HttpCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestDebugDisabled(HttpCase):

    def _session_debug(self):
        return http.root.session_store.get(self.session.sid).debug

    def test_the_debug_parameter_does_nothing_even_for_the_administrator(self):
        self.authenticate('admin', 'admin')
        for mode in ('1', 'assets', 'tests'):
            with self.subTest(mode=mode):
                self.url_open('/odoo?debug=%s' % mode)
                self.assertFalse(self._session_debug())

    def test_an_employee_cannot_turn_it_on_either(self):
        new_test_user(self.env, login='rc_debug_user', password='rc_debug_user_pw',
                      groups='base.group_user')
        self.authenticate('rc_debug_user', 'rc_debug_user_pw')

        self.url_open('/odoo?debug=1')

        self.assertFalse(self._session_debug())
