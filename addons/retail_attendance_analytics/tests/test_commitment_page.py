"""The commitment ranking, checked against attendance days built by hand.

A share is committed days out of counted days. Committed: within the rules, covered by a
permission, on an official errand. Not committed: a warning, a deduction, an absence. Out of the
count on both sides: rest days, approved leave, and days still in review.

The days sit in 2024, before the chain had any, and every query is scoped to the branches built
here, so nothing a real database holds can move a figure.
"""
import json
from datetime import date, datetime, timedelta

from freezegun import freeze_time

from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.retail_attendance_analytics.models.retail_commitment import (
    COMMITMENT_ACTION, COMMITTED_STATES, MIN_COUNTED_DAYS)

START = date(2024, 3, 1)
WINDOW = {'period': 'custom', 'date_from': '2024-03-01', 'date_to': '2024-04-30'}


class CommitmentCase(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Analytics = self.env['retail.attendance.analytics']
        self.Day = self.env['retail.attendance.day']
        self.root = self.env.ref('ar_hr.branches_department')
        self.north = self._branch("Commitment North")
        self.south = self._branch("Commitment South")

    def _branch(self, name):
        location = self.env['hr.work.location'].create({
            'name': name, 'address_id': self.env.company.partner_id.id})
        return self.env['hr.department'].create({
            'name': name, 'parent_id': self.root.id, 'work_location_id': location.id})

    def _employee(self, name, department, **values):
        return self.env['hr.employee'].create(
            {'name': name, 'department_id': department.id, **values})

    def _days(self, employee, *runs, start=START, late=None):
        """One day after another from `start`: runs of (state, how many). `late` gives the minutes
        late that every day of a state carries."""
        day = start
        for state, count in runs:
            for _index in range(count):
                self.Day.create({'employee_id': employee.id, 'date': day, 'state': state,
                                 'late_minutes': (late or {}).get(state, 0)})
                day += timedelta(days=1)
        return employee

    def _share(self, domain):
        """The share a list of days shows when it is opened: the figure, counted a second way."""
        days = self.Day.search(domain)
        committed = days.filtered(lambda day: day.state in COMMITTED_STATES)
        return round(100.0 * len(committed) / len(days), 1)


@tagged('post_install', '-at_install')
class TestCommitmentRanking(CommitmentCase):

    def _filters(self, branches=None):
        branches = branches if branches is not None else self.north | self.south
        return dict(WINDOW, branch_ids=branches.ids)

    def _figures(self, branches=None):
        filters = self._filters(branches)
        return self.Analytics._commitment(filters, self.Analytics._window(filters))

    def _page(self, branches=None, user=None):
        Analytics = self.Analytics.with_user(user) if user else self.Analytics
        return Analytics.get_page_data('commitment', self._filters(branches))

    def _branch_row(self, figures, branch):
        return next(row for row in figures['branches'] if row['branch'] == branch)

    def _card(self, payload, key):
        return next(card for card in payload['cards'] if card['key'] == key)

    def _block(self, payload, key):
        return next(block for block in payload['blocks'] if block['key'] == key)

    # ------------------------------------------------------------------ the shares

    def test_a_branch_share_is_weighted_by_days_not_an_average_of_people(self):
        """10 of 10 and 15 of 30: an average of the two shares says 75%, the days say 25 of 40."""
        self._days(self._employee("Commitment Few", self.north), ('ok', 10))
        self._days(self._employee("Commitment Many", self.north), ('ok', 15), ('warning', 15))

        north = self._branch_row(self._figures(), self.north)

        self.assertEqual((north['committed'], north['counted']), (25, 40))
        self.assertAlmostEqual(north['rate'], 0.625)

    def test_people_in_a_sub_department_count_for_their_branch(self):
        tills = self.env['hr.department'].create(
            {'name': "Commitment Tills", 'parent_id': self.north.id})
        cashier = self._days(self._employee("Commitment Cashier", tills),
                             ('ok', 9), ('absent', 1))

        north = self._branch_row(self._figures(), self.north)

        self.assertEqual((north['committed'], north['counted']), (9, 10))
        self.assertEqual([person['employee'] for person in north['people']], [cashier])

    def test_the_best_branch_comes_first(self):
        self._days(self._employee("Commitment North One", self.north),
                   ('ok', 6), ('deduction', 4))
        self._days(self._employee("Commitment South One", self.south), ('ok', 8), ('absent', 2))

        page = self._page()
        ranking = self._block(page, 'branches')
        best = self._card(page, 'best_branch')

        self.assertEqual([item['id'] for item in ranking['items']], [self.south.id, self.north.id])
        self.assertEqual([item['value'] for item in ranking['items']], [80.0, 60.0])
        self.assertEqual((best['value'], best['caption']), (80.0, self.south.name))

    def test_errands_and_permissions_are_kept_rest_leave_and_review_are_not_counted(self):
        person = self._days(self._employee("Commitment Mixed", self.north),
                            ('ok', 8), ('permission', 1), ('mission', 1), ('warning', 2),
                            ('rest', 4), ('leave', 3), ('review', 5))

        figures = self._figures()
        row = figures['people'][0]

        self.assertEqual(row['employee'], person)
        self.assertEqual((row['committed'], row['counted']), (10, 12))
        self.assertEqual(figures['counted']['value'], 12)
        self.assertEqual(figures['review']['value'], 5)

    def test_the_page_says_how_many_days_it_rests_on_and_how_many_wait_in_review(self):
        self._days(self._employee("Coverage Ranked", self.north),
                   ('ok', 9), ('absent', 1), ('review', 5))
        self._days(self._employee("Coverage Short", self.south), ('ok', 3), ('review', 2))

        coverage = self._block(self._page(), 'coverage')
        items = {item['key']: item for item in coverage['items']}

        self.assertEqual(items['counted']['value'], 13)
        self.assertEqual(self.Day.search_count(items['counted']['domain']), 13)
        self.assertEqual(items['review']['value'], 7)
        self.assertEqual(self.Day.search_count(items['review']['domain']), 7)
        self.assertIn('7', items['review']['label'])
        self.assertEqual(items['ranked']['value'], 1, "three counted days are not enough to rank")
        self.assertIn(str(MIN_COUNTED_DAYS), coverage['note'])

    # ------------------------------------------------------------------ who is ranked

    def test_fewer_than_ten_counted_days_are_not_ranked_but_count_for_the_branch(self):
        self._days(self._employee("Commitment Nine", self.north),
                   ('ok', MIN_COUNTED_DAYS - 1), ('rest', 5))
        steady = self._days(self._employee("Commitment Ten", self.north),
                            ('ok', 9), ('warning', 1))

        figures = self._figures()
        north = self._branch_row(figures, self.north)

        self.assertEqual([person['employee'] for person in figures['people']], [steady])
        self.assertEqual((north['committed'], north['counted']), (18, 19))

    def test_equal_shares_go_to_fewer_absences_deductions_and_minutes_then_more_days(self):
        """All six at 90%. The order is the owner's: fewer absences, then fewer days with a
        deduction, then fewer minutes late, then more days counted."""
        two_absences = self._days(self._employee("Tie Two Absences", self.north),
                                  ('ok', 18), ('absent', 2))
        one_absence = self._days(self._employee("Tie One Absence", self.north),
                                 ('ok', 18), ('absent', 1), ('deduction', 1))
        two_deductions = self._days(self._employee("Tie Two Deductions", self.north),
                                    ('ok', 18), ('deduction', 2))
        sixty_late = self._days(self._employee("Tie Sixty Late", self.north),
                                ('ok', 18), ('deduction', 1), ('warning', 1),
                                late={'deduction': 20, 'warning': 40})
        forty_late = self._days(self._employee("Tie Forty Late", self.north),
                                ('ok', 18), ('deduction', 1), ('warning', 1),
                                late={'deduction': 20, 'warning': 20})
        more_days = self._days(self._employee("Tie More Days", self.north),
                               ('ok', 36), ('deduction', 1), ('warning', 3),
                               late={'deduction': 40})
        expected = [more_days, forty_late, sixty_late, two_deductions, one_absence, two_absences]

        figures = self._figures()
        block = self._block(self._page(), 'branch_%s' % self.north.id)

        self.assertEqual([person['employee'] for person in figures['people']], expected)
        self.assertEqual({person['rate'] for person in figures['people']}, {0.9})
        self.assertEqual([item['id'] for item in block['items']], [p.id for p in expected[:5]],
                         "each branch shows its top five")

    def test_archived_people_and_people_with_no_fingerprint_are_left_out(self):
        kept = self._days(self._employee("Commitment Kept", self.north), ('ok', 10))
        gone = self._days(self._employee("Commitment Gone", self.north), ('absent', 10))
        gone.write({'active': False})
        self._days(self._employee("Commitment No Finger", self.north,
                                  no_fingerprint_expected=True), ('absent', 10))

        figures = self._figures()
        north = self._branch_row(figures, self.north)

        self.assertEqual((north['committed'], north['counted']), (10, 10))
        self.assertEqual([person['employee'] for person in figures['people']], [kept])
        self.assertEqual(self.Day.search_count(north['domain']), 10)

    # ------------------------------------------------------------------ the person to reward

    def test_the_most_committed_of_all_is_found_across_branches_not_in_the_best_branch(self):
        """North is the better branch, but the best person works in South."""
        north_best = self._days(self._employee("Spot North Best", self.north),
                                ('ok', 18), ('warning', 2))
        self._days(self._employee("Spot North Other", self.north), ('ok', 18), ('warning', 2))
        star = self._days(self._employee("Spot South Star", self.south),
                          ('ok', 19), ('warning', 1), late={'warning': 12})
        self._days(self._employee("Spot South Weak", self.south), ('ok', 10), ('absent', 10))

        page = self._page()
        branches = self._block(page, 'branches')['items']
        spotlight = self._block(page, 'spotlight')['person']

        self.assertEqual(branches[0]['id'], self.north.id)
        self.assertEqual(spotlight['id'], star.id)
        self.assertEqual(spotlight['branch'], self.south.name)
        self.assertEqual((spotlight['value'], spotlight['committed'], spotlight['counted'],
                          spotlight['late']), (95.0, 19, 20, 12))
        self.assertEqual(self._card(page, 'best_overall')['value'], spotlight['value'])
        self.assertIn(north_best.name, self._card(page, 'best_in_best_branch')['caption'])

    def test_every_branch_names_its_own_most_committed_and_the_best_branch_is_marked(self):
        north_best = self._days(self._employee("Note North Best", self.north), ('ok', 10))
        self._days(self._employee("Note North Next", self.north), ('ok', 9), ('absent', 1))
        south_best = self._days(self._employee("Note South Best", self.south),
                                ('ok', 9), ('warning', 1))
        self._days(self._employee("Note South Short", self.south), ('ok', 5))

        items = {item['id']: item for item in self._block(self._page(), 'branches')['items']}

        self.assertIn(north_best.name, items[self.north.id]['note'])
        self.assertIn('100', items[self.north.id]['note'])
        self.assertIn(south_best.name, items[self.south.id]['note'])
        self.assertIn('90', items[self.south.id]['note'])
        self.assertEqual((items[self.north.id]['top'], items[self.south.id]['top']), (True, False))

    def test_a_branch_with_nobody_ranked_says_so_on_its_row(self):
        self._days(self._employee("Note Only Short", self.south), ('ok', MIN_COUNTED_DAYS - 1))

        row = self._block(self._page(), 'branches')['items'][0]

        self.assertIn(str(MIN_COUNTED_DAYS), row['note'])

    def test_the_person_of_the_period_is_ranked_by_the_same_ties_across_branches(self):
        """Both at 90% with no absence and no deduction: the fewer minutes late wins, whichever
        branch he is in, and the top five across the branches is the ranking's own order."""
        slower = self._days(self._employee("Spot Tie Slower", self.north),
                            ('ok', 18), ('warning', 2), late={'warning': 15})
        quicker = self._days(self._employee("Spot Tie Quicker", self.south),
                             ('ok', 18), ('warning', 2), late={'warning': 5})
        absent = self._days(self._employee("Spot Tie Absent", self.north),
                            ('ok', 18), ('absent', 2))

        page = self._page()
        overall = self._block(page, 'overall')['items']

        self.assertEqual(self._block(page, 'spotlight')['person']['id'], quicker.id)
        self.assertEqual([item['id'] for item in overall], [quicker.id, slower.id, absent.id])
        self.assertIn(self.south.name, overall[0]['secondary'])
        self.assertIn(self.north.name, overall[1]['secondary'])

    def test_a_perfect_score_on_too_few_days_does_not_make_the_person_of_the_period(self):
        self._days(self._employee("Spot Perfect Nine", self.south), ('ok', MIN_COUNTED_DAYS - 1))
        steady = self._days(self._employee("Spot Steady Ten", self.north),
                            ('ok', 9), ('warning', 1))

        page = self._page()

        self.assertEqual(self._block(page, 'spotlight')['person']['id'], steady.id)
        self.assertEqual([item['id'] for item in self._block(page, 'overall')['items']],
                         [steady.id])

    def test_everybody_s_top_five_stops_at_five(self):
        people = [self._days(self._employee("Spot Five %s" % index, self.north),
                             ('ok', 20 - index), ('warning', index))
                  for index in range(7)]

        overall = self._block(self._page(), 'overall')['items']

        self.assertEqual([item['id'] for item in overall], [p.id for p in people[:5]])

    # ------------------------------------------------------------------ every figure opens its days

    def test_every_share_opens_the_days_it_was_counted_from(self):
        self._days(self._employee("Open North A", self.north), ('ok', 7), ('warning', 3))
        self._days(self._employee("Open North B", self.north),
                   ('ok', 12), ('absent', 1), ('review', 2))
        self._days(self._employee("Open South A", self.south),
                   ('mission', 5), ('ok', 5), ('deduction', 2), ('rest', 2))

        page = self._page()

        for card in page['cards']:
            with self.subTest(card=card['key']):
                self.assertEqual(self._share(card['domain']), card['value'])
        rankings = [block for block in page['blocks'] if block['kind'] == 'ranking']
        self.assertEqual(len(rankings), 4,
                         "the branch ranking, everybody's top five, and one list per branch")
        for block in rankings:
            for item in block['items']:
                with self.subTest(block=block['key'], item=item['name']):
                    self.assertEqual(self._share(item['domain']), item['value'])
        spotlight = self._block(page, 'spotlight')['person']
        self.assertEqual(self._share(spotlight['domain']), spotlight['value'])

    def test_with_nothing_counted_the_cards_say_so_instead_of_zero(self):
        page = self._page()

        for card in page['cards']:
            with self.subTest(card=card['key']):
                self.assertIsNone(card['value'], "0% would read as a verdict on everybody")
                self.assertTrue(card['caption'])
        self.assertEqual(self._block(page, 'branches')['items'], [])
        self.assertIsNone(self._block(page, 'spotlight')['person'])
        self.assertEqual(self._block(page, 'overall')['items'], [])

    # ------------------------------------------------------------------ who is looking

    def test_a_team_leader_is_ranked_against_nobody_but_his_own_team(self):
        """House rule 10: nothing of another branch, not even its name or its people's names."""
        user = new_test_user(self.env, login='rc_commitment_manager',
                             groups='base.group_user,ar_hr.group_team_leader')
        leader = self._employee("Commitment North Boss", self.north, user_id=user.id)
        self.north.manager_id = leader
        mine = self._days(self._employee("Commitment Mine", self.north, parent_id=leader.id),
                          ('ok', 9), ('warning', 1))
        theirs = self._days(self._employee("Commitment Theirs", self.south), ('ok', 10))

        page = self.Analytics.with_user(user).get_page_data('commitment', WINDOW)
        text = json.dumps(page, default=str)

        self.assertEqual([item['id'] for item in self._block(page, 'branches')['items']],
                         [self.north.id])
        self.assertIn(mine.name, text)
        self.assertNotIn(self.south.name, text)
        self.assertNotIn(theirs.name, text)

    def test_the_page_is_open_to_the_roles_the_app_is_open_to(self):
        page = self.env.ref('retail_attendance_analytics.menu_analytics_commitment')
        overview = self.env.ref('retail_attendance_analytics.menu_analytics_overview')
        # Team leaders too, who read this page and no other one here.
        branch = self.env.ref('ar_hr.group_team_leader')

        self.assertEqual(page.group_ids, overview.group_ids | branch)
        self.assertEqual(page.action, self.env.ref(COMMITMENT_ACTION))
        self.assertIn('commitment', self.Analytics.get_filter_options()['pages'])


@tagged('post_install', '-at_install')
class TestCommitmentCard(CommitmentCase):
    """«الالتزام هذا الشهر» on the follow-up board, for the owner and the CCO.

    Pinned to 15 April 2024, whose financial month opens on 21 March: no real day is that old.
    """

    def _cards(self, user):
        with freeze_time(datetime(2024, 4, 15, 10, 0)):
            overview = self.env['retail.dashboard'].with_user(user).fetch_overview(
                {'period': 'today'})
        return {card['key']: card for card in overview['cards']}

    def test_the_owner_sees_the_best_branch_and_its_best_person_and_it_opens_the_ranking(self):
        month = date(2024, 3, 21)
        best = self._days(self._employee("Card Best Person", self.south),
                          ('ok', 11), ('warning', 1), start=month)
        self._days(self._employee("Card Second Person", self.south),
                   ('ok', 10), ('absent', 2), start=month)
        self._days(self._employee("Card North Person", self.north),
                   ('ok', 10), ('deduction', 5), start=month)
        ceo = new_test_user(self.env, login='rc_commitment_ceo',
                            groups='base.group_user,ar_hr.group_ceo')

        card = self._cards(ceo)['commitment']

        self.assertEqual(card['value'], round(100.0 * 21 / 24, 1))
        self.assertIn(self.south.name, card['sub'])
        self.assertIn(best.name, card['sub'])
        self.assertIn(str(round(100.0 * 11 / 12, 1)), card['sub'])
        self.assertEqual(card['group'], 'commitment')
        self.assertEqual(card['action'], COMMITMENT_ACTION)
        self.assertEqual(self.env.ref(card['action']).params, {'page': 'commitment'})
        self.assertEqual(self._share(card['domain']), card['value'])

    def test_nobody_else_gets_the_card(self):
        self._days(self._employee("Card Only Person", self.north), ('ok', 12),
                   start=date(2024, 3, 21))
        hr_officer = new_test_user(self.env, login='rc_commitment_hr',
                                   groups='base.group_user,hr.group_hr_user')

        self.assertNotIn('commitment', self._cards(hr_officer))
