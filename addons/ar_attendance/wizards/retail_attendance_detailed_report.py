"""The detailed attendance report (HR change 13): HR's paper form «تقرير الحضور والانصراف
التفصيلي», one employee a page, one row a day of the period.

Every figure is one the attendance day already holds and the day screen shows; the report only
adds them up and writes them as a clock. For the whole sheet the days are read in one search and
the forgotten punches' lone scans in one more, whatever the number of people printed.
"""
from datetime import timedelta
from zoneinfo import ZoneInfo

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools.misc import format_date

from ..models.clock import hhmm


# A day of the period with no attendance day at all.
EMPTY_ROW = {'shift': '', 'check_in': '', 'check_out': '', 'worked_minutes': 0, 'late_minutes': 0,
             'overtime_minutes': 0, 'overtime_rest_minutes': 0, 'motammem_minutes': 0,
             'leave': False, 'mission': False, 'permission': False, 'rest': False,
             'absent': False, 'manual': False, 'grey': False}


class ReportAttendanceDetailed(models.AbstractModel):
    _name = 'report.ar_attendance.report_attendance_detailed'
    _description = "Detailed Attendance Report Values"

    @api.model
    def _check_hr(self):
        """HR, and the General Manager, who reads every branch's attendance."""
        if not (self.env.user.has_group('hr.group_hr_user')
                or self.env.user.has_group('ar_hr.group_ceo')):
            raise AccessError(_("Only Human Resources and the General Manager can print the detailed attendance report."))

    @api.model
    def _get_report_values(self, docids, data=None):
        self._check_hr()
        data = data or {}
        date_from, date_to = self.env.company._retail_financial_month()
        date_from = fields.Date.to_date(data.get('date_from')) or date_from
        date_to = fields.Date.to_date(data.get('date_to')) or date_to
        # The web client sends a report with data and no record ids: the people travel in data.
        employees = self.env['hr.employee'].with_context(active_test=False).browse(
            data.get('employee_ids') or docids or [])
        now = fields.Datetime.now().replace(tzinfo=ZoneInfo('UTC')).astimezone(
            self.env['ar.daily.attendance']._local_timezone())
        return {
            'doc_ids': employees.ids, 'doc_model': 'hr.employee', 'docs': employees,
            'sheets': self._detailed_sheets(employees, date_from, date_to),
            'date_from': date_from, 'date_to': date_to,
            'printed_date': now.strftime('%d/%m/%Y'), 'printed_time': now.strftime('%H:%M'),
            'hhmm': hhmm,
        }

    @api.model
    def _detailed_sheets(self, employees, date_from, date_to):
        """[{the employee's header, 'rows': one a day, 'totals': the footer}] in `employees`'
        order. Read as HR: the days and the employees in HR's own rights."""
        self._check_hr()
        # Before anything is read in sudo: a record read that way is served from the cache to
        # this user too, past the company rule.
        employees = employees.with_env(self.env)
        employees.check_access('read')
        days = self.env['retail.attendance.day'].with_context(active_test=False).search([
            ('employee_id', 'in', employees.ids),
            ('date', '>=', date_from), ('date', '<=', date_to)])
        by_key = {(day.employee_id.id, day.date): day for day in days}
        day_rows = self._day_rows(days)
        dates = [date_from + timedelta(days=n) for n in range((date_to - date_from).days + 1)]
        weekdays = {day.weekday(): format_date(self.env, day, date_format='EEEE')
                    for day in dates[:7]}
        places = self._places(employees.department_id)
        sheets = []
        for employee in employees:
            rows, shifts = [], []
            for date in dates:
                day = by_key.get((employee.id, date))
                row = dict(day_rows[day.id] if day else EMPTY_ROW, date=date,
                           weekday=weekdays[date.weekday()], date_text=date.strftime('%Y/%m/%d'))
                rows.append(row)
                if row['shift'] and row['shift'] not in shifts:
                    shifts.append(row['shift'])
            overtime_rest = sum(row['overtime_rest_minutes'] for row in rows)
            overtime = sum(row['overtime_minutes'] for row in rows)
            totals = {
                # «عمل» on HR's form: the days with a check-in, a forgotten check-out among
                # them; a day with its check-out only is not counted (form 1, May 2026: 14).
                'work_days': sum(1 for row in rows if row['check_in']),
                'mission_days': sum(1 for row in rows if row['mission']),
                'worked_minutes': sum(row['worked_minutes'] for row in rows),
                'rest_days': sum(1 for row in rows if row['rest']),
                'leave_days': sum(1 for row in rows if row['leave']),
                'absent_days': sum(1 for row in rows if row['absent']),
                'overtime_normal': overtime - overtime_rest,
                'overtime_rest': overtime_rest,
                'overtime_total': overtime,
                'late_minutes': sum(row['late_minutes'] for row in rows),
                'motammem_minutes': sum(row['motammem_minutes'] for row in rows),
            }
            branch, management, section = places.get(employee.department_id.id, ('', '', ''))
            sheets.append({
                'employee': employee, 'code': employee.employee_code or '',
                'name': employee.name, 'insurance': employee.sudo().ssnid or '',
                'job': employee.job_id.name or employee.job_title or '',
                'shift': ", ".join(shifts), 'branch': branch, 'management': management,
                'section': section, 'rows': rows, 'totals': totals,
            })
        return sheets

    @api.model
    def _day_rows(self, days):
        """{day id: the day's columns}, for any number of days in a fixed number of queries.

        A forgotten punch leaves no time on the day; its one scan is on the daily check in / out
        row, already put on the side of the shift it fell in."""
        forgotten = days.filtered('missing_punch')
        lone_scans = {}
        if forgotten:
            for scan in self.env['ar.daily.attendance'].sudo().search([
                    ('employee_id', 'in', forgotten.employee_id.ids),
                    ('date', 'in', list(set(forgotten.mapped('date'))))]):
                lone_scans[(scan.employee_id.id, scan.date)] = scan
        tz = self.env['ar.daily.attendance']._local_timezone()

        def clock(moment):
            if not moment:
                return ''
            return moment.replace(tzinfo=ZoneInfo('UTC')).astimezone(tz).strftime('%H:%M')

        rows = {}
        for day in days:
            scan = lone_scans.get((day.employee_id.id, day.date))
            # A rest day given back as a day off is no overtime.
            attendances = day.sudo().attendance_ids.filtered(
                lambda a: a.retail_overtime_state != 'compensated')
            # From the arrival to the departure, as HR's paper counts it: hr.attendance's own
            # worked hours take the working schedule's lunch off.
            # Each time floored to the minute first, as lateness and early leaving are.
            present = 0
            if day.actual_check_in and day.actual_check_out:
                present = int((day.actual_check_out.replace(second=0, microsecond=0)
                               - day.actual_check_in.replace(second=0, microsecond=0))
                              .total_seconds() // 60)
            unset = day.shift_source == 'unset'
            row = {
                'shift': day.shift_type_id.name or (_("Open shift") if unset else ''),
                'check_in': clock(day.actual_check_in or (scan and scan.check_in)),
                'check_out': clock(day.actual_check_out or (scan and scan.check_out)),
                'worked_minutes': present,
                'late_minutes': day.late_minutes,
                'overtime_minutes': sum(attendances.mapped('retail_overtime_minutes')),
                'overtime_rest_minutes': sum(attendances.filtered(
                    'retail_overtime_rest_day').mapped('retail_overtime_minutes')),
                # «المتمم» as the day judged it (change 7): grace, permission and the open
                # shift's full day already applied there.
                'motammem_minutes': day.motammem_minutes,
                'leave': day.state == 'leave',
                'mission': day.state == 'mission' or bool(day.mission_id),
                'permission': day.permission_used,
                'rest': day.state == 'rest',
                'absent': day.state == 'absent',
                'manual': bool(day.by_hand_label),
            }
            row['grey'] = row['rest'] or row['absent']
            rows[day.id] = row
        return rows

    @api.model
    def _places(self, departments):
        """{department id: (branch, management, section)}: the department's line under the
        branches, read from its parent path in one go."""
        root = self.env.ref('ar_hr.branches_department', raise_if_not_found=False)
        departments = departments.sudo()
        chains = {department.id: [int(part) for part in department.parent_path.split('/') if part]
                  for department in departments if department.parent_path}
        names = {department.id: department.name for department in self.env['hr.department'].sudo()
                 .browse({i for chain in chains.values() for i in chain})}
        places = {}
        for department_id, chain in chains.items():
            if root and root.id in chain:
                chain = chain[chain.index(root.id) + 1:]
            line = [names[i] for i in chain] or ['']
            places[department_id] = (line[0], line[1] if len(line) > 1 else '',
                                     line[-1] if len(line) > 2 else '')
        return places


class RetailAttendanceReportDetailed(models.TransientModel):
    _inherit = 'retail.attendance.report'

    def action_print_detailed(self):
        """The chosen people, or everybody in the chosen branches and departments, one a page."""
        self.ensure_one()
        self.env['report.ar_attendance.report_attendance_detailed']._check_hr()
        # Archived people too: somebody who left during the period still has its days.
        employees = self.with_context(active_test=False).employee_ids
        if not employees and self.department_ids:
            Day = self.env['retail.attendance.day']
            candidates = self.env['hr.employee'].with_context(active_test=False).search(
                [('department_id', 'child_of', self.department_ids.ids)])
            # An archived person is somebody who left: printed only for a period they still
            # belong to, by a day on file in it or a departure on or after its start. Archived
            # long ago with neither, they would print a page of empty rows.
            archived = candidates.filtered(lambda employee: not employee.active)
            with_days = set(Day.with_context(active_test=False).search([
                ('employee_id', 'in', archived.ids), ('date', '>=', self.date_from),
                ('date', '<=', self.date_to)]).employee_id.ids) if archived else set()
            for employee in candidates:
                start, end = Day._retail_employment_window(employee)
                if not ((not start or start <= self.date_to)
                        and (not end or end >= self.date_from)):
                    continue
                departure = employee.sudo().departure_date
                if employee.active or employee.id in with_days \
                        or (departure and departure >= self.date_from):
                    employees |= employee
        if not employees:
            raise UserError(_("Choose the employees, or the branch or department to print."))
        employees = employees.sorted('name')
        return self.env.ref('ar_attendance.action_report_attendance_detailed').report_action(
            employees, data={'employee_ids': employees.ids,
                             'date_from': fields.Date.to_string(self.date_from),
                             'date_to': fields.Date.to_string(self.date_to)},
            config=False)

    @api.depends_context('uid')
    def _compute_branch_domain(self):
        # HR prints the detailed report for any department, a branch's own sections included.
        if self.env.user.has_group('hr.group_hr_user'):
            for record in self:
                record.branch_domain = []
            return
        super()._compute_branch_domain()
