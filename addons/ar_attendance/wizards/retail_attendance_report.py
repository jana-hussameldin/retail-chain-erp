"""The attendance report: presence, absence, lateness and deductions for a financial month.

Read from the judged attendance days (retail.attendance.day) -- the same records payroll takes
its attendance deductions from -- so the printed report and the payslip cannot disagree. Opened by
the roles that read every branch.

The period defaults to the financial month (21st to 20th) and the two buttons move it to the
current or the previous one, like every other screen tied to the cycle.
"""
from collections import OrderedDict
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from ..models.day_memo import MEMO_KEY, close_memo, day_memo

# The overtime a month's figures count, as the employee's month summary counts it: put forward or
# approved, not refused (retail_month_summary.py).
OVERTIME_COUNTED = ('draft', 'proposed', 'approved')


class RetailAttendanceReport(models.TransientModel):
    _name = 'retail.attendance.report'
    _description = "Attendance Report"

    date_from = fields.Date(
        required=True, default=lambda self: self.env.company._retail_financial_month()[0])
    date_to = fields.Date(
        required=True, default=lambda self: self.env.company._retail_financial_month()[1])
    branch_domain = fields.Binary(compute='_compute_branch_domain')
    department_ids = fields.Many2many(
        'hr.department', string="Branches",
        help="Only these branches, with everything under them. Empty means every branch you may "
             "see.")
    employee_domain = fields.Binary(compute='_compute_employee_domain')
    employee_ids = fields.Many2many(
        'hr.employee', string="Employees",
        # A person who left is archived: without this the list reads empty and the report is
        # everybody's.
        context={'active_test': False},
        help="Only these people. Empty means everyone in the branches above.")
    detail = fields.Selection(
        [('employees', "Every employee"), ('branches', "Branch totals only")],
        string="Detail", default='employees', required=True)

    @api.depends_context('uid')
    def _compute_branch_domain(self):
        domain = self.env['hr.department']._retail_branches_domain()
        for record in self:
            record.branch_domain = domain

    @api.depends('department_ids')
    def _compute_employee_domain(self):
        for record in self:
            record.employee_domain = (
                [('department_id', 'child_of', record.department_ids.ids)]
                if record.department_ids else [])

    @api.constrains('date_from', 'date_to')
    def _check_dates(self):
        for record in self:
            if record.date_from and record.date_to and record.date_to < record.date_from:
                raise ValidationError(_("The end of the period is before its start."))

    # ------------------------------------------------------------------ the period buttons

    def _reopen(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'view_mode': 'form', 'target': 'new', 'name': _("Attendance Report")}

    def action_current_month(self):
        self.ensure_one()
        date_from, date_to = self.env.company._retail_financial_month()
        self.write({'date_from': date_from, 'date_to': date_to})
        return self._reopen()

    def action_previous_month(self):
        self.ensure_one()
        start, _end = self.env.company._retail_financial_month()
        date_from, date_to = self.env.company._retail_financial_month(
            start - timedelta(days=1))
        self.write({'date_from': date_from, 'date_to': date_to})
        return self._reopen()

    # ------------------------------------------------------------------ the figures

    def _day_domain(self):
        self.ensure_one()
        domain = [('date', '>=', self.date_from), ('date', '<=', self.date_to)]
        if self.department_ids:
            # The day's own branch, as the month close counts it: by today's, a transfer moved
            # last month's absences to the new branch.
            domain.append(('department_id', 'child_of', self.department_ids.ids))
        if self.employee_ids:
            domain.append(('employee_id', 'in', self.employee_ids.ids))
        return domain

    def _branch_of(self, department):
        # The cached id: env.ref checks the record exists, a query a row.
        root = self.env['ir.model.data']._xmlid_to_res_id(
            'ar_hr.branches_department', raise_if_not_found=False)
        node = department.sudo()
        while node.parent_id and node.parent_id.id != root:
            node = node.parent_id
        return node

    COUNTERS = ('workdays', 'present', 'present_due', 'absent', 'unexcused', 'rest', 'away',
                'late', 'late_minutes', 'early_minutes', 'missing', 'permissions', 'warnings',
                'review', 'no_roster', 'overtime', 'deduction_days')

    @staticmethod
    def _finish_row(row):
        row['rate'] = round(100.0 * min(row['present_due'], row['workdays']) / row['workdays'], 1) \
            if row['workdays'] else 0.0

    @staticmethod
    def _has_figures(row):
        return any(row[key] for key in ('workdays', 'present', 'away', 'absent', 'late', 'missing',
                                        'overtime', 'deduction_days'))

    def _scope_employees(self, days):
        """Whoever has a day in the period, and everybody else in its scope a terminal knows who
        was employed in it: a person nobody rostered and who never came has no day at all, and
        was missing from the report altogether."""
        departments = self.department_ids.sudo()._retail_subtree() \
            if self.department_ids else None
        employees = days.employee_id.sudo()
        domain = [('retail_is_executive', '=', False), ('enrolment_ids', '!=', False)]
        if self.employee_ids:
            domain.append(('id', 'in', self.employee_ids.ids))
        Day = self.env['retail.attendance.day']
        for employee in self.env['hr.employee'].sudo().with_context(active_test=False).search(
                domain):
            window = Day._retail_employment_window(employee)
            if departments is not None \
                    and employee._retail_filed_department_on(self.date_to) not in departments:
                continue
            if (not window[0] or window[0] <= self.date_to) \
                    and (not window[1] or window[1] >= self.date_from):
                employees |= employee
        return employees

    def _due_days(self, employee, judged):
        """The days this person was due at work, from the start of the period to today.

        A day on the roster is due unless it is a rest day. A day the branch never rostered is
        due unless it is the branch's weekly rest day -- the same rule the fixed-shift branches
        are judged by. "Work days" used to be the rostered days alone, and with most rosters
        still partly entered one person printed 12 work days in a month, the next 5 and the
        next 4. Inside the employment only, and never ahead of today.

        Today counts once the engine has judged it. Until the shift is over and the hourly run
        has read it, everybody at work this morning printed as a day due and not there -- one
        "no roster" day for each person in Administration.

        Returns (due, away): approved leave and errands are taken out of the days due.
        """
        Day = self.env['retail.attendance.day']
        today = fields.Date.context_today(self)
        end = min(self.date_to, today)
        if end < self.date_from:
            return set(), set()
        window = Day._retail_employment_window(employee)
        policy = employee._retail_policy()
        rest = int(policy.rest_dayofweek or 4) if policy else 4
        rosters = self._report_rosters(employee)
        missions = self._report_missions(employee)
        due, away = set(), set()
        day = self.date_from
        while day <= end:
            row = rosters.get(day)
            if (day < today or day in judged) and Day._retail_employed_on(window, day) \
                    and (not row.is_rest if row else day.weekday() != rest):
                due.add(day)
                record = judged.get(day)
                if (record and record.state in ('leave', 'mission')) \
                        or any(m.date_from <= day <= m.date_to for m in missions) \
                        or Day._retail_on_leave(employee, day):
                    away.add(day)
            day += timedelta(days=1)
        return due, away

    @staticmethod
    def _came(day):
        """Whether the person scanned on this judged day.

        A pair leaves its times on the day. A single scan leaves none: against a shift it is a
        forgotten punch, and on a day nobody rostered it is a day to review that exists only
        because of that scan. Both were printed as a day not there -- and on top of that as a
        "no roster" day -- for people who came.
        """
        return bool(day.actual_check_in or day.actual_check_out or day.missing_punch
                    or (day.state == 'review' and day.shift_source in ('unset', 'nopolicy')))

    def _scheduled_days(self, employee, days):
        """The days among `days` this person had a shift to be judged against: a roster row, or
        the branch's own fixed shift. Administration has no roster to enter, and every day it
        works was printed as "no roster" -- the absence a missing roster hides, which for a
        fixed shift it never is."""
        rosters = self._report_rosters(employee)
        policy = employee._retail_policy()
        Roster = self.env['retail.shift.roster']
        in_force = {}
        return {day for day in days if employee._retail_expected_shift(
            day, policy, roster=rosters.get(day, Roster), in_force=in_force)[1]
            in ('roster', 'fixed')}

    def _report_rosters(self, employee):
        """{date: roster row} of the period, for everybody on the sheet in one query while a
        sheet is read."""
        memo = day_memo(self.env)
        if memo is None or 'report_rosters' not in memo:
            return employee._retail_rosters(employee, self.date_from, self.date_to)[employee.id]
        return memo['report_rosters'].get(employee.id, {})

    def _report_missions(self, employee):
        """This person's recorded full-day errands in the period; for everybody at once while a
        sheet is read."""
        memo = day_memo(self.env)
        if memo is None or 'report_missions' not in memo:
            return self._report_missions_of(employee)
        return memo['report_missions'].get(employee.id, self.env['retail.attendance.mission'])

    def _report_missions_of(self, employees):
        return self.env['retail.attendance.mission'].sudo().search([
            ('employee_id', 'in', employees.ids), ('state', '=', 'recorded'),
            ('mission_type', '=', 'full'),
            ('date_from', '<=', self.date_to), ('date_to', '>=', self.date_from)])

    def _report_prefill(self, employees, memo):
        """Fill the day engine's memory for everybody on the sheet at once. Nothing here;
        ar_leave: the leaves and the absence reviews, read a person at a time otherwise."""

    def _report_overtime(self, employees):
        """{employee id: overtime hours} of the period, for everybody on the sheet in one query.
        Read in sudo for the people the sheet already holds the reader to."""
        groups = self.env['hr.attendance'].sudo()._read_group(
            [('employee_id', 'in', employees.ids),
             ('retail_shift_day', '>=', self.date_from),
             ('retail_shift_day', '<=', self.date_to),
             ('retail_overtime_state', 'in', OVERTIME_COUNTED)],
            ['employee_id'], ['retail_overtime_hours:sum'])
        return {employee.id: hours or 0.0 for employee, hours in groups}

    def _report_values(self):
        """The sheet, with the day engine's memory open while it is read: every person's every
        day asked again for the same leaves, reviews, shifts and policies, 6,000 queries for one
        month of the company. Nothing changes while a report is read."""
        self.ensure_one()
        memo = {}
        try:
            # By keyword: a dict replaces the whole context, the reader's language with it.
            return self.with_context(**{MEMO_KEY: memo})._report_sheet()
        finally:
            close_memo(memo)

    def _report_sheet(self):
        days = self.env['retail.attendance.day'].search(self._day_domain(),
                                                            order='date, id')
        by_employee = {}
        for day in days:
            by_employee.setdefault(day.employee_id.id, {})[day.date] = day
        branches = OrderedDict()
        employees = self._scope_employees(days)
        memo = day_memo(self.env)
        if memo is not None:
            memo['report_rosters'] = employees._retail_rosters(
                employees, self.date_from, self.date_to)
            missions = {}
            for mission in self._report_missions_of(employees):
                missions[mission.employee_id.id] = missions.get(
                    mission.employee_id.id, mission.browse()) | mission
            memo['report_missions'] = missions
            self._report_prefill(employees, memo)
        overtime = self._report_overtime(employees)
        branch_of = {}
        for employee in employees:
            judged = by_employee.get(employee.id, {})
            due, away = self._due_days(employee, judged)
            worked = due - away
            punched = {date for date, day in judged.items() if self._came(day)}
            absent = {date for date, day in judged.items() if day.state == 'absent'}
            rostered = self._scheduled_days(employee, worked)
            values = dict.fromkeys(self.COUNTERS, 0)
            values.update({
                'workdays': len(worked),
                # A punch of either side is a day the person came (a forgotten check-in is its
                # own figure), due or not: the rate alone is held to the days due.
                'present': len(punched),
                'present_due': len(worked & punched),
                'away': len(away | {date for date, day in judged.items()
                                    if day.state in ('leave', 'mission')}),
                # Due, not there, and not judged absent because nobody rostered the day: the
                # absence the branch's missing roster is hiding.
                'no_roster': len(worked - punched - absent - rostered),
                'overtime': round(overtime.get(employee.id, 0.0), 2),
            })
            for day in judged.values():
                late = day.late_arrival
                values['absent'] += 1 if day.state == 'absent' else 0
                # Nobody in HR accepted it; one taken from the balance is leave.
                values['unexcused'] += 1 if day._retail_absence_unexcused() else 0
                values['rest'] += 1 if day.state == 'rest' else 0
                values['late'] += 1 if late else 0
                values['late_minutes'] += day.late_minutes if late else 0
                values['early_minutes'] += day.early_leave_minutes or 0
                values['missing'] += 1 if day.missing_punch else 0
                values['permissions'] += 1 if day.permission_used else 0
                values['warnings'] += 1 if day.state == 'warning' else 0
                values['review'] += 1 if day.state in ('review', 'awaiting_device') else 0
                # What the day finally costs, as the day itself shows it: HR's decision and any
                # waiver in.
                values['deduction_days'] += day.final_deduction_days or 0.0
            department = (judged[max(judged)].sudo().department_id if judged else False) \
                or employee._retail_filed_department_on(self.date_to)
            if department.id not in branch_of:
                branch_of[department.id] = self._branch_of(department)
            branch = branch_of[department.id]
            entry = branches.setdefault(branch.id, {
                'name': branch.name or _("No branch"), 'people': OrderedDict(),
                **dict.fromkeys(self.COUNTERS, 0)})
            entry['people'][employee.id] = {
                'code': employee.employee_code or '', 'name': employee.name,
                'job': employee.job_id.name or employee.job_title or '', **values}
            for key, value in values.items():
                entry[key] += value

        ordered = []
        for entry in sorted(branches.values(), key=lambda e: e['name']):
            people = sorted(entry['people'].values(), key=lambda p: p['name'])
            for row in [entry] + people:
                self._finish_row(row)
            entry['people'] = [p for p in people if self._has_figures(p)]
            if entry['people'] or self._has_figures(entry):
                ordered.append(entry)
        totals = {key: sum(e[key] for e in branches.values()) for key in self.COUNTERS}
        self._finish_row(totals)
        totals['employees'] = sum(len(e['people']) for e in ordered)
        return {
            'branches': ordered, 'totals': totals,
            'scope': ", ".join(self.department_ids.sudo().mapped('name')) or _("All branches"),
            'printed_on': fields.Datetime.now(), 'prepared_by': self.env.user.name,
        }

    # ------------------------------------------------------------------ buttons

    def action_print(self):
        self.ensure_one()
        return self.env.ref('ar_attendance.action_report_attendance_monthly').report_action(
            self, config=False)

    def action_preview(self):
        action = self.action_print()
        action['report_type'] = 'qweb-html'
        return action

    def action_view_days(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _("Attendance Days"),
            'res_model': 'retail.attendance.day', 'view_mode': 'list,form',
            'domain': self._day_domain(),
        }


class ReportAttendanceMonthly(models.AbstractModel):
    _name = 'report.ar_attendance.report_attendance_monthly'
    _description = "Attendance Report Values"

    @api.model
    def _get_report_values(self, docids, data=None):
        wizards = self.env['retail.attendance.report'].browse(docids)
        return {
            'doc_ids': wizards.ids, 'doc_model': 'retail.attendance.report', 'docs': wizards,
            'sheets': {wizard.id: wizard._report_values() for wizard in wizards},
        }
