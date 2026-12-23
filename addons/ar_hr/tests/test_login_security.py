"""Brute force: ten wrong passwords on one account lock it for fifteen minutes
from the network they came from, and fifty lock it everywhere; every failure is kept,
even though the sign-in that failed is rolled back; a successful sign-in or an administrator clears
the count."""
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessDenied
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestLoginSecurity(TransactionCase):

    def setUp(self):
        super().setUp()
        self.user = new_test_user(self.env, login='rc_brute', password='rc_brute_right_pw',
                                  groups='base.group_user')
        self.Users = self.env['res.users']
        self.Attempt = self.env['retail.login.attempt']

    def _try(self, password, login='rc_brute'):
        return self.Users.authenticate(
            {'login': login, 'password': password, 'type': 'password'}, {'interactive': False})

    def _fail(self, times, login='rc_brute'):
        # Not assertRaises: Odoo's wraps the call in a savepoint and rolls back what it wrote,
        # and on the server the record of a failure is written in a transaction of its own.
        for _attempt in range(times):
            try:
                self._try('wrong', login=login)
            except AccessDenied:
                continue
            self.fail("a wrong password was accepted")

    def test_every_wrong_password_is_kept_with_its_account(self):
        self._fail(2)
        rows = self.Attempt.search([('login', '=', 'rc_brute')])
        self.assertEqual(len(rows), 2)
        self.assertEqual(set(rows.mapped('kind')), {'failed'})
        self.assertEqual(rows.user_id, self.user)

    def test_ten_wrong_passwords_lock_the_account_even_with_the_right_one(self):
        self._fail(10)
        try:
            self._try('rc_brute_right_pw')
        except AccessDenied as refused:
            self.assertIn('15', str(refused))
        else:
            self.fail("the right password was accepted on a locked account")
        self.assertTrue(self.Attempt.search([('login', '=', 'rc_brute'), ('kind', '=', 'locked')]))

    def test_nine_do_not_and_a_success_clears_them(self):
        self._fail(9)
        self._try('rc_brute_right_pw')
        self._fail(9)
        self._try('rc_brute_right_pw')   # still not locked: the first nine were cleared

    def test_the_lock_ends_after_fifteen_minutes(self):
        self._fail(10)
        later = fields.Datetime.now() + timedelta(minutes=16)
        with patch.object(fields.Datetime, 'now', return_value=later):
            self._try('rc_brute_right_pw')

    def test_a_name_that_is_no_account_locks_the_same_way(self):
        """Otherwise the lock would tell an attacker which names exist."""
        self._fail(10, login='nobody.here')
        self.assertTrue(self.Attempt._locked_until('nobody.here'))

    # ------------------------------------------------------------ by network

    def _failures(self, address, times, login='rc_brute'):
        for _attempt in range(times):
            self.Attempt._create_attempt(self.env, login, address, 'failed')

    def test_ten_from_one_network_do_not_lock_the_account_elsewhere(self):
        """Logins follow name@example.com: a lock on the whole account let anybody keep the
        General Manager out with ten guesses."""
        self._failures('203.0.113.7', 10)
        self.assertTrue(self.Attempt._locked_until('rc_brute', '203.0.113.7'))
        self.assertFalse(self.Attempt._locked_until('rc_brute', '198.51.100.20'))

    def test_one_ipv6_subscriber_is_one_network(self):
        for n in range(10):
            self._failures('2001:db8:1:2::%x' % (n + 1), 1)
        self.assertTrue(self.Attempt._locked_until(
            'rc_brute', self.Attempt._network_of('2001:db8:1:2::ffff')))

    def test_fifty_from_anywhere_lock_it_everywhere(self):
        for n in range(50):
            self._failures('192.0.2.%d' % (n + 1), 1)
        self.assertTrue(self.Attempt._locked_until('rc_brute', '198.51.100.20'))

    def test_the_administrator_unlocks(self):
        self._fail(10)
        self.Attempt.search([('login', '=', 'rc_brute')]).action_unlock()
        self._try('rc_brute_right_pw')

    def test_somebody_else_cannot_unlock(self):
        self._fail(10)
        other = new_test_user(self.env, login='rc_brute_other', groups='base.group_user')
        with self.assertRaises(Exception):
            self.Attempt.search([('login', '=', 'rc_brute')]).with_user(other).action_unlock()

    def test_the_morning_report_reaches_the_administrators(self):
        # Counted from what the database already holds: staging tests on a copy of real sign-ins.
        before = self.Attempt.sudo().search_count(
            [('create_date', '>=', fields.Datetime.now() - timedelta(days=1))])
        self._fail(3)
        captured = []
        Board = type(self.env['retail.task.board'])
        with patch.object(Board, '_retail_chat',
                          lambda board, user, body, push=None: captured.append((user, push))):
            self.Attempt._cron_retail_login_report()
        self.assertTrue(captured)
        self.assertTrue(all(user.has_group('base.group_system') for user, _push in captured))
        self.assertIn(str(before + 3), captured[0][1]['title'])
