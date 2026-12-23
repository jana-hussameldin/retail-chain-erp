from datetime import datetime, timedelta

from odoo import _, api, models


class RetailTaskBoardAttendance(models.AbstractModel):
    _inherit = 'retail.task.board'

    @api.model
    def _retail_open_last_month(self):
        """Last financial month, while it is not closed for all branches."""
        this_start = self.env.company._retail_financial_month()[0]
        start, end = self.env.company._retail_financial_month(this_start - timedelta(days=1))
        closed = self.env['retail.attendance.month.close'].sudo().search_count([
            ('state', '=', 'closed'), ('department_id', '=', False),
            ('date_from', '<=', start), ('date_to', '>=', end)])
        return False if closed else (start, end)

    @api.model
    def _retail_tasks(self):
        tasks = super()._retail_tasks()
        user = self.env.user
        Attendance = self.env['hr.attendance']
        month_start = self.env.company._retail_financial_month()[0]
        waiting = Attendance._retail_overtime_waiting_me_domain()
        if waiting != [('id', '=', 0)]:
            tasks.append(self._task(
                'overtime', _("Overtime waiting for your approval"), 'hr.attendance',
                waiting + [('retail_overtime_hours', '>', 0)], 'fa-clock-o', sequence=10,
                action='ar_attendance.action_overtime_approvals', date_field='retail_shift_day',
                context={'search_default_waiting_me': 1, 'search_default_this_month': 0,
                         'retail_quick_months': 1,
                         'retail_quick_filters': ['waiting_me', 'awaiting', 'approved',
                                                      'refused'],
                         'retail_quick_tones': {
                             'waiting_me': ['fa-bell', 'warn'],
                             'awaiting': ['fa-hourglass-half', 'manual'],
                             'approved': ['fa-check-circle', 'ok'],
                             'refused': ['fa-times-circle', 'bad']},
                         'retail_quick_summary': 1}))

        # The approver, not the group: the owner and the CCO hold it to read, and are asked nothing.
        # The month's close stays the General Manager's; a day confirmed by hand is HR's to approve.
        if user._retail_is_gm_approver():
            tasks.append(self._task(
                'closes_to_approve', _("Months to close"), 'retail.attendance.month.close',
                [('state', '=', 'to_approve')], 'fa-lock', sequence=1,
                action='ar_attendance.action_attendance_month_close'))
        if user._retail_decides_hr_work():
            tasks.append(self._task(
                'manual_attendance_requests', _("Attendance changed by HR, to confirm"),
                'retail.manual.attendance.request', [('state', '=', 'pending')], 'fa-gavel',
                sequence=6, action='ar_attendance.action_manual_attendance_request',
                context={'search_default_pending': 1}))

        if user.has_group('hr.group_hr_user'):
            # Only HR can enter a week once its deadline has passed, so the late branches are
            # HR's task to fill in as well as to chase.
            late = self.env['hr.department']._retail_late_roster_branches()
            if late:
                tasks.append({
                    'key': 'roster_late', 'label': _("Branches late with their roster"),
                    'sub': _("The deadline has passed with somebody's week not wholly entered"),
                    'model': 'hr.department', 'domain': [('id', 'in', late.ids)],
                    'icon': 'fa-lock', 'sequence': 4, 'tone': 'danger',
                    'action': 'ar_attendance.action_shift_entry', 'context': {},
                    'open_as_is': True, 'count': len(late)})
            # Asked of HR in general by the people whose requests go to HR: every HR officer sees
            # them, and the first to act decides.
            tasks.append(self._task(
                'permission_requests', _("Permissions asked of HR"),
                'retail.attendance.permission', [('state', '=', 'requested')],
                'fa-hand-paper-o', sequence=7, action='ar_attendance.action_attendance_permission',
                context={'search_default_filter_requested': 1}))
            tasks.append(self._task(
                'errand_requests', _("Official errands asked of HR"),
                'retail.attendance.mission', [('state', '=', 'requested')], 'fa-briefcase',
                sequence=8, action='ar_attendance.action_attendance_mission',
                context={'search_default_filter_requested': 1}))
            # Last month's on a card of its own until that month closes, as the punches with no
            # employee below.
            last = self._retail_open_last_month()
            tasks.append(self._task(
                'forgotten_punches', _("Forgotten punches to review"), 'retail.attendance.day',
                [('missing_punch', '=', True), ('is_closed', '=', False),
                 ('date', '>=', last[0] if last else month_start)],
                'fa-question-circle', sequence=40, date_field='date',
                action='ar_attendance.action_attendance_day',
                context={'search_default_missing': 1, 'search_default_this_month': 1,
                         'search_default_by_employee': 1, 'retail_quick_months': 1,
                         'retail_quick_filters': ['exceptions', 'missing', 'absent',
                                                      'permission'],
                         'retail_quick_summary': 1}))
            # This month's, and last month's on a card of its own until that month closes.
            tasks.append(self._task(
                'unknown_punches', _("Punches with no employee"), 'retail.attendance.punch',
                [('state', '=', 'unmatched'),
                 ('punch_time', '>=', last[0] if last else month_start)],
                'fa-hand-pointer-o', sequence=60, tone='neutral', date_field='punch_time',
                action='ar_attendance.action_unknown_punches',
                context={'search_default_group_device': 1, 'search_default_this_month': 1,
                         'search_default_this_month_previous': 1,
                         'retail_quick_months': 1}))

            # The new hires whose onboarding HR still has a step of: documents, fingerprint or
            # contract.
            pending = self.env['hr.employee']._retail_onboarding_pending(
                ['documents', 'fingerprint', 'contract'])
            if pending:
                tasks.append({
                    'key': 'onboarding_hr', 'label': _("New employees still being set up"),
                    'model': 'hr.employee', 'domain': [('id', 'in', pending.ids)],
                    'icon': 'fa-id-badge', 'sequence': 55, 'tone': 'warning', 'action': None,
                    'context': None, 'count': len(pending)})
            no_shift = self.env['hr.employee']._retail_onboarding_pending(['shift'])
            if no_shift:
                tasks.append({
                    'key': 'onboarding_shift', 'label': _("New employees with no shift yet"),
                    'model': 'hr.employee', 'domain': [('id', 'in', no_shift.ids)],
                    'icon': 'fa-calendar-plus-o', 'sequence': 6, 'tone': 'danger',
                    'action': 'ar_attendance.action_shift_entry', 'context': {},
                    'open_as_is': True, 'count': len(no_shift)})

        if user._retail_is_gm_approver():
            late = self.env['hr.department']._retail_late_roster_branches()
            if late:
                tasks.append({
                    'key': 'roster_followup', 'label': _("Branches late with their roster"),
                    'sub': _("HR enters them"),
                    'model': 'hr.department', 'domain': [('id', 'in', late.ids)],
                    'icon': 'fa-bullhorn', 'sequence': 4, 'tone': 'danger', 'action': None,
                    'context': None, 'count': len(late)})
            tasks.append(self._task(
                'overtime_exceptions', _("Manager overtime exceptions to decide"),
                'retail.overtime.exception', [('state', '=', 'draft')], 'fa-star-half-o',
                sequence=11, action='ar_attendance.action_overtime_exception'))
        return tasks

    @api.model
    def _retail_task_guides(self):
        guides = super()._retail_task_guides()
        decide = self._guide_decide()
        open_entry = _("Open it: the shift entry opens on the branch.")
        save = _("Press “Save the branch”.")
        late_what = _("Branches whose roster deadline has passed with somebody's week not wholly "
                      "entered.")
        late_done = _("It leaves this list once every week of the branch is wholly entered.")
        guides.update({
            'overtime': self._guide(
                _("Hours worked past the shift, waiting for your word before they reach the "
                  "payslip."),
                [_("Open the list: one line per person and day, with the hours."),
                 _("Hours not right? Press “Edit” on the line and correct them."),
                 _("Open Monthly Overtime: lower a person's hours for the month if needed, then "
                   "press “Approve the month”.")]),
            'closes_to_approve': self._guide(
                _("Months HR has prepared and sent you to close. Once closed, nobody changes that "
                  "month's attendance."),
                [_("Open the month and read its checklist: whatever is still open shows with "
                   "its count."),
                 _("All clear: press “Approve and Close”. Something missing: “Refuse” with the "
                   "reason, and it goes back to HR.")],
                _("It leaves this list once you close it or send it back.")),
            'manual_attendance_requests': self._guide(
                _("Punches HR confirmed by hand, for a scan said to be lost. The day keeps the "
                  "rules' deduction until you confirm."),
                [_("Open each one: the employee, the day, the times HR entered and why."),
                 _("Press “Confirm” to apply it, or “Refuse” and the rules' verdict stands.")]),
            'roster_late': self._guide(
                late_what + " " + _("Only HR can enter it now."),
                [open_entry, _("Fill in each person's missing days, then write why, after the "
                               "deadline."), save],
                late_done),
            'roster_followup': self._guide(
                late_what,
                [_("Open the list to see which branches."),
                 _("HR enters the week: ask them what is still missing.")],
                late_done),
            'onboarding_shift': self._guide(
                _("New people with no shift on the roster: without one, their "
                  "days cannot be judged."),
                [open_entry, _("Give each new person their shifts for the week."), save],
                _("Each one leaves this list once they have a shift.")),
            'permission_requests': self._guide(
                _("Permissions to leave early or come late, asked by people whose requests go "
                  "straight to HR."),
                [_("Open each one: who, which day, from when to when, and why."),
                 decide, _("The first HR officer to act decides for all of HR.")]),
            'errand_requests': self._guide(
                _("Official errands asked of HR: work outside the branch on company business."),
                [_("Open each one: who, where, which day and why."), decide]),
            'forgotten_punches': self._guide(
                _("Days this month with a punch in or out missing. The rules deduct them "
                  "unless something is found."),
                [_("Open the list: one line per day, grouped by employee."),
                 _("Ask the branch whether the person was there the whole shift."),
                 _("A scan was lost: press “Confirm by Hand”, and the day is put right at once. "
                   "Otherwise leave it: the deduction stands.")],
                _("A day leaves this list once its missing punch is filled in, or when the month "
                  "closes.")),
            'unknown_punches': self._guide(
                _("Scans from a fingerprint number no employee holds: somebody's punches that "
                  "count for nobody."),
                [_("Open the list: grouped by terminal and number."),
                 _("Find out who punches with that number at that branch."),
                 _("Press “Link to Employee” and pick them, or “Create Employee” for somebody "
                   "new.")],
                _("It leaves this list once the number is linked to someone.")),
            'onboarding_hr': self._guide(
                _("New hires with a step of their setup still HR's: the hiring documents, a "
                  "fingerprint number or the contract."),
                [_("Open each employee: their page shows the checklist and what is missing."),
                 _("Complete the documents, enrol the fingerprint on a terminal, and fill in the "
                   "contract: type, wage and start date.")],
                _("Each one leaves this list once their checklist is complete.")),
            'overtime_exceptions': self._guide(
                _("Requests to pay a branch manager overtime for a named period and reason, "
                  "such as a stocktake. Only you decide them."),
                [_("Open each one: the manager, the dates and the reason."), decide]),
        })
        return guides

    # ------------------------------------------------------------------ the weekly roster

    @api.model
    def _retail_roster_weeks(self):
        Roster = self.env['retail.shift.roster'].sudo()
        tz = self.env['hr.department']._retail_roster_timezone()
        now = datetime.now(tz)
        current = Roster._snap_to_saturday(now.date())
        upcoming = current + timedelta(days=7)
        hours_left = (Roster._retail_week_deadline(upcoming) - now).total_seconds() / 3600
        return current, upcoming, hours_left
