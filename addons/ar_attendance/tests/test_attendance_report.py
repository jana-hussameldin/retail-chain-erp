"""The attendance report counts the judged days the payslip counts, per employee and per branch,
for a financial month the two buttons move."""
from datetime import date, datetime, timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestAttendanceReport(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Report Attendance Branch", parent_id=root.id)
        self.employee = self._employee("Report Attendance Person", department_id=self.branch.id)
        Day = self.env['retail.attendance.day'].sudo()
        for day, values in (
                (date(2026, 8, 3), {'state': 'ok'}),
                (date(2026, 8, 4), {'state': 'absent', 'deduction_days': 1.5}),
                (date(2026, 8, 5), {'state': 'deduction', 'deduction_days': 0.25,
                                    'late_minutes': 40, 'grace_minutes_applied': 15,
                                    'late_arrival': True}),
                (date(2026, 8, 7), {'state': 'rest'})):
            Day.create({'employee_id': self.employee.id, 'date': day, **values})

    def _report(self, **values):
        return self.env['retail.attendance.report'].create({
            'date_from': date(2026, 7, 21), 'date_to': date(2026, 8, 20),
            'department_ids': [(6, 0, self.branch.ids)], **values})

    def test_the_sheet_reads_the_rosters_once_for_everybody(self):
        """the rosters were read twice a person, 1,605 queries for one month of the
        company. Three people or one, the sheet reads them once."""
        for n in range(2):
            extra = self._employee("Report Attendance Extra %s" % n, department_id=self.branch.id)
            self.env['retail.attendance.day'].sudo().create(
                {'employee_id': extra.id, 'date': date(2026, 8, 3), 'state': 'ok'})
        Employee = type(self.env['hr.employee'])
        original = Employee._retail_rosters
        calls = []

        def counting(employee, employees, first, last):
            calls.append(len(employees))
            return original(employee, employees, first, last)

        with patch.object(Employee, '_retail_rosters', counting):
            sheet = self._report()._report_values()

        self.assertEqual(len(sheet['branches'][0]['people']), 3)
        self.assertEqual(calls, [3])

    def test_one_archived_person_prints_alone(self):
        """Review, an archived person chosen alone fell off the list, and everybody
        in the scope printed instead."""
        colleague = self._employee("Report Attendance Colleague", department_id=self.branch.id)
        self.env['retail.attendance.day'].sudo().create(
            {'employee_id': colleague.id, 'date': date(2026, 8, 3), 'state': 'ok'})
        report = self._report(employee_ids=[(6, 0, self.employee.ids)])
        self.employee.sudo().active = False
        self.env.flush_all()
        self.env.invalidate_all()

        self.assertIn(('employee_id', 'in', self.employee.ids), report._day_domain())
        people = [person['name'] for branch in report._report_values()['branches']
                  for person in branch['people']]
        self.assertEqual(people, [self.employee.name])

    def test_the_branch_prints_in_the_readers_language(self):
        """Review, the report dropped the reader's language, and an Arabic sheet named
        the branch by its other name."""
        self.env['res.lang']._activate_lang('ar_001')
        self.branch.with_context(lang='ar_001').name = "فرع التقرير"

        sheet = self._report().with_context(lang='ar_001')._report_values()
        self.assertEqual([branch['name'] for branch in sheet['branches']], ["فرع التقرير"])

    def test_a_past_month_stays_with_the_branch_it_was_worked_in(self):
        """Review, August printed under the branch they moved to in October."""
        self.env.flush_all()
        other = self._department("Report Attendance New Branch",
                                 parent_id=self.env.ref('ar_hr.branches_department').id)
        self.env['retail.employee.transfer'].sudo().create({
            'employee_id': self.employee.id, 'kind': 'transfer', 'date': date(2026, 10, 5),
            'from_department_id': self.branch.id, 'to_department_id': other.id,
            'reason': "Moved after the month."})._retail_apply()
        self.assertEqual(self.employee.department_id, other)

        sheet = self._report()._report_values()
        self.assertEqual([branch['name'] for branch in sheet['branches']], [self.branch.name])
        self.assertEqual(sheet['totals']['employees'], 1)
        moved = self._report(department_ids=[(6, 0, other.ids)])._report_values()
        self.assertFalse([p for branch in moved['branches'] for p in branch['people']])

    def test_the_counts_follow_the_judged_days(self):
        sheet = self._report()._report_values()
        person = sheet['branches'][0]['people'][0]
        self.assertEqual(person['absent'], 1)
        self.assertEqual(person['rest'], 1)
        self.assertEqual(person['late'], 1)
        self.assertEqual(person['late_minutes'], 40)
        self.assertAlmostEqual(person['deduction_days'], 1.75)
        self.assertEqual(sheet['totals']['employees'], 1)

    # ------------------------------------------------------------------ the days due

    def _shift(self):
        return self.env['retail.shift.type'].create({
            'name': 'Report Test 09-17', 'code': 'REPTEST_%s' % self.employee.id,
            'shift_family': 'fixed', 'hour_from': 9.0, 'hour_to': 17.0,
            'effective_date': '2024-01-01'})

    def _weekdays(self, first, last, rest):
        return sum(1 for n in range((last - first).days + 1)
                   if (first + timedelta(days=n)).weekday() != rest)

    def _rest(self):
        policy = self.employee._retail_policy()
        return int(policy.rest_dayofweek or 4) if policy else 4

    def _person(self, report=None):
        return (report or self._report())._report_values()['branches'][0]['people'][0]

    def test_work_days_are_the_months_days_less_the_rest_day_not_the_roster(self):
        """one person printed 12 work days, the next 5 and the next 4 --
        whatever part of the roster the branch had entered. With no roster at all the whole
        month is still due, the weekly rest day aside."""
        self.env['retail.attendance.day'].sudo().search(
            [('employee_id', '=', self.employee.id)]).unlink()
        self._enrol(self._device(department=self.branch), 'RPT1', self.employee)

        person = self._person()

        due = self._weekdays(date(2026, 7, 21), date(2026, 8, 20), self._rest())
        self.assertEqual(person['workdays'], due, "the person with no day at all is reported")
        self.assertEqual(person['present'], 0)
        self.assertEqual(person['no_roster'], due, "none of it could be judged an absence")
        self.assertEqual(person['rate'], 0.0)

    def test_the_roster_moves_the_rest_day_and_a_shift_on_it_is_due(self):
        rest = self._rest()
        shift = self._shift()
        Roster = self.env['retail.shift.roster'].with_context(retail_defer_pairing=True)
        rest_day = next(date(2026, 8, 10) + timedelta(days=n) for n in range(7)
                        if (date(2026, 8, 10) + timedelta(days=n)).weekday() == rest)
        other_day = rest_day + timedelta(days=1)
        Roster.create([
            {'employee_id': self.employee.id, 'date': rest_day, 'shift_type_id': shift.id},
            {'employee_id': self.employee.id, 'date': other_day, 'is_rest': True}])

        due, away = self._report()._due_days(self.employee.sudo(), {})

        self.assertIn(rest_day, due, "a shift rostered on the branch's rest day is due")
        self.assertNotIn(other_day, due, "the roster's own rest day is not")
        self.assertFalse(away)

    def test_only_the_employment_and_never_ahead_of_today(self):
        self.employee.sudo().hire_date = date(2026, 8, 11)
        person = self._person()
        self.assertEqual(person['workdays'],
                         self._weekdays(date(2026, 8, 11), date(2026, 8, 20), self._rest()),
                         "nothing before the hire date is due")

        report = self._report()
        report.action_current_month()
        today = fields.Date.context_today(report)
        rows = report._report_values()['branches']
        due = rows[0]['people'][0]['workdays'] if rows else 0
        self.assertLessEqual(
            due, self._weekdays(max(report.date_from, date(2026, 8, 11)), today, self._rest()))

    def test_leave_and_errands_are_not_due_and_the_rate_counts_either_punch(self):
        Day = self.env['retail.attendance.day'].sudo()
        shift = self._shift()
        Day.search([('employee_id', '=', self.employee.id)]).unlink()
        for day, values in (
                (date(2026, 8, 10), {'state': 'review', 'shift_type_id': shift.id,
                                     'actual_check_out': datetime(2026, 8, 10, 15)}),
                (date(2026, 8, 11), {'state': 'absent', 'shift_type_id': shift.id}),
                (date(2026, 8, 12), {'state': 'leave', 'shift_type_id': shift.id}),
                (date(2026, 8, 13), {'state': 'mission'})):
            Day.create({'employee_id': self.employee.id, 'date': day, **values})
        due = self._weekdays(date(2026, 7, 21), date(2026, 8, 20), self._rest())

        person = self._person()

        self.assertEqual(person['away'], 2)
        self.assertEqual(person['workdays'], due - 2, "leave and an errand are not days due")
        self.assertEqual(person['present'], 1, "a check-out alone still shows the person came")
        self.assertEqual(person['absent'], 1)
        self.assertEqual(person['no_roster'], due - 2 - 1 - 1)
        self.assertEqual(person['rate'], round(100.0 / (due - 2), 1))

    def test_the_buttons_move_to_the_financial_month(self):
        report = self._report()
        report.action_current_month()
        self.assertEqual((report.date_from, report.date_to),
                         self.env.company._retail_financial_month())
        start = report.date_from
        report.action_previous_month()
        self.assertEqual(report.date_to, start - timedelta(days=1))

    def test_it_prints(self):
        report = self._report()
        action = self.env.ref('ar_attendance.action_report_attendance_monthly')
        html = action._render_qweb_html(action.report_name, report.ids)[0].decode()
        self.assertIn(self.employee.name, html)
        self.assertIn(self.branch.name, html)

    # ------------------------------------------------------------------ who reads a wizard

    def test_a_wizard_is_read_only_by_whoever_made_it(self):
        """Otherwise a colleague's wizard id put into /report/pdf/... shows which branches and
        people they were looking into."""
        Report = self.env['retail.attendance.report']
        owner = self._user_in('hr.group_hr_user', 'rc_report_owner')
        colleague = self._user_in('hr.group_hr_user', 'rc_report_colleague')
        report = Report.with_user(owner).create({
            'date_from': date(2026, 7, 21), 'date_to': date(2026, 8, 20),
            'department_ids': [(6, 0, self.branch.ids)]})

        self.assertFalse(Report.with_user(colleague).search([('id', '=', report.id)]))
        with self.assertRaises(AccessError):
            report.with_user(colleague).read(['department_ids'])
        with self.assertRaises(AccessError):
            report.with_user(colleague).write({'date_from': date(2026, 6, 21)})
        with self.assertRaises(AccessError):
            report.with_user(colleague).unlink()

        sheet = report.with_user(owner)._report_values()
        self.assertEqual(sheet['totals']['employees'], 1)


@tagged('post_install', '-at_install')
class TestBranchClosingSummary(RetailAttendanceCase):
    """Change 14: the branch closing summary HR reviews and the General Manager approves carries
    the job, the rest days, the absences without permission and the overtime (T31)."""

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Summary Branch", parent_id=root.id)
        self.other = self._department("Summary Other Branch", parent_id=root.id)
        self.job = self.env['hr.job'].create({'name': "Summary Cashier"})
        self.employee = self._employee("Summary Person", department_id=self.branch.id,
                                       job_id=self.job.id)
        self.outsider = self._employee("Summary Outsider", department_id=self.other.id)
        Day = self.env['retail.attendance.day'].sudo()
        for employee, day, values in (
                (self.employee, date(2026, 8, 4), {'state': 'absent', 'deduction_days': 1.5}),
                # Excused, as ar_leave answers it (below), and never by what it costs.
                (self.employee, date(2026, 8, 5), {'state': 'absent', 'deduction_days': 1.0}),
                (self.employee, date(2026, 8, 7), {'state': 'rest'}),
                (self.outsider, date(2026, 8, 4), {'state': 'absent', 'deduction_days': 1.5})):
            Day.create({'employee_id': employee.id, 'date': day, **values})
        self.patch(type(Day), '_retail_absence_excused',
                   lambda day: day.date == date(2026, 8, 5))

    def _overtime(self, employee, hours, state, day):
        record = self.env['hr.attendance'].sudo().create({
            'employee_id': employee.id,
            'check_in': datetime(2026, 8, day, 7, 0), 'check_out': datetime(2026, 8, day, 18, 0)})
        record.write({'retail_overtime_state': state, 'retail_overtime_hours': hours,
                      'retail_shift_day': date(2026, 8, day)})

    def _sheet(self, user=None, branches=None):
        Report = self.env['retail.attendance.report']
        report = (Report.with_user(user) if user else Report).create({
            'date_from': date(2026, 7, 21), 'date_to': date(2026, 8, 20),
            'department_ids': [(6, 0, (branches or self.branch | self.other).ids)]})
        return report, report._report_values()

    def _people(self, sheet):
        return {person['name']: person for branch in sheet['branches']
                for person in branch['people']}

    def test_the_summary_carries_the_closing_columns(self):
        self._overtime(self.employee, 2.0, 'approved', 12)
        self._overtime(self.employee, 1.0, 'proposed', 13)
        self._overtime(self.employee, 5.0, 'refused', 14)

        report, sheet = self._sheet()
        person = self._people(sheet)[self.employee.name]

        self.assertEqual(person['job'], "Summary Cashier")
        self.assertEqual(person['rest'], 1)
        self.assertEqual(person['absent'], 2)
        self.assertEqual(person['unexcused'], 1, "an excused absence is not without permission")
        self.assertEqual(person['overtime'], 3.0, "refused overtime was counted")
        self.assertEqual(sheet['totals']['unexcused'], 2)
        action = self.env.ref('ar_attendance.action_report_attendance_monthly')
        html = action._render_qweb_html(action.report_name, report.ids)[0].decode()
        for heading in ("Job", "Rest days", "Absent Without Permission", "Overtime Hours",
                        "Summary Cashier", "General Manager", "HR Manager"):
            self.assertIn(heading, html)

    def test_overtime_is_read_once_for_everybody(self):
        """One grouped read for the whole sheet: five people or fifty, the same query."""
        Report = type(self.env['retail.attendance.report'])
        original = Report._report_overtime
        calls = []

        def counting(report, employees):
            calls.append(len(employees))
            return original(report, employees)

        for n in range(4):
            extra = self._employee("Summary Extra %s" % n, department_id=self.branch.id)
            self.env['retail.attendance.day'].sudo().create(
                {'employee_id': extra.id, 'date': date(2026, 8, 4), 'state': 'ok'})
            self._overtime(extra, 1.0, 'approved', 12)
        with patch.object(Report, '_report_overtime', counting):
            sheet = self._sheet(branches=self.branch)[1]

        self.assertEqual(calls, [5])
        self.assertEqual(sheet['totals']['overtime'], 4.0)

    def _queries_for(self, how_many):
        for n in range(how_many):
            extra = self._employee("Summary Count %s %s" % (how_many, n),
                                   department_id=self.branch.id)
            self.env['retail.attendance.day'].sudo().create(
                {'employee_id': extra.id, 'date': date(2026, 8, 4), 'state': 'absent',
                 'deduction_days': 1.5})
            self._overtime(extra, 1.0, 'approved', 12)
        report = self.env['retail.attendance.report'].create({
            'date_from': date(2026, 7, 21), 'date_to': date(2026, 8, 20),
            'department_ids': [(6, 0, self.branch.ids)]})
        self.env.flush_all()
        self.env.invalidate_all()
        before = self.env.cr.sql_log_count
        report._report_values()
        return self.env.cr.sql_log_count - before

    def test_the_summary_costs_the_same_queries_for_5_or_50_people(self):
        five = self._queries_for(5)
        fifty = self._queries_for(45)
        self.assertLessEqual(fifty, five + 5,
                             "%s queries for 5 people, %s for 50" % (five, fifty))

    def test_the_close_opens_its_branch_summary(self):
        """The button on the close names the attendance report with the close's own period and
        branch, for HR and the General Manager only."""
        view = self.env.ref('ar_attendance.view_attendance_month_close_form_summary_button')
        arch = view.arch_db
        action = self.env.ref('ar_attendance.action_attendance_report')
        self.assertIn('name="%s"' % action.id, arch)
        self.assertIn("default_department_ids", arch)
        self.assertIn('groups="hr.group_hr_user,ar_hr.group_ceo"', arch)


@tagged('post_install', '-at_install')
class TestAttendanceReportDaysCounted(RetailAttendanceCase):
    """Administration's report printed 96 "no roster" days for a department
    that has no roster, the people who forgot a scan as not there, and this morning as a day
    everybody missed."""

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.department = self._department("Report Fixed Shift Office", parent_id=root.id)
        self.employee = self._employee("Report Fixed Shift Person",
                                       department_id=self.department.id)
        self._enrol(self._device(department=self.department), 'RFX1', self.employee)
        self.shift = self.env['retail.shift.type'].create({
            'name': 'Report Fixed 09-17', 'code': 'REPFIX_%s' % self.employee.id,
            'shift_family': 'fixed', 'hour_from': 9.0, 'hour_to': 17.0,
            'effective_date': '2024-01-01'})
        self.env['retail.branch.policy'].search(
            [('department_id', '=', self.department.id)]).unlink()
        self.policy = self.env['retail.branch.policy'].create({
            'department_id': self.department.id, 'shift_policy': 'fixed',
            'fixed_shift_type_id': self.shift.id, 'rest_dayofweek': '4'})
        self.Day = self.env['retail.attendance.day'].sudo()

    def _person(self, date_from=date(2026, 7, 21), date_to=date(2026, 8, 20)):
        report = self.env['retail.attendance.report'].create({
            'date_from': date_from, 'date_to': date_to,
            'department_ids': [(6, 0, self.department.ids)]})
        return report._report_values()['branches'][0]['people'][0]

    def _due(self, first, last):
        return sum(1 for n in range((last - first).days + 1)
                   if (first + timedelta(days=n)).weekday() != 4)

    def test_a_fixed_shift_has_no_roster_days(self):
        """A working day of a fixed shift with no scan is not "no roster" -- before the absence
        rule took effect it is a day due and missed, from then on it is judged absent."""
        self.Day.create({'employee_id': self.employee.id, 'date': date(2026, 8, 4),
                         'state': 'absent', 'shift_source': 'fixed', 'deduction_days': 1.5})

        person = self._person()

        due = self._due(date(2026, 7, 21), date(2026, 8, 20))
        self.assertEqual(person['workdays'], due)
        self.assertEqual(person['absent'], 1)
        self.assertEqual(person['no_roster'], 0,
                         "the department's fixed shift is its schedule")
        self.assertEqual(person['rate'], 0.0)

    def test_a_branch_without_a_roster_still_shows_its_hidden_absence(self):
        self.policy.write({'shift_policy': 'roster', 'fixed_shift_type_id': False})
        person = self._person()
        self.assertEqual(person['no_roster'], self._due(date(2026, 7, 21), date(2026, 8, 20)))

    def test_a_forgotten_punch_is_a_day_the_person_came(self):
        self.Day.create({'employee_id': self.employee.id, 'date': date(2026, 8, 4),
                         'state': 'deduction', 'shift_source': 'fixed', 'missing_punch': True,
                         'deduction_days': 0.25})

        person = self._person()

        self.assertEqual(person['present'], 1)
        self.assertEqual(person['missing'], 1)
        self.assertEqual(person['rate'],
                         round(100.0 / self._due(date(2026, 7, 21), date(2026, 8, 20)), 1))

    def test_a_single_scan_on_a_day_nobody_rostered_is_a_day_the_person_came(self):
        self.policy.write({'shift_policy': 'roster', 'fixed_shift_type_id': False})
        self.Day.create({'employee_id': self.employee.id, 'date': date(2026, 8, 4),
                         'state': 'review', 'shift_source': 'unset'})

        person = self._person()

        due = self._due(date(2026, 7, 21), date(2026, 8, 20))
        self.assertEqual(person['present'], 1)
        self.assertEqual(person['no_roster'], due - 1, "the day they came is no hidden absence")

    def test_today_counts_once_it_is_judged(self):
        today = fields.Date.context_today(self.env['retail.attendance.report'])
        first = today - timedelta(days=7)

        person = self._person(first, today + timedelta(days=10))
        self.assertEqual(person['workdays'], self._due(first, today - timedelta(days=1)),
                         "this morning is not a day missed while the shift is still on")

        self.Day.create({'employee_id': self.employee.id, 'date': today, 'state': 'ok',
                         'shift_source': 'fixed', 'actual_check_in': datetime.combine(
                             today, datetime.min.time()) + timedelta(hours=6)})
        person = self._person(first, today + timedelta(days=10))
        self.assertEqual(person['workdays'], self._due(first, today))
        self.assertEqual(person['present'], 1)
