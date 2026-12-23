"""HR interviews everyone; the job's decider takes the second interview."""
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

from odoo.addons.ar_recruitment.models.retail_interview_routing import interview_level_for


@tagged('post_install', '-at_install')
class TestInterviewLevel(TransactionCase):

    def test_the_name_says_who_decides(self):
        for name, level in (("كاشير", 'hr_branch'), ("منسق ممرات", 'hr_branch'),
                            ("جزار", 'hr_branch'), ("أمن", 'hr_branch'),
                            ("مشرف صالة", 'operations'), ("مشرف صاله", 'operations'),
                            ("مدير ليلي", 'operations'), ("نائب مدير فرع", 'operations'),
                            ("مدير فرع", 'gm'), ("مدير  الفرع", 'gm'),
                            ("Branch Manager", 'gm'), ("Cashier", 'hr_branch')):
            self.assertEqual(interview_level_for(name), level, name)

    def test_a_new_job_takes_its_level_from_its_name_unless_hr_chose(self):
        Job = self.env['hr.job']
        self.assertEqual(Job.create({'name': "مشرف صالة اختبار"}).retail_interview_level,
                         'operations')
        self.assertEqual(Job.create({'name': "كاشير اختبار",
                                     'retail_interview_level': 'gm'}
                                    ).retail_interview_level, 'gm')

    def test_the_seed_fills_only_the_jobs_without_a_level(self):
        unset = self.env['hr.job'].create({'name': "مدير فرع اختبار البذر"})
        chosen = self.env['hr.job'].create({'name': "مدير ليلي اختبار البذر"})
        unset.retail_interview_level = False
        chosen.retail_interview_level = 'gm'

        self.env['hr.job']._retail_seed_interview_levels()

        self.assertEqual(unset.retail_interview_level, 'gm')
        self.assertEqual(chosen.retail_interview_level, 'gm', "HR's choice is kept")


