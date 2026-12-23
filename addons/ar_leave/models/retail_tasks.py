from odoo import _, api, models

from .retail_absence_review import ERRAND_APPROVER_GROUPS
from .hr_leave import MEDICAL_LEAVE_TYPES

# The status cards of the unused-leave screen: its action's own context, repeated here because a
# task's context replaces the action's when My Tasks opens it.
CARRYOVER_QUICK = {
    'retail_quick_filters': ['pending', 'carried', 'cash_due', 'paid'],
    'retail_quick_tones': {'pending': ['fa-hourglass-half', 'warn'],
                               'carried': ['fa-share', 'info'],
                               'cash_due': ['fa-money', 'manual'],
                               'paid': ['fa-check-circle', 'ok']},
}


class RetailTaskBoardLeave(models.AbstractModel):
    _inherit = 'retail.task.board'

    @api.model
    def _retail_tasks(self):
        tasks = super()._retail_tasks()
        user = self.env.user
        quick = {'retail_quick_months': 1,
                 'retail_quick_filters': ['submitted', 'approved'],
                 'retail_quick_summary': 1}

        # Absent several working days in a row, until somebody answers it.
        if user.has_group('hr.group_hr_user'):
            tasks.append(self._task(
                'absence_streak', _("Absent several days in a row"), 'retail.absence.streak',
                [('state', '=', 'open')], 'fa-user-times', sequence=3, tone='danger',
                action='ar_leave.action_absence_streak', context={'search_default_open': 1}))

        # The days absent here and there over the year were a task of their own until the owner took
        # it off: the run above is the one absence task.

        # One task for every absence, the branches' included: HR decides them all.
        if user.has_group('hr.group_hr_user'):
            tasks.append(self._task(
                'absence_approve', _("Absences to approve"),
                'retail.absence.review', [('state', '=', 'submitted')],
                'fa-gavel', sequence=20, action='ar_leave.action_absence_review', date_field='date',
                context=dict(quick, search_default_submitted=1)))

        # The errands HR sent for approval before it approved them itself, to whoever they were sent
        # to: the general manager for head office, the operations manager for the branches.
        roles = [role for role, group in ERRAND_APPROVER_GROUPS.items() if user.has_group(group)]
        if roles:
            tasks.append(self._task(
                'absence_errand', _("Official errands to approve"), 'retail.absence.review',
                [('state', '=', 'errand'), ('errand_approver_role', 'in', roles)],
                'fa-briefcase', sequence=12, action='ar_leave.action_absence_errand_approval',
                context={'search_default_errand': 1}))

        # The unused annual leave HR has to carry or pay, one person at a time.
        if user.has_group('hr.group_hr_user'):
            tasks.append(self._task(
                'leave_carryover', _("Unused leave to decide"), 'retail.leave.carryover',
                [('state', '=', 'pending')], 'fa-calendar-check-o', sequence=30,
                action='ar_leave.action_leave_carryover',
                context=dict(CARRYOVER_QUICK, search_default_pending=1)))

        # The first approval is the leave manager's -- the direct manager at head office, the
        # General Manager for a branch manager (ar_leave's routing); the second is the Time Off
        # officer's.
        medical = [leave_type.id for leave_type in (
            self.env.ref(xmlid, raise_if_not_found=False) for xmlid in MEDICAL_LEAVE_TYPES)
            if leave_type]
        tasks.append(self._task(
            'leave_manager', _("Leave requests to approve"), 'hr.leave',
            [('state', '=', 'confirm'), ('employee_id.leave_manager_id', '=', user.id),
             ('holiday_status_id', 'not in', medical)],
            'fa-plane', sequence=25))
        # Nobody's leave manager for the people whose requests go to HR: every HR officer has them
        # at the first step, and the first to act decides. And every other request still waiting: HR
        # approves any leave itself.
        if user.has_group('hr.group_hr_user'):
            tasks.append(self._task(
                'leave_hr', _("Leave requests waiting"), 'hr.leave',
                [('state', '=', 'confirm'), ('employee_id.user_id', '!=', user.id)],
                'fa-plane', sequence=24))
        if user.has_group('hr_holidays.group_hr_holidays_user'):
            tasks.append(self._task(
                'leave_officer', _("Leave requests for the final approval"), 'hr.leave',
                [('state', '=', 'validate1')], 'fa-plane', sequence=26))
        if user._retail_is_gm_approver():
            tasks.append(self._task(
                'gm_leave_cash', _("Leave paid in cash, to approve"), 'retail.leave.carryover',
                [('gm_state', '=', 'pending')], 'fa-gavel', sequence=3,
                action='ar_leave.action_leave_carryover', context=dict(CARRYOVER_QUICK)))
        return tasks

    @api.model
    def _retail_task_guides(self):
        guides = super()._retail_task_guides()
        decide = self._guide_decide()
        leave_steps = [_("Open each request: the dates, the type and the balance left."),
                       _("Press “Approve”, or “Refuse” with the reason.")]
        leave_done = _("It leaves this list once you decide: an approved one may go on to a "
                       "final approval.")
        guides.update({
            'absence_streak': self._guide(
                _("People absent several working days in a row with no excuse: often somebody "
                  "who has left without a word."),
                [_("Open the list: one line per person, with the days of the run."),
                 _("Ask the branch what happened."),
                 _("Press “Left the job” (HR records the departure), “Leave” for a leave request "
                   "over those days, or “Official errand”.")],
                _("It leaves this list once one of the three is chosen.")),
            'absence_approve': self._guide(
                _("Days people were absent: on the roster, no leave, not one scan. Until you decide "
                  "them they count as without permission."),
                [_("Ask the branch what happened."),
                 _("Pick the “Absence type” on the row, and write the reason."),
                 _("Press “Approve”, and an excused day comes from the balance; or “Refuse”, and "
                   "the regulation's deduction stands.")]),
            'absence_errand': self._guide(
                _("Official errands HR sent you for approval before it approved errands itself: "
                  "the company sent the person out."),
                [_("Open each one: who, which day, where and why."),
                 _("Press “Approve” and nothing is deducted, or “Refuse” with the reason.")]),
            'leave_carryover': self._guide(
                _("Employees whose leave year ended with days left. Nothing moves until HR "
                  "decides for each one."),
                [_("Open each one and read the days left."),
                 _("Choose: carry them into the new year, or pay them in cash."),
                 _("Press “Confirm the decision”: cash goes to the General Manager first.")],
                _("It leaves this list once the decision is confirmed.")),
            'leave_manager': self._guide(
                _("Leave requests from the people you manage: the first approval is yours."),
                leave_steps, leave_done),
            'leave_hr': self._guide(
                _("Every leave request still waiting: the branches', those with no manager to approve "
                  "them, and every sick leave."),
                leave_steps + [_("Sick leave: check the medical certificate is attached.")],
                leave_done),
            'leave_officer': self._guide(
                _("Leave requests their manager approved, waiting for the final approval."),
                [_("Open each request and check the dates and the balance."),
                 _("Press “Validate”, or “Refuse” with the reason.")]),
            'gm_leave_cash': self._guide(
                _("Unused leave days HR decided to pay in cash: nothing is paid until you "
                  "approve."),
                [_("Open each one: the employee and the days."), decide]),
        })
        return guides
