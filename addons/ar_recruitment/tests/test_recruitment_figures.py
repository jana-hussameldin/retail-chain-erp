"""The recruitment figures the dashboard reads: right counts, numbers only, and nothing for a
branch account (house rule 10)."""
from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.ar_recruitment.tests.common import accept_with_trial


@tagged('post_install', '-at_install')
class TestRecruitmentFigures(TransactionCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        Department = self.env['hr.department']
        self.branch = Department.create({'name': "Figures Branch", 'parent_id': root.id})
        self.other_branch = Department.create({'name': "Figures Other Branch",
                                               'parent_id': root.id})
        self.hr = new_test_user(
            self.env, login='rc_fig_hr',
            groups='base.group_user,hr.group_hr_user,hr_recruitment.group_hr_recruitment_user')
        self.gm = new_test_user(self.env, login='rc_fig_gm', groups='base.group_user,ar_hr.group_ceo')
        self.leader = new_test_user(self.env, login='rc_fig_leader',
                                    groups='base.group_user,ar_hr.group_team_leader')
        new_test_user(
            self.env, login='rc_fig_hr2',
            groups='base.group_user,hr.group_hr_user,hr_recruitment.group_hr_recruitment_user')
        self.job = self.env['hr.job'].create({'name': "Figures Cashier", 'no_of_recruitment': 0})
        self.env['retail.staffing.request'].create({
            'department_id': self.branch.id, 'job_id': self.job.id, 'quantity': 3,
            'reason': 'expansion', 'state': 'approved'})
        Applicant = self.env['hr.applicant']
        self.waiting = Applicant.create({'partner_name': "Figures Waiting",
                                         'job_id': self.job.id, 'department_id': self.branch.id})
        self.hired = Applicant.create({'partner_name': "Figures Hired",
                                       'job_id': self.job.id, 'department_id': self.branch.id})
        self.hired.retail_hr_interview_notes = "Passed"
        self.hired.with_user(self.hr).action_retail_pass_hr()
        self.second = Applicant.create({'partner_name': "Figures Second",
                                        'job_id': self.job.id, 'department_id': self.branch.id})
        self.second.retail_hr_interview_notes = "Passed"
        self.second.with_user(self.hr).action_retail_pass_hr()
        decision = self.hired.retail_decision_ids
        accept_with_trial(decision, decision.decider_id)
        hired_stage = self.env['hr.recruitment.stage'].search([('hired_stage', '=', True)],
                                                              limit=1)
        self.hired.write({'stage_id': hired_stage.id})
        self.today = fields.Date.context_today(self.hr)

    def _figures(self, user, **kwargs):
        return self.env['hr.applicant'].with_user(user)._retail_recruitment_figures(
            self.today - timedelta(days=1), self.today + timedelta(days=1), **kwargs)

    def test_hr_and_the_general_manager_get_the_counts(self):
        for user in (self.hr, self.gm):
            figures = self._figures(user, department_ids=self.branch.ids)
            self.assertEqual(figures['received'], 3, user.login)
            self.assertEqual(figures['by_stage'], {
                'hr_interview': 1, 'second_interview': 1, 'accepted': 0, 'hired': 1,
                'refused': 0}, user.login)
            self.assertEqual(figures['hired'], 1, user.login)
            self.assertIsNotNone(figures['time_to_hire_days']['median'])
            self.assertEqual(figures['open_jobs'], 1)
            self.assertEqual(figures['open_places'], 2, "three asked for, one hired")
            self.assertEqual(figures['by_branch'], [
                {'id': self.branch.id, 'name': self.branch.display_name, 'count': 3}])
            self.assertEqual(sum(day['count'] for day in figures['by_day']), 3)

    def test_the_figures_carry_no_applicant(self):
        text = str(self._figures(self.gm))
        for applicant in (self.waiting, self.hired, self.second):
            self.assertNotIn(applicant.partner_name, text)

    def test_a_team_leader_gets_nothing(self):
        self.assertEqual(self._figures(self.leader), {})

    def test_the_owner_watching_gets_the_counts(self):
        watch = self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False)
        if not watch:
            self.skipTest("retail_dashboard is not installed")
        owner = new_test_user(self.env, login='rc_fig_owner', groups='base.group_user')
        owner.group_ids |= watch
        self.assertEqual(self._figures(owner, department_ids=self.branch.ids)['received'], 3)

    def test_an_applicant_keeps_the_branch_when_the_job_gets_a_department(self):
        """Counted by the branch they applied to: setting the shared job's department, or Odoo
        working it out again, must not move them; only an applicant without one takes it."""
        self.job.department_id = self.other_branch
        applied = self.waiting | self.hired | self.second
        self.assertEqual(applied.mapped('department_id'), self.branch)
        fresh = self.env['hr.applicant'].create({'partner_name': "Figures Fresh", 'job_id': self.job.id})
        self.assertEqual(fresh.department_id, self.other_branch)

    def test_another_branch_counts_none_of_these(self):
        figures = self._figures(self.hr, department_ids=self.other_branch.ids)
        self.assertEqual((figures['received'], figures['hired'], figures['open_jobs']), (0, 0, 0))
        self.assertIsNone(figures['time_to_hire_days']['median'])
