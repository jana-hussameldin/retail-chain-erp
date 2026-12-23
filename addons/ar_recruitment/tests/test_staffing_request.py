"""HR records what a branch needs, decides, the job opens, the request fills."""
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.ar_recruitment.tests.common import accept_with_trial


@tagged('post_install', '-at_install')
class TestStaffingRequest(TransactionCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self.env['hr.department'].create({'name': "Staffing Branch",
                                                        'parent_id': root.id})
        self.hr_user = new_test_user(
            self.env, login='rc_staff_hr',
            groups='base.group_user,hr.group_hr_user,hr_recruitment.group_hr_recruitment_user')
        self.second_officer = new_test_user(
            self.env, login='rc_staff_hr2',
            groups='base.group_user,hr.group_hr_user,hr_recruitment.group_hr_recruitment_user')
        self.job = self.env['hr.job'].create({'name': "Staffing Cashier", 'no_of_recruitment': 0})
        self.ops_user = new_test_user(self.env, login='rc_staff_ops',
                                      groups='base.group_user,ar_hr.group_operations_manager')

    def _open(self, request):
        """HR approves, and the job opens."""
        request.with_user(self.hr_user).action_approve()

    def _request(self, quantity=2):
        Request = self.env['retail.staffing.request'].with_user(self.hr_user)
        return Request.create({'department_id': self.branch.id, 'job_id': self.job.id,
                               'quantity': quantity, 'reason': 'resignation'})

    def test_hr_opens_the_job_and_nobody_else_does(self):
        request = self._request()
        leader = new_test_user(self.env, login='rc_staff_leader',
                               groups='base.group_user,ar_hr.group_team_leader')
        self.assertFalse(request.with_user(leader).has_access('read'))
        with self.assertRaises(UserError):
            request.with_user(leader).action_approve()
        asked = self._request()
        asked.with_user(self.ops_user).action_approve()
        self.assertEqual(asked.state, 'draft', "operations only asks HR")

        request.with_user(self.hr_user).action_approve()
        self.assertEqual(request.state, 'approved', "HR opens the position itself")
        self.assertNotEqual(request.gm_state, 'pending')
        self.assertEqual(self.job.no_of_recruitment, 2)
        if 'is_published' in self.job._fields:
            self.assertTrue(self.job.is_published)

    def test_a_candidate_for_the_job_joins_the_request_and_hiring_fills_it(self):
        request = self._request(quantity=1)
        self._open(request)

        applicant = self.env['hr.applicant'].create({'partner_name': "Joins The Request",
                                                     'job_id': self.job.id})
        self.assertEqual(applicant.staffing_request_id, request)
        self.assertEqual(applicant.department_id, self.branch)

        # Both interviews first: HR's, then another officer's decision.
        applicant.retail_hr_interview_notes = "Passed"
        applicant.with_user(self.hr_user).action_retail_pass_hr()
        decision = applicant.retail_decision_ids
        self.assertNotEqual(decision.decider_id, self.hr_user)
        accept_with_trial(decision, decision.decider_id)
        hired = self.env['hr.recruitment.stage'].search([('hired_stage', '=', True)], limit=1)
        applicant.write({'stage_id': hired.id})
        self.assertEqual(request.state, 'done', "one asked for, one hired: filled")

    def test_refusing_needs_the_reason(self):
        request = self._request()
        with self.assertRaises(UserError):
            request.with_user(self.hr_user).action_refuse()
        request.refusal_reason = "Covered by a transfer"
        request.with_user(self.hr_user).action_refuse()
        self.assertEqual(request.state, 'refused')

    def test_the_job_opens_with_the_places_asked_for(self):
        request = self._request(quantity=3)

        self._open(request)

        self.assertEqual(request.state, 'approved')
        self.assertTrue(self.job.is_published)
        self.assertEqual(self.job.no_of_recruitment, 3)

    def test_the_job_leaves_the_website_once_no_branch_has_it_open(self):
        request = self._request(quantity=1)
        self._open(request)
        self.assertTrue(self.job.is_published)

        request.with_user(self.hr_user).action_done()

        self.assertFalse(self.job.is_published)
        self.assertEqual(self.job.no_of_recruitment, 0)
