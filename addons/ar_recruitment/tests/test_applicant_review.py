"""The applications waiting on HR, one screen for both task cards."""
from odoo.tests import TransactionCase, new_test_user, tagged

from .test_applicant_evaluation import TestApplicantEvaluation


@tagged('post_install', '-at_install')
class TestApplicantReview(TransactionCase):
    # The evaluation tests' own helpers, not their tests.
    _applicant = TestApplicantEvaluation._applicant
    _evaluate = TestApplicantEvaluation._evaluate

    def setUp(self):
        super().setUp()
        self.branch = self.env['hr.department'].create({
            'name': "Review Branch", 'parent_id': self.env.ref('ar_hr.branches_department').id})
        self.cashier = self.env['hr.job'].create({'name': "Review Cashier"})
        self.butcher = self.env['hr.job'].create({'name': "جزار مراجعة"})
        self.env.ref('ar_recruitment.evaluation_template_butcher').job_ids = [
            (4, self.butcher.id)]
        self.Evaluation = self.env['retail.applicant.evaluation']
        self.new = self._applicant(self.cashier)
        self.passed = self._applicant(self.butcher)
        self._evaluate(self.passed, 'suitable', '1')
        recruiter = new_test_user(
            self.env, login='rc_review_recruiter',
            groups='base.group_user,hr_recruitment.group_hr_recruitment_user')
        self.Board = self.env['retail.task.board'].with_user(recruiter)

    def test_each_pile_is_found_and_said(self):
        Applicant = self.env['hr.applicant']
        self.assertIn(self.new, Applicant.search([('retail_review_queue', '=', 'new')]))
        self.assertNotIn(self.passed, Applicant.search([('retail_review_queue', '=', 'new')]))
        self.assertIn(self.passed, Applicant.search([('retail_review_queue', '=', 'passed')]))
        self.assertEqual((self.new | self.passed).mapped('retail_review_queue'),
                         ['new', 'passed'])

    def test_both_cards_open_the_one_screen_on_their_own_pile(self):
        for key, pile in (('applications_new', 'queue_new'), ('candidates_decide', 'queue_passed')):
            action = self.Board.action_open_task(key)
            self.assertEqual(action['res_model'], 'hr.applicant')
            self.assertEqual(action['view_id'][0] if isinstance(action['view_id'], (list, tuple))
                             else action['view_id'],
                             self.env.ref('ar_recruitment.view_applicant_review_list').id)
            self.assertEqual(action['context'].get('search_default_%s' % pile), 1, key)
            self.assertEqual(action['context']['retail_quick_filters'],
                             ['queue_new', 'queue_passed'])
            found = self.env['hr.applicant'].search(action['domain'])
            self.assertIn(self.new, found)
            self.assertIn(self.passed, found)

    def test_the_card_counts_its_own_pile_only(self):
        tasks = {task['key']: task for task in self.Board._retail_tasks() if task}
        self.assertEqual(tasks['candidates_decide']['count'], self.env['hr.applicant'].search_count(
            [('retail_review_queue', '=', 'passed')]))
        self.assertEqual(tasks['applications_new']['count'], self.env['hr.applicant'].search_count(
            [('retail_review_queue', '=', 'new')]))
