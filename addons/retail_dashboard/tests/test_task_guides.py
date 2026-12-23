"""Zaki explains every card of My Tasks: what it is, its steps, and when it leaves the board."""
from unittest.mock import patch

from odoo.tests import TransactionCase, new_test_user, tagged

# Every card a module adds, by key -- those that only show on a condition (a late roster, a new
# hire, a directive) as well. A card added without its guide fails here.
ALL_KEYS = [
    # ar_attendance
    'overtime', 'closes_to_approve', 'manual_attendance_requests', 'roster_late',
    'permission_requests', 'errand_requests', 'forgotten_punches', 'unknown_punches',
    'onboarding_hr', 'onboarding_shift', 'roster_followup',
    'overtime_exceptions', 'silent_terminals', 'no_scans',
    # ar_leave
    'absence_streak', 'absence_approve', 'absence_errand', 'leave_carryover',
    'leave_manager', 'leave_hr', 'leave_officer', 'gm_leave_cash',
    # ar_payroll
    'payroll_not_ready', 'gm_wage_changes', 'gm_settlements', 'gm_violations',
    'payslips_to_approve', 'waivers_to_confirm', 'gm_holiday_cash', 'ops_settlement_undo',
    'charges_hr', 'charges_gm', 'charges_operations', 'directives_open', 'sick_refunds',
    # ar_recruitment
    'probation_reviews', 'applicants_to_decide',
    'staffing_requests', 'applications_new', 'candidates_decide', 'gm_staffing_gm',
    'gm_staffing_operations',
    # ar_travel, ar_hr, this module
    'travel', 'assigned_tasks', 'resignations_new', 'resignations_clear', 'returns_hr',
    'expenses_finance', 'expenses_gm',
]


@tagged('post_install', '-at_install')
class TestTaskGuides(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Board = self.env['retail.task.board']
        self.general = self.Board.fetch_task_guides(['no_such_card'])['no_such_card']

    def _board_users(self):
        """One of each role whose board holds cards: HR, the General Manager, operations, the
        expense approvers, and a team leader."""
        leader = new_test_user(self.env, login='rc_guides_leader',
                               groups='base.group_user,ar_hr.group_team_leader')
        return [
            new_test_user(self.env, login='rc_guides_hr', groups=(
                'hr.group_hr_user,hr_recruitment.group_hr_recruitment_user,'
                'hr_holidays.group_hr_holidays_user')),
            new_test_user(self.env, login='rc_guides_gm', groups='base.group_user,ar_hr.group_ceo'),
            new_test_user(self.env, login='rc_guides_ops',
                          groups='base.group_user,ar_hr.group_operations_manager'),
            new_test_user(self.env, login='rc_guides_expenses', groups=(
                'base.group_user,ar_expense_approval.group_expense_approver,'
                'ar_expense_approval.group_expense_approver_gm')),
            leader,
            self.env.ref('base.user_admin'),
        ]

    def _assert_explained(self, guide, key):
        self.assertNotEqual(guide, self.general, "%s has no guide of its own" % key)
        self.assertTrue(guide['what'], key)
        self.assertGreaterEqual(len(guide['steps']), 2, key)
        self.assertTrue(all(guide['steps']), key)
        self.assertTrue(guide['done'], key)

    def test_every_card_there_is_has_its_own_guide(self):
        guides = self.Board.fetch_task_guides(ALL_KEYS)
        self.assertEqual(set(guides), set(ALL_KEYS))
        for key in ALL_KEYS:
            with self.subTest(key=key):
                self._assert_explained(guides[key], key)

    def test_every_card_each_role_is_given_is_listed_and_explained(self):
        """Each role's own board, counted or not: a new card that nobody listed above fails."""
        for user in self._board_users():
            board = self.Board.with_user(user).with_context(
                allowed_company_ids=user.company_ids.ids)
            keys = {task['key'] for task in board._retail_tasks() if task}
            self.assertTrue(keys, user.login)
            guides = board.fetch_task_guides(sorted(keys))
            for key in keys:
                with self.subTest(user=user.login, key=key):
                    self.assertIn(key, ALL_KEYS)
                    self._assert_explained(guides[key], key)

    def test_a_card_nobody_explains_gets_the_general_word(self):
        self.assertFalse(self.general['what'])
        self.assertEqual(len(self.general['steps']), 2)
        self.assertTrue(self.general['done'])

    def test_the_board_names_the_guide_of_each_card(self):
        fake = [{'key': 'roster_late', 'label': "Roster", 'count': 1, 'icon': 'fa-a', 'tone': 'danger',
                 'sequence': 1, 'model': 'res.partner', 'domain': [], 'action': None,
                 'context': None, 'guide': 'roster_followup'},
                {'key': 'travel', 'label': "Travel", 'count': 2, 'icon': 'fa-b',
                 'tone': 'warning', 'sequence': 2, 'model': 'res.partner', 'domain': [],
                 'action': None, 'context': None}]
        with patch.object(type(self.Board), '_retail_tasks', lambda board: list(fake)):
            tasks = self.Board._retail_task_list()
        self.assertEqual([task['guide'] for task in tasks], ['roster_followup', 'travel'])

    def test_the_overtime_steps_name_the_readers_own_buttons(self):
        # The General Manager approves overtime, a month at a time.
        gm = self._board_users()[1]
        steps = self.Board.with_user(gm).fetch_task_guides(['overtime'])['overtime']['steps']
        self.assertIn("Approve the month", ' '.join(steps))

    def test_the_guides_are_in_the_readers_language(self):
        self.env['res.lang']._activate_lang('ar_001')
        guide = self.Board.with_context(lang='ar_001').fetch_task_guides(['travel'])['travel']
        self.assertIn("بدل سفر", guide['what'])
        self.assertIn("«اعتماد»", guide['steps'][-1])

    def test_zaki_in_his_corner_reads_a_card_and_it_carries_no_badge(self):
        """no «How?» badge on the cards; resting on a card has Zaki, in his
        corner, say how it is counted, as for the figures below -- on the board and in My Tasks."""
        from odoo.tools.misc import file_open
        def read(path):
            with file_open('retail_dashboard/static/src/' + path) as handle:
                return handle.read()
        template = read('components/tasks_bar.xml')
        self.assertNotIn('rc_task_how', template)
        self.assertNotIn('rc_task_pop', template)
        self.assertIn('this.rest(task, ev)', template)
        self.assertIn('this.leave(task)', template)
        self.assertIn('zaki="zaki"', read('dashboard.xml'))
        self.assertIn('zaki="zaki"', read('branch_home.xml'))
        self.assertIn('<Zaki zaki="zaki"/>', read('branch_home.xml'))
        every = self.Board.fetch_task_guides(['travel'])
        self.assertTrue(every['travel']['what'], "the line a card shows on the pointer")

    def test_every_box_of_my_tasks_tells_zaki_what_it_counts(self):
        """Every big button carries the words Zaki says of it, and the page hands them to him."""
        hr = new_test_user(self.env, login='rc_tiles_hr', groups='base.group_user,hr.group_hr_user')
        home = self.Board.with_user(hr).fetch_home()
        self.assertTrue(home['tiles'])
        for tile in home['tiles']:
            self.assertTrue(tile['how'], tile['key'])
        for figure in (home.get('hr') or {}).get('today') or []:
            self.assertTrue(figure['how'], figure['key'])
        from odoo.tools.misc import file_open
        with file_open('retail_dashboard/static/src/branch_home.xml') as handle:
            template = handle.read()
        self.assertIn("this.zakiRest('tile:' + tile.key", template)
        self.assertIn("this.zakiRest('figure:' + figure.key", template)