@tagged('post_install', '-at_install')
class TestInterviewRouting(TransactionCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        Department = self.env['hr.department']
        self.branch = Department.create({'name': "Routing Branch", 'parent_id': root.id})
        self.other_branch = Department.create({'name': "Routing Other Branch",
                                               'parent_id': root.id})
        self.leader = new_test_user(self.env, login='rc_route_leader',
                                    groups='base.group_user,ar_hr.group_team_leader')
        self.hr = new_test_user(
            self.env, login='rc_route_hr',
            groups='base.group_user,hr.group_hr_user,hr_recruitment.group_hr_recruitment_user')
        officers = 'base.group_user,hr.group_hr_user,hr_recruitment.group_hr_recruitment_user'
        self.decider = new_test_user(self.env, login='rc_route_hr2', groups=officers)
        self.third = new_test_user(self.env, login='rc_route_hr3', groups=officers)
        # Whatever officers the database holds, these three are the ones who decide HR's work.
        self.patch(type(self.env['retail.task.board']), '_retail_hr_deciders',
                   lambda board, *args: self.hr | self.decider | self.third)
        self.gm = self._only_holder('ar_hr.group_ceo', 'rc_route_gm')
        Job = self.env['hr.job']
        self.cashier = Job.create({'name': "كاشير توجيه"})
        self.supervisor = Job.create({'name': "مشرف صالة توجيه"})
        self.branch_manager_job = Job.create({'name': "مدير فرع توجيه"})

    def _only_holder(self, xmlid, login):
        group = self.env.ref(xmlid)
        others = group.user_ids.filtered(lambda u: not u._is_system())
        if others:
            group.write({'user_ids': [(3, user.id) for user in others]})
        return new_test_user(self.env, login=login, groups='base.group_user,%s' % xmlid)

    def _applicant(self, job, name="Routing Candidate"):
        return self.env['hr.applicant'].create({
            'partner_name': name, 'job_id': job.id, 'department_id': self.branch.id,
            'partner_phone': '01000000001', 'qualification': "دبلوم تجارة"})

    def _pass_hr(self, applicant):
        applicant.with_user(self.hr).retail_hr_interview_notes = "Good, calm, two years' work"
        applicant.with_user(self.hr).action_retail_pass_hr()
        return applicant.retail_decision_ids

    def _score_trial(self, decision, user):
        """The decider scores the trial in the decision itself."""
        decision = decision.with_user(user)
        decision.write({
            'evaluation_line_ids': [(1, line.id, {'score': '1'})
                                    for line in decision.evaluation_line_ids],
            'trial_date_start': '2026-10-01', 'trial_date_end': '2026-10-03'})
        return decision

    def _accept(self, decision, user):
        self._score_trial(decision, user).action_accept()

    # ------------------------------------------------------------------ routing per level

    def test_an_ordinary_job_goes_to_another_hr_officer(self):
        applicant = self._applicant(self.cashier)

        decision = self._pass_hr(applicant)

        self.assertEqual(applicant.retail_interview_stage, 'decider')
        self.assertEqual(decision.level, 'hr_branch')
        self.assertEqual(decision.decider_id, self.decider)
        self.assertEqual(decision.department_id, self.branch, "the trial is at the branch")
        self.assertEqual(applicant.stage_id, self.env.ref('hr_recruitment.stage_job3'))

    def test_a_supervisor_goes_to_another_hr_officer(self):
        """The operations manager took a supervisor's second interview until he left: another HR officer than the one who passed the first does."""
        decision = self._pass_hr(self._applicant(self.supervisor))

        self.assertEqual(decision.level, 'operations')
        self.assertTrue(decision.decider_id)
        self.assertNotEqual(decision.decider_id, self.hr)
        self.assertTrue(decision.decider_id.has_group('hr.group_hr_user'))

    def test_a_branch_manager_goes_to_the_general_manager(self):
        decision = self._pass_hr(self._applicant(self.branch_manager_job))

        self.assertEqual(decision.level, 'gm')
        self.assertEqual(decision.decider_id, self.gm)

    def test_the_trial_is_at_the_staffing_requests_branch(self):
        self.cashier.department_id = self.other_branch
        request = self.env['retail.staffing.request'].create({
            'department_id': self.branch.id, 'job_id': self.cashier.id, 'quantity': 1,
            'reason': 'resignation', 'state': 'approved'})
        applicant = self.env['hr.applicant'].create({
            'partner_name': "From The Request", 'job_id': self.cashier.id,
            'department_id': self.other_branch.id, 'staffing_request_id': request.id})

        self.assertEqual(self._pass_hr(applicant).department_id, self.branch)

    def test_with_one_hr_officer_nobody_takes_the_second_interview(self):
        self.patch(type(self.env['retail.task.board']), '_retail_hr_deciders',
                   lambda board, *args: self.hr)
        with self.assertRaises(UserError):
            self._pass_hr(self._applicant(self.cashier))

    def test_hr_writes_the_interview_before_passing_it_on(self):
        applicant = self._applicant(self.cashier)
        with self.assertRaises(UserError):
            applicant.with_user(self.hr).action_retail_pass_hr()

    def test_the_pass_button_asks_for_the_interview_there_and_then(self):
        """It opened the refusal «write it first» and sent HR to the tab."""
        applicant = self._applicant(self.cashier)
        action = applicant.with_user(self.hr).action_retail_pass_hr_dialog()
        dialog = self.env[action['res_model']].with_user(self.hr).with_context(
            **action['context']).create({'notes': "Calm, two years at a till"})
        dialog.action_pass()
        self.assertEqual(applicant.retail_hr_interview_notes, "Calm, two years at a till")
        self.assertEqual(applicant.retail_interview_stage, 'decider')

    def test_only_hr_passes_the_hr_interview(self):
        applicant = self._applicant(self.cashier)
        applicant.retail_hr_interview_notes = "Fine"
        with self.assertRaises(UserError):
            applicant.with_user(self.leader).action_retail_pass_hr()

    def test_the_decider_is_told_in_their_chat(self):
        self._pass_hr(self._applicant(self.cashier, name="Chat Routed Candidate"))

        messages = self.env['mail.message'].sudo().search([
            ('model', '=', 'discuss.channel'), ('body', 'ilike', "Chat Routed Candidate"),
            ('author_id', '=', self.env.ref('base.partner_root').id)])
        channel = self.env['discuss.channel'].sudo().browse(messages.mapped('res_id'))
        self.assertIn(self.decider.partner_id, channel.channel_member_ids.partner_id)

    def test_a_database_error_telling_the_decider_does_not_undo_hrs_step(self):
        # The chat swallows its failure: in a savepoint, or the aborted transaction would fail the
        # next query and roll HR's pass back anyway.
        def fails(board, user, text, push=None):
            board.env.cr.execute("SELECT 1 / 0")
        Board = type(self.env['retail.task.board'])
        with patch.object(Board, '_retail_chat', fails), mute_logger(
                'odoo.addons.ar_recruitment.models.retail_interview_routing', 'odoo.sql_db'):
            decision = self._pass_hr(self._applicant(self.cashier, name="Chat Fails Candidate"))
        self.assertEqual(len(decision), 1)
        self.env.cr.execute("SELECT 1")
        self.assertEqual(decision.applicant_id.stage_id, self.env.ref('hr_recruitment.stage_job3'))

    # ------------------------------------------------------------------ the task and the decision

    def _task_count(self, user):
        tasks = self.env['retail.task.board'].with_user(user).fetch_tasks()
        return sum(task['count'] for task in tasks if task['key'] == 'applicants_to_decide')

    def test_the_task_appears_for_the_decider_and_clears_on_the_decision(self):
        decision = self._pass_hr(self._applicant(self.cashier))
        self.assertEqual(self._task_count(self.decider), 1)
        self.assertEqual(self._task_count(self.third), 0)
        self.assertEqual(self._task_count(self.hr), 0, "HR sees it, but it is not HR's to do")

        self._accept(decision, self.decider)

        self.assertEqual(self._task_count(self.decider), 0)
        self.assertEqual(decision.applicant_id.retail_interview_stage, 'accepted')
        self.assertEqual(decision.applicant_id.stage_id,
                         self.env.ref('hr_recruitment.stage_job4'))

    def test_nobody_else_can_decide(self):
        decision = self._pass_hr(self._applicant(self.cashier))

        for user in (self.leader, self.hr, self.third, self.gm):
            # AccessError is a UserError: a decision the user cannot read and one that is not
            # theirs to take both land here.
            with self.assertRaises(UserError, msg=user.login):
                decision.with_user(user).action_accept()
        self.assertEqual(decision.state, 'waiting')

    def test_only_hr_and_the_decider_read_it(self):
        decision = self._pass_hr(self._applicant(self.cashier))
        Decision = self.env['retail.applicant.decision']

        self.assertFalse(Decision.with_user(self.leader).search([('id', '=', decision.id)]))
        self.assertTrue(Decision.with_user(self.decider).search([('id', '=', decision.id)]))
        self.assertFalse(Decision.with_user(self.gm).search([('id', '=', decision.id)]))

    def test_the_decider_reads_the_candidate_and_hrs_interview(self):
        decision = self._pass_hr(self._applicant(self.cashier)).with_user(self.decider)

        self.assertEqual(decision.candidate_phone, '01000000001')
        self.assertIn("دبلوم تجارة", decision.qualification)
        self.assertIn("two years", decision.hr_interview_notes)

    def test_the_decider_changes_the_notes_and_nothing_else(self):
        decision = self._pass_hr(self._applicant(self.cashier)).with_user(self.decider)
        decision.note = "Did well on the floor"
        with self.assertRaises(UserError):
            decision.write({'decider_id': self.third.id})
        with self.assertRaises(UserError):
            decision.write({'state': 'accepted'})

    def test_rejecting_needs_a_reason_and_refuses_the_applicant(self):
        decision = self._pass_hr(self._applicant(self.supervisor))
        with self.assertRaises(UserError):
            decision.with_user(decision.decider_id).action_reject()

        decision.with_user(decision.decider_id).note = "No supervising experience"
        decision.with_user(decision.decider_id).action_reject()

        applicant = decision.applicant_id.with_context(active_test=False)
        self.assertEqual(decision.state, 'rejected')
        self.assertFalse(applicant.active)
        self.assertEqual(applicant.application_status, 'refused')
        self.assertEqual(applicant.retail_interview_stage, 'rejected')

    def test_hr_refusing_the_applicant_closes_the_waiting_decision(self):
        """the decision stayed waiting in the decider's tasks, and accepting it
        made the refused applicant hireable as soon as anybody restored the application."""
        decision = self._pass_hr(self._applicant(self.cashier))
        applicant = decision.applicant_id
        self.assertEqual(self._task_count(self.decider), 1)

        applicant.with_user(self.hr).action_archive()

        self.assertEqual(decision.state, 'rejected')
        self.assertEqual(decision.decided_by, self.hr)
        self.assertTrue(decision.note)
        self.assertEqual(decision.evaluation_id.state, 'done')
        self.assertEqual(decision.evaluation_id.verdict, 'not_suitable')
        self.assertEqual(self._task_count(self.decider), 0)
        with self.assertRaises(UserError):
            decision.with_user(self.decider).action_accept()

        applicant.with_user(self.hr).action_unarchive()
        self.assertEqual(applicant.retail_interview_stage, 'hr',
                         "a restored application is passed by HR again")
        with self.assertRaises(UserError):
            applicant._retail_check_hireable()
        self._pass_hr(applicant)
        self.assertEqual(len(applicant.retail_decision_ids.filtered(
            lambda d: d.state == 'waiting')), 1)

    def test_restoring_an_applicant_rejected_at_the_second_interview_lets_hr_route_him_again(self):
        """Review, left at "rejected", no button could move him again."""
        for how in ('unarchive', 'hr_decision'):
            with self.subTest(how=how):
                decision = self._pass_hr(self._applicant(self.supervisor, name="Second Chance %s" % how))
                decision.with_user(decision.decider_id).note = "Not this time"
                decision.with_user(decision.decider_id).action_reject()
                applicant = decision.applicant_id.with_context(active_test=False).with_user(self.hr)

                if how == 'unarchive':
                    applicant.action_unarchive()
                else:
                    applicant.hr_decision = 'under_review'

                self.assertTrue(applicant.active)
                self.assertEqual(applicant.retail_interview_stage, 'hr')
                self._pass_hr(applicant)
                self.assertEqual(applicant.retail_interview_stage, 'decider')

    def test_a_decision_left_waiting_on_a_refused_applicant_cannot_be_accepted(self):
        """One closed still waits: the decider's button refuses it."""
        decision = self._pass_hr(self._applicant(self.cashier))
        self.env.cr.execute("UPDATE hr_applicant SET active = false WHERE id = %s",
                            [decision.applicant_id.id])
        self.env.invalidate_all()
        decision = self._score_trial(decision, self.decider)

        with self.assertRaises(UserError):
            decision.action_accept()
        self.assertEqual(decision.state, 'waiting')
        self.assertEqual(decision.sudo().applicant_id.retail_interview_stage, 'decider')

    # ------------------------------------------------------------------ nobody hired before both

    def test_nobody_is_hired_before_both_interviews(self):
        hired = self.env['hr.recruitment.stage'].search([('hired_stage', '=', True)], limit=1)
        applicant = self._applicant(self.cashier)
        with self.assertRaises(UserError):
            applicant.write({'stage_id': hired.id})
        with self.assertRaises(UserError):
            applicant.create_employee_from_applicant()
        with self.assertRaises(UserError):
            applicant.hr_decision = 'accepted'

        decision = self._pass_hr(applicant)
        with self.assertRaises(UserError, msg="HR alone is not enough"):
            applicant.write({'stage_id': hired.id})

        self._accept(decision, self.decider)
        applicant.write({'stage_id': hired.id})
        self.assertEqual(applicant.application_status, 'hired')

    def test_an_application_cannot_be_created_already_hired(self):
        hired = self.env['hr.recruitment.stage'].search([('hired_stage', '=', True)], limit=1)
        with self.assertRaises(UserError):
            self.env['hr.applicant'].create({'partner_name': "Born Hired",
                                             'job_id': self.cashier.id, 'stage_id': hired.id})

    def test_an_accepted_applicant_becomes_an_employee(self):
        applicant = self._applicant(self.cashier)
        self._accept(self._pass_hr(applicant), self.decider)

        applicant.create_employee_from_applicant()

        self.assertTrue(applicant.employee_id)

    # ------------------------------------------------------------------ the trial, in the decision

    def test_the_trial_is_scored_in_the_decision(self):
        """one step, not an evaluation and then a decision."""
        decision = self._pass_hr(self._applicant(self.cashier))
        self.assertTrue(decision.evaluation_id, "the trial comes with the decision")
        self.assertTrue(decision.evaluation_line_ids)
        self.assertEqual(decision.evaluation_id.decision_id, decision)

        with self.assertRaises(UserError, msg="accepting needs every criterion scored"):
            decision.with_user(self.decider).action_accept()

        self._accept(decision, self.decider)
        evaluation = decision.evaluation_id
        self.assertEqual(evaluation.state, 'done')
        self.assertEqual(evaluation.verdict, 'suitable')
        self.assertEqual(evaluation.total_score, len(evaluation.line_ids))

    def test_the_trial_is_not_a_second_task(self):
        decision = self._pass_hr(self._applicant(self.cashier))
        tasks = self.env['retail.task.board'].with_user(self.decider).fetch_tasks()
        keys = {task['key']: task['count'] for task in tasks}
        self.assertEqual(keys.get('applicants_to_decide'), 1)
        self.assertFalse(keys.get('candidate_evaluations'), "the trial is part of the decision")
        self.assertTrue(decision.evaluation_id)

    def test_rejecting_closes_the_trial_unsuitable(self):
        decision = self._pass_hr(self._applicant(self.cashier))
        decision.with_user(self.decider).note = "Late both trial days"
        decision.with_user(self.decider).action_reject()
        self.assertEqual(decision.evaluation_id.verdict, 'not_suitable')
        self.assertEqual(decision.evaluation_id.state, 'done')

    def test_nobody_outside_hr_scores_a_trial(self):
        decision = self._pass_hr(self._applicant(self.cashier))
        with self.assertRaises(AccessError):
            self._score_trial(decision, self.leader)

    def test_the_trial_of_a_decision_is_not_submitted_on_its_own(self):
        """Review «not suitable» from the evaluation's own button refused the applicant
        past the decision's required reason, and left the decision waiting."""
        decision = self._pass_hr(self._applicant(self.cashier))
        self._score_trial(decision, self.decider)
        evaluation = decision.evaluation_id.with_user(self.decider)
        evaluation.verdict = 'not_suitable'

        with self.assertRaises(UserError):
            evaluation.action_submit()

        self.assertEqual(evaluation.state, 'draft')
        self.assertTrue(decision.applicant_id.active)
        self.assertEqual(decision.state, 'waiting')

    def test_a_row_does_not_move_into_another_evaluation(self):
        """Review the record rules are checked before the write only, so pointing an
        own row at another branch's evaluation rewrote that evaluation."""
        own = self._pass_hr(self._applicant(self.cashier)).evaluation_id
        other = self.env['retail.applicant.evaluation']._retail_new_for(
            self._applicant(self.cashier, name="Other Branch Candidate"), self.other_branch)
        lines_before = other.line_ids
        attendance_before = other.attendance_ids

        for row in (own.line_ids[:1], own.attendance_ids[:1]):
            with self.subTest(model=row._name), self.assertRaises(UserError):
                row.with_user(self.decider).write({'evaluation_id': other.id})

        self.assertEqual(other.line_ids, lines_before)
        self.assertEqual(other.attendance_ids, attendance_before)
        self.assertEqual(own.line_ids[:1].evaluation_id, own)

    def test_a_supervisor_has_no_branch_trial(self):
        decision = self._pass_hr(self._applicant(self.supervisor))
        self.assertFalse(decision.evaluation_id)
        decision.with_user(decision.decider_id).action_accept()
        self.assertEqual(decision.state, 'accepted')
