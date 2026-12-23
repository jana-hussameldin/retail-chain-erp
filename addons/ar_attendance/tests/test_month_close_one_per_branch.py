"""One close per branch and month, opened rather than typed.

On production the owner had a second, unsaved close open for head office over a month that already
had one. Every stat button saves first, and two closes of one branch may not overlap, so each of
them answered «validation error». The screens no longer offer a blank close: the way in picks the
branch and month and opens the close that exists, or makes it.
"""
import ast
from datetime import date
from unittest.mock import patch

from lxml import etree

from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestMonthCloseOnePerBranch(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("One Close Branch", parent_id=root.id)
        self.Close = self.env['retail.attendance.month.close']
        self.Open = self.env['retail.attendance.month.close.open']

    def _scoped(self, department):
        return self.Close.search([('department_id', '=', department.id)])

    def test_the_screens_offer_no_blank_close(self):
        views = self.Close.get_views([(False, 'list'), (False, 'form')])['views']
        for kind in ('list', 'form'):
            with self.subTest(view=kind):
                self.assertEqual(etree.fromstring(views[kind]['arch']).get('create'), '0')
        header = etree.fromstring(views['list']['arch']).find('header')
        action = self.env.ref('ar_attendance.action_month_close_open')
        self.assertIn(str(action.id), [b.get('name') for b in header.iter('button')],
                      "the list has no other way in once «New» is gone")

    def test_a_month_that_has_its_close_opens_it(self):
        existing = self.Close.create({'date_from': date(2026, 9, 21), 'date_to': date(2026, 10, 20),
                                      'department_id': self.branch.id})
        wizard = self.Open.create({'department_id': self.branch.id,
                                   'month_date': date(2026, 10, 5)})
        self.assertEqual((wizard.date_from, wizard.date_to),
                         (date(2026, 9, 21), date(2026, 10, 20)))

        action = wizard.action_open()

        self.assertEqual(action['res_id'], existing.id)
        self.assertEqual(self._scoped(self.branch), existing, "a second close was made")

    def test_a_month_without_one_is_made_once(self):
        first = self.Open.create({'department_id': self.branch.id,
                                  'month_date': date(2026, 9, 25)}).action_open()
        again = self.Open.create({'department_id': self.branch.id,
                                  'month_date': date(2026, 10, 18)}).action_open()

        close = self.Close.browse(first['res_id'])
        self.assertEqual((close.date_from, close.date_to, close.department_id, close.state),
                         (date(2026, 9, 21), date(2026, 10, 20), self.branch, 'open'))
        self.assertEqual(again['res_id'], close.id)

    def test_a_hand_picked_range_is_opened_not_doubled(self):
        """A close made before the financial month was the default may start on any day: the
        month it touches is that close, since creating beside it would fail the overlap check."""
        odd = self.Close.create({'date_from': date(2026, 9, 25), 'date_to': date(2026, 10, 24),
                                 'department_id': self.branch.id})
        action = self.Open.create({'department_id': self.branch.id,
                                   'month_date': date(2026, 10, 1)}).action_open()
        self.assertEqual(action['res_id'], odd.id)

    def test_company_wide_and_branch_closes_are_told_apart(self):
        branch_close = self.Close.create({'date_from': date(2026, 9, 21),
                                          'date_to': date(2026, 10, 20),
                                          'department_id': self.branch.id})
        action = self.Open.create({'month_date': date(2026, 10, 1)}).action_open()
        company_close = self.Close.browse(action['res_id'])
        self.assertNotEqual(company_close, branch_close)
        self.assertFalse(company_close.department_id)

    def test_every_reader_of_the_closes_gets_in(self):
        """Finance and the General Manager read the closes and create none: the close is found
        or made in sudo, as for the month arrows, and their own read access decides the rest."""
        for login, group in (('one_close_hr', 'hr.group_hr_user'),
                             ('one_close_finance', 'ar_hr.group_finance_manager'),
                             ('one_close_gm', 'ar_hr.group_ceo')):
            with self.subTest(group=group):
                user = self._user_in(group, login)
                action = self.Open.with_user(user).create({
                    'department_id': self.branch.id,
                    'month_date': date(2026, 8, 30)}).action_open()
                close = self.Close.with_user(user).browse(action['res_id'])
                self.assertEqual(close.date_from, date(2026, 8, 21))
        self.assertEqual(len(self._scoped(self.branch)), 1)

    def test_the_arrows_still_use_the_same_lookup(self):
        close = self.Close.create({'date_from': date(2026, 9, 21), 'date_to': date(2026, 10, 20),
                                   'department_id': self.branch.id})
        previous = self.Close.browse(close.action_retail_previous_cycle()['res_id'])
        self.assertEqual(previous.date_from, date(2026, 8, 21))
        self.assertEqual(self.Close.browse(previous.action_retail_next_cycle()['res_id']),
                         close)

    def test_a_second_close_of_the_same_days_is_still_refused(self):
        """The check the stray draft tripped over stays: it is what keeps one answer per day."""
        self.Close.create({'date_from': date(2026, 9, 21), 'date_to': date(2026, 10, 20),
                           'department_id': self.branch.id})
        with self.assertRaises(ValidationError):
            self.Close.create({'date_from': date(2026, 9, 21), 'date_to': date(2026, 10, 20),
                               'department_id': self.branch.id})


@tagged('post_install', '-at_install')
class TestMonthCloseChoice(TransactionCase):
    """The month as a choice of two with its dates written out."""

    def setUp(self):
        super().setUp()
        self.Open = self.env['retail.attendance.month.close.open']
        today = patch.object(type(self.env['res.company']), '_retail_today',
                             return_value=date(2026, 10, 25))
        today.start()
        self.addCleanup(today.stop)

    def test_last_month_and_this_month_are_offered_with_their_dates(self):
        choices = dict(self.Open._selection_month_choice())
        self.assertEqual(list(choices), ['previous', 'current'], "the month to close comes first")
        self.assertIn('21', choices['previous'])
        self.assertIn('2026', choices['previous'])

    def test_each_choice_opens_its_own_month(self):
        for choice, period in (('previous', (date(2026, 9, 21), date(2026, 10, 20))),
                               ('current', (date(2026, 10, 21), date(2026, 11, 20)))):
            with self.subTest(choice=choice):
                wizard = self.Open.create({'month_choice': choice})
                self.assertEqual((wizard.date_from, wizard.date_to), period)

    def test_the_screen_opens_on_last_month(self):
        action = self.env.ref('ar_attendance.action_month_close_open')
        wizard = self.Open.with_context(**ast.literal_eval(action.context)).create({})
        self.assertEqual(wizard.date_from, date(2026, 9, 21))

    def test_the_picker_draws_two_months_and_the_branches(self):
        data = self.Open.retail_month_pick()
        self.assertEqual([m['key'] for m in data['months']], ['previous', 'current'])
        previous, current = data['months']
        self.assertEqual(previous['status']['0']['tone'], 'warn', "over and not closed yet")
        self.assertEqual(current['status']['0']['tone'], 'muted', "still running")
        self.assertEqual(data['branches'][0]['id'], 0, "all branches first")
        self.assertTrue(all(not b['name'].startswith('فرع') for b in data['branches'][1:]))

    def test_a_closed_month_says_so(self):
        Close = self.env['retail.attendance.month.close'].sudo()
        close = Close.search([('department_id', '=', False), ('date_from', '<=', date(2026, 10, 20)),
                              ('date_to', '>=', date(2026, 9, 21))], limit=1)             or Close.create({'date_from': date(2026, 9, 21), 'date_to': date(2026, 10, 20)})
        close.write({'state': 'closed'})
        previous = self.Open.retail_month_pick()['months'][0]
        self.assertEqual(previous['status']['0']['tone'], 'ok')
