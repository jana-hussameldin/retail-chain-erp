"""What the audits found in recruitment: the scores under an evaluation or a probation review are
HR's alone, a staffing request, an evaluation and the interview stage move only through their
buttons, and whoever is told directly is not told again by the reminder."""
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged


class _Branches(TransactionCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        Department = self.env['hr.department']
        self.branch = Department.create({'name': "Audit Branch A", 'parent_id': root.id})
        self.other_branch = Department.create({'name': "Audit Branch B", 'parent_id': root.id})
        self.leader = new_test_user(self.env, login='rc_audit_leader',
                                    groups='base.group_user,ar_hr.group_team_leader')
        self.hr = new_test_user(
            self.env, login='rc_audit_hr',
            groups='base.group_user,hr.group_hr_user,hr_recruitment.group_hr_recruitment_user')
        new_test_user(
            self.env, login='rc_audit_hr2',
            groups='base.group_user,hr.group_hr_user,hr_recruitment.group_hr_recruitment_user')


@tagged('post_install', '-at_install')
class TestScoresAreHrs(_Branches):

    def setUp(self):
        super().setUp()
        job = self.env['hr.job'].create({'name': "Audit Cashier"})
        applicant = self.env['hr.applicant'].create({
            'partner_name': "Audit Candidate", 'job_id': job.id,
            'department_id': self.other_branch.id})
        self.evaluation = self.env['retail.applicant.evaluation']._retail_new_for(
            applicant, self.other_branch)
        employee = self.env['hr.employee'].create({
            'name': "Audit On Probation", 'department_id': self.other_branch.id,
            'job_id': job.id, 'hire_date': fields.Date.today()})
        self.review = self.env['retail.probation.review']._retail_new_for(employee)

    def _children(self):
        return [('retail.applicant.evaluation.line', self.evaluation.line_ids,
                 {'score': '-1'}),
                ('retail.applicant.evaluation.attendance', self.evaluation.attendance_ids,
                 {'check_in': 9.0}),
                ('retail.probation.review.line', self.review.line_ids, {'score': '-1'})]

    def test_nobody_outside_hr_reads_or_rewrites_the_scores(self):
        for model, lines, values in self._children():
            self.assertTrue(lines, model)
            self.assertFalse(self.env[model].with_user(self.leader).has_access('read'), model)
            with self.assertRaises(AccessError, msg=model):
                lines.with_user(self.leader).write(values)

    def test_hr_scores(self):
        for model, lines, values in self._children():
            found = self.env[model].with_user(self.hr).search([('id', 'in', lines.ids)])
            self.assertEqual(found, lines, model)
            found.write(values)


@tagged('post_install', '-at_install')
class TestStaffingRequestMovesOnlyByItsButtons(_Branches):

    def setUp(self):
        super().setUp()
        self.job = self.env['hr.job'].create({'name': "Audit Staffing Job",
                                              'no_of_recruitment': 0})
        self.ops = new_test_user(self.env, login='rc_audit_ops',
                                 groups='base.group_user,ar_hr.group_operations_manager')
        self.request = self.env['retail.staffing.request'].with_user(self.hr).create({
            'department_id': self.branch.id, 'job_id': self.job.id, 'quantity': 1,
            'reason': 'resignation'})

    def test_one_is_not_created_already_approved(self):
        Request = self.env['retail.staffing.request'].with_user(self.hr)
        values = {'department_id': self.branch.id, 'job_id': self.job.id, 'quantity': 1,
                  'reason': 'resignation'}
        with self.assertRaises(UserError):
            Request.create(dict(values, state='approved'))
        request = Request.with_context(default_state='approved').create(dict(values))
        self.assertEqual(request.state, 'draft', "a default in the context sets nothing")

    def test_hr_approves_with_its_button_not_by_writing(self):
        """HR approves a staffing request itself, through the button only."""
        as_hr = self.request.with_user(self.hr)
        for values in ({'state': 'approved'}, {'decided_by': self.hr.id},
                       {'gm_state': 'approved'}):
            with self.subTest(values=values), self.assertRaises(UserError):
                as_hr.write(values)
        self.assertFalse(self.job.is_published)
        as_hr.action_approve()
        self.assertEqual(self.request.state, 'approved')
        self.assertNotEqual(self.request.gm_state, 'pending', "nobody else is asked")

    def test_the_context_key_gives_nobody_hrs_step(self):
        outsider = self.request.with_user(self.ops).with_context(retail_gm_approving=True)
        outsider.action_approve()
        self.assertEqual(self.request.state, 'draft', "it only asks HR")
        with self.assertRaises(UserError):
            outsider.action_retail_gm_approve()
        self.assertEqual(self.request.state, 'draft')

    def test_a_duplicate_starts_again_as_a_draft(self):
        self.request.with_user(self.hr).action_approve()
        openings = self.job.no_of_recruitment
        copy = self.request.with_user(self.hr).copy()
        self.assertEqual(copy.state, 'draft')
        self.assertEqual(copy.requested_by, self.hr)
        self.assertFalse(copy.decided_by or copy.decided_on or copy.gm_state)
        self.job._retail_sync_openings()
        self.assertEqual(self.job.no_of_recruitment, openings, "a copy opens nothing")
        self.request.with_user(self.hr).action_done()
        self.assertFalse(self.job.is_published, "no copy keeps the job open")

    def test_what_was_asked_for_is_fixed_once_decided(self):
        self.request.with_user(self.hr).write({'quantity': 2})
        self.request.with_user(self.hr).action_approve()
        for values in ({'quantity': 10}, {'job_id': self.env['hr.job'].create(
                {'name': "Audit Other Job"}).id}, {'department_id': self.other_branch.id}):
            with self.assertRaises(UserError, msg=str(values)):
                self.request.with_user(self.hr).write(values)
        self.assertEqual(self.request.quantity, 2)

    def test_the_buttons_still_open_the_job(self):
        self.request.with_user(self.hr).action_approve()
        self.assertEqual(self.request.state, 'approved')
        self.assertEqual(self.request.decided_by, self.hr)
        self.assertTrue(self.job.is_published)

    def test_the_operations_manager_is_asked_nothing(self):
        """He decided a branch's staffing request until he left."""
        Board = type(self.env['retail.task.board'])
        told = []
        with patch.object(Board, '_retail_task_told',
                          lambda self, user, key: told.append((user, key))):
            self.request.with_user(self.hr).action_approve()
        self.assertNotIn(self.ops, [user for user, _key in told])
        self.assertEqual(self.request.state, 'approved')


@tagged('post_install', '-at_install')
class TestDeciderToldOnce(_Branches):

    def test_the_decider_told_directly_is_marked_as_told(self):
        new_test_user(self.env, login='rc_audit_gm', groups='base.group_user,ar_hr.group_ceo')
        job = self.env['hr.job'].create({'name': "مدير فرع تدقيق"})
        applicant = self.env['hr.applicant'].create({
            'partner_name': "Audit Decided", 'job_id': job.id, 'department_id': self.branch.id,
            'partner_phone': '01000000002', 'qualification': "دبلوم تجارة"})
        applicant.retail_hr_interview_notes = "Passed"
        Board = type(self.env['retail.task.board'])
        told = []
        with patch.object(Board, '_retail_task_told',
                          lambda self, user, key: told.append((user, key))):
            applicant.with_user(self.hr).action_retail_pass_hr()
        decision = applicant.retail_decision_ids
        self.assertTrue(decision.decider_id)
        self.assertIn((decision.decider_id, 'applicants_to_decide'), told)


@tagged('post_install', '-at_install')
class TestEvaluationMovesOnlyItsOwnApplication(_Branches):
    """Submitting an evaluation refuses or advances its application under sudo, so which
    application it names, and how far it got, are written by its own steps only."""

    def setUp(self):
        super().setUp()
        job = self.env['hr.job'].create({'name': "Audit Evaluated Cashier"})
        Applicant = self.env['hr.applicant']
        self.applicant = Applicant.create({'partner_name': "Audit Own Candidate",
                                           'job_id': job.id, 'department_id': self.branch.id})
        self.elsewhere = Applicant.create({'partner_name': "Audit Other Candidate",
                                           'job_id': job.id,
                                           'department_id': self.other_branch.id})
        self.evaluation = self.env['retail.applicant.evaluation']._retail_new_for(
            self.applicant, self.branch)

    def _score(self, user, verdict):
        evaluation = self.evaluation.with_user(user)
        evaluation.line_ids.write({'score': '-1'})
        evaluation.write({'verdict': verdict, 'feedback': "Seen on the floor",
                          'date_start': '2026-10-01', 'date_end': '2026-10-03'})
        return evaluation

    def test_hr_cannot_point_an_evaluation_at_another_application(self):
        evaluation = self.evaluation.with_user(self.hr)
        for values in ({'applicant_id': self.elsewhere.id}, {'state': 'draft'},
                       {'department_id': self.other_branch.id}, {'result': "Moved"},
                       {'evaluated_by': self.hr.id}, {'candidate_name': "Someone"}):
            with self.subTest(values=values), self.assertRaises(UserError):
                evaluation.write(values)
        self.assertEqual(self.evaluation.applicant_id, self.applicant)

    def test_nor_create_one_against_it(self):
        values = {'applicant_id': self.elsewhere.id, 'department_id': self.branch.id,
                  'template_id': self.evaluation.template_id.id}
        for user in (self.leader, self.hr):
            with self.subTest(user=user.login), self.assertRaises(UserError):
                self.env['retail.applicant.evaluation'].with_user(user).create(values)

    def test_hr_scores_and_submits_it(self):
        self._score(self.hr, 'not_suitable').action_submit()
        self.assertEqual(self.evaluation.state, 'done')
        self.assertEqual(self.evaluation.evaluated_by, self.hr)
        self.assertTrue(self.evaluation.result)
        self.assertFalse(self.applicant.active)
        self.assertTrue(self.elsewhere.active)

    def test_a_reader_cannot_submit_it(self):
        self._score(self.hr, 'not_suitable')
        reader = new_test_user(self.env, login='rc_audit_ceo',
                               groups='base.group_user,ar_hr.group_ceo')
        for user in (reader, self.leader):
            with self.subTest(user=user.login), self.assertRaises(AccessError):
                self.evaluation.with_user(user).action_submit()
        self.assertEqual(self.evaluation.state, 'draft')
        self.assertTrue(self.applicant.active)

    def test_hr_still_reopens_a_submitted_one(self):
        self._score(self.hr, 'suitable').action_submit()
        self.evaluation.with_user(self.hr).action_reopen()
        self.assertEqual(self.evaluation.state, 'draft')


@tagged('post_install', '-at_install')
class TestInterviewStageMovesOnlyByItsButtons(_Branches):
    """Hiring checks the interview stage, so a recruitment user cannot write it by hand."""

    def setUp(self):
        super().setUp()
        self.job = self.env['hr.job'].create({'name': "Audit Interviewed Cashier"})
        self.applicant = self.env['hr.applicant'].create({
            'partner_name': "Audit Interviewed", 'job_id': self.job.id,
            'department_id': self.branch.id, 'partner_phone': '01000000003'})

    def test_hr_cannot_accept_an_applicant_by_writing_it(self):
        applicant = self.applicant.with_user(self.hr)
        for values in ({'retail_interview_stage': 'accepted'},
                       {'retail_hr_interview_by': self.hr.id},
                       {'retail_hr_interview_on': fields.Datetime.now()}):
            with self.subTest(values=values), self.assertRaises(UserError):
                applicant.write(values)
        self.assertEqual(self.applicant.retail_interview_stage, 'hr')
        with self.assertRaises(UserError):
            applicant.create_employee_from_applicant()

    def test_nor_create_or_copy_one_already_accepted(self):
        Applicant = self.env['hr.applicant'].with_user(self.hr)
        with self.assertRaises(UserError):
            Applicant.create({'partner_name': "Audit Pre-accepted", 'job_id': self.job.id,
                              'retail_interview_stage': 'accepted'})
        self.applicant.sudo().retail_interview_stage = 'accepted'
        copy = self.applicant.with_user(self.hr).copy()
        self.assertEqual(copy.retail_interview_stage, 'hr')

    def test_the_hr_pass_still_sends_it_to_the_decider(self):
        self.applicant.retail_hr_interview_notes = "Passed"
        self.applicant.with_user(self.hr).action_retail_pass_hr()
        self.assertEqual(self.applicant.retail_interview_stage, 'decider')
        self.assertEqual(self.applicant.retail_hr_interview_by, self.hr)
