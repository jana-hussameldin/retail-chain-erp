from odoo import _, api, models


# The status cards on the applications screen: action_applicant_review's own context, repeated
# here because a task's context replaces the action's when My Tasks opens it.
REVIEW_QUICK = {
    'retail_quick_filters': ['queue_new', 'queue_passed'],
    'retail_quick_tones': {'queue_new': ['fa-file-text-o', 'info'],
                               'queue_passed': ['fa-user-plus', 'ok']},
}


class RetailTaskBoardRecruitment(models.AbstractModel):
    _inherit = 'retail.task.board'

    @api.model
    def _retail_tasks(self):
        tasks = super()._retail_tasks()
        if self.env.user.has_group('hr.group_hr_user'):
            tasks.append(self._task(
                'probation_reviews', _("End of probation reviews"),
                'retail.probation.review', [('state', '=', 'draft')], 'fa-hourglass-end',
                sequence=12, action='ar_recruitment.action_probation_review'))
        # The second interview, whoever it was routed to: an HR officer or the GM. Counted as
        # theirs, not through the rule, which shows HR every one.
        tasks.append(self._task(
            'applicants_to_decide', _("Applicants waiting for your decision"),
            'retail.applicant.decision',
            [('state', '=', 'waiting'), ('decider_id', '=', self.env.uid)],
            'fa-gavel', sequence=11, action='ar_recruitment.action_applicant_decision'))
        if self.env.user.has_group('hr_recruitment.group_hr_recruitment_user'):
            tasks.append(self._task(
                'staffing_requests', _("Staffing requests from the branches"),
                'retail.staffing.request', [('state', '=', 'draft')], 'fa-user-plus',
                sequence=43, action='ar_recruitment.action_staffing_request'))
            # Both open one screen, the applications waiting on HR, on their own status card;
            # hr.applicant.retail_review_queue says which pile is which.
            for key, label, pile, icon, sequence, tone in (
                    ('applications_new', _("New applications to review"), 'new',
                     'fa-file-text-o', 46, 'neutral'),
                    ('candidates_decide', _("Candidates who passed the trial"), 'passed',
                     'fa-user-plus', 44, 'warning')):
                task = self._task(
                    key, label, 'hr.applicant', [('retail_review_queue', '=', pile)], icon,
                    sequence=sequence, tone=tone, action='ar_recruitment.action_applicant_review',
                    context=dict(REVIEW_QUICK, **{'search_default_queue_%s' % pile: 1}))
                if task:
                    task['open_domain'] = [('retail_review_queue', 'in', ['new', 'passed'])]
                tasks.append(task)
        # Opening a position: the General Manager for head office, operations for a branch.
        for group, level in (('ar_hr.group_ceo', 'gm'),
                             ('ar_hr.group_operations_manager', 'operations')):
            if self.env.user.has_group(group):
                tasks.append(self._task(
                    'gm_staffing_%s' % level, _("Positions to approve"),
                    'retail.staffing.request',
                    [('gm_state', '=', 'pending'), ('gm_approver', '=', level)], 'fa-user-plus',
                    sequence=4, action='ar_recruitment.action_staffing_request'))
        return tasks

    @api.model
    def _retail_task_guides(self):
        guides = super()._retail_task_guides()
        decide = self._guide_decide()
        guides.update({
            'probation_reviews': self._guide(
                _("New people at the end of their probation: whether they stay."),
                [_("Open each review, ask the branch about the person and rate them."),
                 _("Choose to keep them on or end the service, then press “Approve”.")],
                _("It leaves this list once it is approved.")),
            'applicants_to_decide': self._guide(
                _("Applicants HR interviewed and passed on to you: the second interview is "
                  "yours."),
                [_("Open each one: HR's interview notes, the job and the experience."),
                 _("Meet them. For a branch job, rate the trial on the same screen."),
                 _("Press “Accept”, or “Reject” with the reason.")],
                _("It leaves this list once each one is accepted or rejected.")),
            'staffing_requests': self._guide(
                _("Branches asking for people: the job, how many and why."),
                [_("Open each request and check the branch really is short."),
                 _("Press “Approve and open the job” to start hiring, or “Refuse”.")]),
            'applications_new': self._guide(
                _("Applications that came in and nobody has looked at yet."),
                [_("Open each one, read it and call the applicant."),
                 _("Set the HR interview: the application moves on by itself."),
                 _("Not suitable: refuse it, and “Send the refusal on WhatsApp”.")],
                _("It leaves this list once the interview is set or the application is "
                  "refused.")),
            'candidates_decide': self._guide(
                _("Candidates whose trial in the branch came back suitable: the next word is "
                  "HR's."),
                [_("Open each one and read the branch's evaluation."),
                 _("Write how the HR interview went, then press “Passed the HR interview”: it "
                   "goes to whoever decides.")],
                _("It leaves this list once it is passed on or refused.")),
            'gm_staffing_*': self._guide(
                _("Requests to open a position, waiting for your approval before hiring "
                  "starts."),
                [_("Open each one: the branch, the job, how many and why."), decide]),
        })
        return guides
