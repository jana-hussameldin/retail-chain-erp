"""The brief's rate, its delivery and the check-in alert, as the review of found them."""
from datetime import date, timedelta
from unittest.mock import patch

from odoo.tests import new_test_user, tagged

from odoo.addons.ar_hr.models.retail_task_board import RetailTaskBoard

from .common import DAY, RetailInsightsCase


@tagged('post_install', '-at_install')
class TestBriefFigures(RetailInsightsCase):

    def setUp(self):
        super().setUp()
        # The brief is written in its first General Manager's language.
        self.gm = new_test_user(self.env, login='rc_brief_figures_gm',
                                groups='base.group_user,ar_hr.group_ceo')

    def test_a_branch_with_no_roster_has_no_rate_and_is_not_the_best(self):
        unrostered = self._branch("Brief No Roster")
        rostered = self._branch("Brief Rostered")
        for n in range(3):
            person = self._employee("Brief Scanned %s" % n, department_id=unrostered.id)
            self._day(person, DAY, actual_check_in=self._at(DAY, 6), state='review')
        came = self._employee("Brief Came", department_id=rostered.id)
        away = self._employee("Brief Away", department_id=rostered.id)
        self._day(came, DAY, actual_check_in=self._at(DAY, 6), state='ok')
        self._day(away, DAY, state='absent')

        brief = self.Brief._retail_build(DAY)
        facts = brief._retail_facts(self.Anomaly._retail_context())
        rates = {row['branch']: row['rate'] for row in facts['branches']}
        self.assertIsNone(rates["Brief No Roster"])
        self.assertEqual(rates["Brief Rostered"], 50)
        self.assertNotIn("Best attendance Brief No Roster", brief.body)

    def test_whoever_left_is_counted_nowhere(self):
        """whoever left has no absence figures. The board kept them out and
        the brief, the monthly report and the unusual patterns counted them still."""
        # A 2025 cycle, which holds nothing of the real database's.
        start, end = date(2025, 8, 21), date(2025, 9, 20)
        branch = self._branch("Brief Leavers")
        stays = self._employee("Brief Still Here", department_id=branch.id)
        left = self._employee("Brief Gone", department_id=branch.id)
        self._day(stays, start, state='absent', deduction_days=1.5)
        for offset in range(4):
            self._day(left, start + timedelta(days=offset), state='absent', deduction_days=1.5)
        left.sudo().active = False

        board = next(card for card in self.env['retail.dashboard']._retail_overview({
            'period': 'custom', 'date_from': start, 'date_to': end,
            'branch_ids': [branch.id]})['cards'] if card['key'] == 'absent_days')['value']
        context = self.Anomaly._retail_context()
        brief = next(row for row in self.Brief._retail_build(start).facts['branches']
                     if row['branch'] == "Brief Leavers")['absent']
        report = next(row for row in self.env['retail.monthly.report']._retail_build(
            start, end).facts['branches'] if row['branch'] == "Brief Leavers")['now']
        pattern = sum(self.Anomaly._retail_day_counts(
            start, end, [('state', '=', 'absent')], context)[branch.id].values())
        self.assertEqual((board, brief, report['absent'], pattern), (1, 1, 1, 1))
        self.assertEqual((report['deduction_days'], report['people']), (1.5, 1))

    def test_a_brief_nobody_received_is_tried_again(self):
        gm = self.gm
        brief = self.Brief._retail_build(DAY)
        with patch.object(RetailTaskBoard, '_retail_chat',
                          side_effect=RuntimeError("bus down")):
            brief._retail_send()
        self.assertFalse(brief.sent_at, "nobody has it, so the next run must try again")
        self.assertFalse(brief.recipient_ids)

        brief._retail_send()
        self.assertTrue(brief.sent_at)
        self.assertIn(gm, brief.recipient_ids)

    def test_the_brief_goes_to_the_general_manager_and_to_a_watcher(self):
        """A watcher was left out until the owner asked for the CEO and the CCO."""
        gm = self.gm
        watcher = new_test_user(self.env, login='rc_brief_watcher', groups=(
            'base.group_user,ar_hr.group_ceo,retail_dashboard.group_watch_only'))
        brief = self.Brief._retail_build(DAY)
        brief._retail_send()
        self.assertIn(gm, brief.recipient_ids)
        self.assertIn(watcher, brief.recipient_ids)

    def test_a_check_in_kept_to_a_new_roster_is_not_flagged(self):
        """The branch has only just started its roster: no planned day behind the person, but
        yesterday had its plan, and they came to it."""
        branch = self._branch("Insight New Roster")
        person = self._employee("Insight New Roster Person", department_id=branch.id)
        for n in range(1, 21):
            day = DAY - timedelta(days=n)
            self._day(person, day, actual_check_in=self._at(day, 6), state='review')
        self._day(person, DAY, actual_check_in=self._at(DAY, 14), expected_start=self._at(DAY, 14))
        self.assertNotIn(person.id, [v['employee_id'] for v in self._detect('checkin_shift')])

        # Away from the day's own plan, the move is still told.
        other = self._employee("Insight Off Plan Person", department_id=branch.id)
        for n in range(1, 21):
            day = DAY - timedelta(days=n)
            self._day(other, day, actual_check_in=self._at(day, 6), state='review')
        self._day(other, DAY, actual_check_in=self._at(DAY, 14), expected_start=self._at(DAY, 6))
        self.assertIn(other.id, [v['employee_id'] for v in self._detect('checkin_shift')])
