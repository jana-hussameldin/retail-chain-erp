"""The General Manager's morning brief."""
import re
from datetime import timedelta
from unittest.mock import patch

from markupsafe import Markup

from odoo.tests import new_test_user, tagged

from ..models import retail_daily_brief as daily_brief
from .common import DAY, RetailInsightsCase


@tagged('post_install', '-at_install')
class TestDailyBrief(RetailInsightsCase):

    def setUp(self):
        super().setUp()
        self.gm = new_test_user(self.env, login='rc_brief_gm',
                                groups='base.group_user,ar_hr.group_ceo')
        self.branch = self._branch("Brief Branch")
        self.person = self._employee("Brief <b>Person</b>", department_id=self.branch.id)
        for n in range(1, 13):
            day = DAY - timedelta(days=n)
            self._day(self.person, day, actual_check_in=self._at(day, 6))
        self._day(self.person, DAY, actual_check_in=self._at(DAY, 11), late_arrival=True,
                  late_minutes=300)

    def _gm_messages(self):
        return self.env['mail.message'].search([
            ('model', '=', 'discuss.channel'), ('body', 'ilike', 'Brief Branch'),
            ('author_id', '=', self.env.ref('base.partner_root').id)])

    def test_the_brief_tells_the_unusual_and_the_gm_gets_it_once(self):
        # A copy of production has its own unusual patterns -- terminals silent for days -- that
        # rank above this one and fill the brief's lines, so the name was cut. Every line is shown
        # here: what is checked is that the name is escaped.
        with patch.object(daily_brief, 'MAX_ANOMALY_LINES', 1000):
            brief = self.Brief._retail_build(DAY)
        self.assertIn('checkin_shift', brief.anomaly_ids.mapped('kind'))
        # The name is in the brief, escaped like any other text.
        self.assertIn("Brief &lt;b&gt;Person&lt;/b&gt; (Brief Branch)", brief.body)

        brief._retail_send()
        self.assertIn(self.gm, brief.recipient_ids)
        self.assertTrue(brief.sent_at)
        self.assertEqual(len(self._gm_messages()), len(brief.recipient_ids), "once each")

    def test_the_menu_opens_the_newest_day_and_each_day_says_itself_in_a_line(self):
        # A copy of production already holds briefs newer than DAY, and the menu rightly opens
        # those. Cleared inside this test's own transaction, so the two days below are the only ones
        # there are.
        self.Brief.search([]).unlink()
        older = self.Brief._retail_build(DAY - timedelta(days=1))
        newest = self.Brief._retail_build(DAY)
        action = self.Brief.action_retail_open_latest()
        self.assertEqual((action['res_id'], action['view_mode']), (newest.id, 'form'))
        chain = newest.facts['chain']
        self.assertIn(f"{chain['late']} late", newest.retail_headline)
        self.assertIn(f"{chain['absent']} absent", newest.retail_headline)
        self.assertTrue(older.retail_headline)
        # Every day is still one click away, as cards first.
        days = self.env.ref('retail_insights.action_daily_brief')
        self.assertTrue(days.view_mode.startswith('kanban'))
        self.assertEqual(self.env.ref('retail_insights.menu_daily_brief').action,
                         self.env.ref('retail_insights.action_daily_brief_latest'))

    def test_the_ceo_and_the_cco_get_it_too(self):
        """the brief goes to the GM, the CEO and the CCO -- the two who only
        watch -- and to nobody else of management."""
        watcher = new_test_user(self.env, login='rc_brief_watch', groups=(
            'base.group_user,retail_dashboard.group_watch_only'))
        hr = new_test_user(self.env, login='rc_brief_hr', groups='base.group_user,hr.group_hr_user')
        brief = self.Brief._retail_build(DAY)
        brief._retail_send()
        self.assertIn(self.gm, brief.recipient_ids)
        self.assertIn(watcher, brief.recipient_ids)
        self.assertNotIn(hr, brief.recipient_ids)
        self.assertTrue(brief.with_user(watcher).page, "and they can open it")

    def test_a_branch_that_fell_against_last_week_is_told(self):
        others = [self._employee("Brief Other %s" % n, department_id=self.branch.id)
                  for n in range(4)]
        week_before = DAY - timedelta(days=7)
        for person in others:
            self._day(person, week_before, actual_check_in=self._at(week_before, 6))
            self._day(person, DAY, state='absent')
        brief = self.Brief._retail_build(DAY)
        # 1 of 5 came yesterday, all of them a week before: five due, enough to compare.
        self.assertIn("Brief Branch: attendance 20%, against 100% the same day last week",
                      brief.body)
        # On the page, a red stripe at the branch's start, not a whole pink row. The test branch's
        # own row: a copied database has real branches that may have fallen too.
        page = str(brief.page)
        row = re.search(r'<tr[^>]*>(?:(?!</tr>).)*Brief Branch(?:(?!</tr>).)*</tr>', page, re.S)
        self.assertTrue(row, "the branch has its row")
        self.assertIn('o_rc_brief_weak', row.group(0))
        self.assertNotIn('table-danger', page)

    def test_the_card_shows_the_chain_from_the_facts_it_was_written_from(self):
        """the list of briefs was dates and counts, and said nothing until
        opened. Each brief is a card with the chain's attendance and its three figures."""
        brief = self.Brief._retail_build(DAY)
        chain = brief.facts['chain']
        self.assertEqual(brief.card_has_rate, chain['rate'] is not None)
        self.assertEqual(brief.card_rate, chain['rate'] or 0)
        self.assertEqual((brief.card_present, brief.card_absent, brief.card_late),
                         (chain['present'], chain['absent'], chain['late']))
        self.assertTrue(brief.card_weekday)
        brief.facts = {}
        self.assertFalse(brief.card_has_rate, "an old brief without facts shows no figures")

    def test_the_morning_run_sends_yesterday_once(self):
        first = self.Brief._cron_retail_daily_brief(force=True)
        again = self.Brief._cron_retail_daily_brief(force=True)
        self.assertTrue(first.sent_at)
        self.assertFalse(again, "one brief a day")
        self.assertEqual(self.Brief.search_count([('date', '=', first.date)]), 1)

    def test_the_brief_is_for_management_only(self):
        brief = self.Brief._retail_build(DAY)
        manager = new_test_user(self.env, login='rc_brief_bm',
                                groups='base.group_user,ar_hr.group_team_leader')
        self.assertFalse(self.Brief.with_user(manager).has_access('read'))
        self.assertTrue(brief.with_user(self.gm).body)

    def test_the_page_shows_the_figures_the_branches_and_the_unusual_once(self):
        """one long list was hard on the eye. The page puts the chain in
        figures, each branch in a row, and every unusual pattern in a card of its own."""
        brief = self.Brief._retail_build(DAY)
        # Greater-equal, not equal: the fixture's one person has to be counted, but an
        # exact total asserts that nobody else in the chain was ever present, which is
        # only true of an empty database.
        self.assertGreaterEqual(brief.facts['chain']['present'], 1)

        page = str(brief.page)

        self.assertIn('progress-bar', page)
        self.assertIn('Brief Branch', page)
        note = str(Markup.escape(brief.anomaly_ids[:1].note))
        self.assertEqual(page.count(note), 1, "each unusual pattern is told once")

    def test_a_brief_written_before_the_page_is_worked_out_again(self):
        brief = self.Brief._retail_build(DAY)
        brief.facts = False
        brief.invalidate_recordset(['page'])
        self.assertIn('Brief Branch', str(brief.page))
