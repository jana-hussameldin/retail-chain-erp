"""The employee fingerprint report (change 18, form 2): one line per person per day as the
attendance days hold it, filtered by branch, work unit and employee, on screen and in Excel; HR
reads every branch, and the sheet costs the same queries for five people or fifty."""
import re
from datetime import date, datetime
from unittest.mock import patch

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged

from .test_reports import ReportFixtures

FINGERPRINT = 'retail.report.fingerprint'


@tagged('post_install', '-at_install')
class TestFingerprintReport(ReportFixtures, TransactionCase):

    def setUp(self):
        super().setUp()
        self._build()
        self.alice.employee_code = 'FP-ALICE'
        self.shift = self.env['retail.shift.type'].create({
            'name': 'Fingerprint 09-18', 'code': 'FP18_%s' % self.alice.id,
            'shift_family': 'morning', 'hour_from': 9.0, 'hour_to': 18.0,
            'effective_date': '2024-01-01'})
        self.Day = self.env['retail.attendance.day'].sudo()
        self.Day.create({
            'employee_id': self.alice.id, 'date': date(2026, 8, 10), 'state': 'permission',
            'shift_type_id': self.shift.id,
            # 10:22 and 20:47 in Cairo (UTC+3 in August).
            'actual_check_in': datetime(2026, 8, 10, 7, 22),
            'actual_check_out': datetime(2026, 8, 10, 17, 47),
            'worked_hours': 10.42, 'late_minutes': 82, 'late_arrival': True,
            'permission_used': True})
        self.Day.create({'employee_id': self.alice.id, 'date': date(2026, 8, 11),
                         'state': 'rest'})
        self.Day.create({'employee_id': self.bob.id, 'date': date(2026, 8, 10),
                         'state': 'absent', 'deduction_days': 1.5})
        self.Day.create({'employee_id': self.carol.id, 'date': date(2026, 8, 10),
                         'state': 'leave'})
        self.hr.tz = 'Africa/Cairo'

    def _overtime(self, employee, hours, state, day, start=7):
        record = self.env['hr.attendance'].sudo().create({
            'employee_id': employee.id, 'check_in': datetime(2026, 8, day, start, 0),
            'check_out': datetime(2026, 8, day, start + 1, 0)})
        record.write({'retail_overtime_state': state, 'retail_overtime_hours': hours,
                      'retail_shift_day': date(2026, 8, day)})

    def _rows(self, sheet):
        return [row for group in sheet['groups'] for row in group['rows']]

    def test_one_line_per_person_per_day_with_the_forms_columns(self):
        self._overtime(self.alice, 2.0, 'approved', 10)
        self._overtime(self.alice, 3.0, 'refused', 10, start=9)

        sheet = self._wizard(FINGERPRINT, self.hr)._sheet_values()

        keys = [column['key'] for column in sheet['columns']]
        self.assertEqual(keys[:8], ['date', 'shift', 'code', 'name', 'check_in', 'check_out',
                                    'late', 'overtime'])
        self.assertEqual(keys[-8:], ['leave', 'mission', 'permission', 'absent', 'rest',
                                     'rest_compensation', 'manual', 'worked'])
        motammem = 'motammem_minutes' in self.env['retail.attendance.day']._fields
        self.assertEqual('motammem' in keys, motammem,
                         "motammem is printed once the days carry it, and only then")
        rows = self._rows(sheet)
        self.assertEqual(len(rows), 4)
        worked = next(row for row in rows if row['name'] == self.alice.name
                      and row['date'] == date(2026, 8, 10))
        self.assertEqual((worked['code'], worked['shift'], worked['check_in'],
                          worked['check_out'], worked['late'], worked['overtime'],
                          worked['permission'], worked['worked']),
                         ('FP-ALICE', self.shift.name, '10:22', '20:47', 82, 2.0, 1, 10.42))
        rest = next(row for row in rows if row['name'] == self.alice.name
                    and row['date'] == date(2026, 8, 11))
        self.assertEqual((rest['rest'], rest['check_in'], rest['shift']), (1, '', "Day off"))
        absent = next(row for row in rows if row['name'] == self.bob.name)
        self.assertEqual(absent['shift'], "No shift",
                         "a day with no shift says so, not an empty cell (tester, 2026-12-15)")
        self.assertEqual(sheet['totals']['absent'], 1)
        self.assertEqual(sheet['totals']['leave'], 1)
        self.assertEqual([row['date'] for row in rows if row['name'] == self.alice.name],
                         [date(2026, 8, 10), date(2026, 8, 11)], "a person's days in order")

    def test_a_compensatory_rest_day_has_its_own_column(self):
        self.patch(type(self.env['hr.employee']), '_retail_rest_available',
                   lambda employee, year, exclude_leave=None: 1.0)
        leave = self.env['hr.leave'].sudo().create({
            'employee_id': self.alice.id, 'request_date_from': date(2026, 8, 12),
            'request_date_to': date(2026, 8, 12),
            'holiday_status_id': self.env.ref('ar_leave.leave_type_rest_compensation').id})
        day = self.Day.search([('employee_id', '=', self.alice.id),
                               ('date', '=', date(2026, 8, 12))]) or self.Day.create(
            {'employee_id': self.alice.id, 'date': date(2026, 8, 12)})
        day.state = 'leave'

        for approved in (False, True):
            if approved:
                leave.action_approve()
                day.state = 'leave'
            sheet = self._wizard(FINGERPRINT, self.hr)._sheet_values()
            row = next(row for row in self._rows(sheet) if row['name'] == self.alice.name
                       and row['date'] == date(2026, 8, 12))
            self.assertEqual((row['rest_compensation'], row['leave']),
                             (1, 0) if approved else (0, 1))
            self.assertEqual(sheet['totals']['rest_compensation'], 1 if approved else 0)

    def test_branch_work_unit_and_employee_filters(self):
        branch = self._wizard(FINGERPRINT, self.hr, department_ids=[(6, 0, self.branch.ids)])
        self.assertEqual(self._names(branch._sheet_values()), {self.alice.name, self.bob.name})
        unit = self._wizard(FINGERPRINT, self.hr, department_ids=[(6, 0, self.branch.ids)],
                            unit_ids=[(6, 0, self.section.ids)])
        self.assertEqual(self._names(unit._sheet_values()), {self.alice.name})
        person = self._wizard(FINGERPRINT, self.hr, employee_ids=[(6, 0, self.carol.ids)])
        self.assertEqual(self._names(person._sheet_values()), {self.carol.name})
        # The work units offered are the chosen branch's sections, never a branch.
        offered = self.env['hr.department'].search(unit.unit_domain)
        self.assertIn(self.section, offered)
        self.assertNotIn(self.branch, offered)
        self.assertNotIn(self.other, offered)

    def test_a_blank_cell_keeps_its_place_on_paper(self):
        """Tester, a cell holding no value (None, not an empty text) was not printed
        at all, so the rest of its row slid one column left. Any report's table: here the shift
        of every day is left without one."""
        wizard = self._wizard(FINGERPRINT, self.hr)
        columns = len(wizard._sheet_values()['columns'])
        report = self.env.ref(wizard._report_xmlid)
        with patch.object(type(wizard), '_shift_label', lambda _self, _day: None):
            html = self.env['ir.actions.report'].with_user(self.hr)._render_qweb_html(
                report.report_name, wizard.ids)[0].decode()
        body = html[html.index('<tbody>'):html.index('</tbody>')]
        rows = re.findall(r'<tr(?: class="(?:rc-zebra|rc-row-\w+| )*")?>(.*?)</tr>', body, re.S)
        lines = [row for row in rows if 'rc-num' in row]
        self.assertTrue(lines)
        for line in lines:
            self.assertEqual(len(re.findall(r'<td\b', line)), columns + 1, line)

    def test_a_work_unit_reads_with_its_branch(self):
        """Tester, every branch has its own الاستلامات, and the pickers listed the name
        six times with nothing to tell them apart; the header then named a unit and no branch."""
        twin = self.env['hr.department'].create({'name': self.section.name,
                                                 'parent_id': self.other.id})
        named = (self.section | twin).with_context(retail_with_branch=True)
        self.assertEqual(named.mapped('display_name'),
                         ["%s — %s" % (self.section.name, self.branch.name),
                          "%s — %s" % (self.section.name, self.other.name)])
        self.assertEqual(self.branch.with_context(retail_with_branch=True).display_name,
                         self.branch.name, "a branch reads as itself")
        self.assertEqual(self.section.display_name, self.section.complete_name,
                         "everywhere else the name is Odoo's own")
        wizard = self._wizard(FINGERPRINT, self.hr, department_ids=[(6, 0, self.branch.ids)],
                              unit_ids=[(6, 0, self.section.ids)])
        self.assertIn(("Work Units", "%s — %s" % (self.section.name, self.branch.name)),
                      wizard._sheet_values()['filters'])

    def test_the_salary_receipt_offers_sections_not_branches(self):
        wizard = self._wizard('retail.report.salary.receipt', self.hr)
        offered = self.env['hr.department'].search(wizard.unit_domain)
        self.assertIn(self.section, offered)
        self.assertNotIn(self.branch, offered)
        self.assertNotIn(self.env.ref('ar_hr.branches_department'), offered)

    def test_hr_reads_every_branch_and_a_team_leader_opens_nothing(self):
        everybody = self._wizard(FINGERPRINT, self.hr)._sheet_values()
        self.assertEqual(self._names(everybody), {self.alice.name, self.bob.name,
                                                  self.carol.name})
        with self.assertRaises(AccessError):
            self._wizard(FINGERPRINT, self.leader)

    def test_it_shows_on_screen_and_downloads_as_excel(self):
        wizard = self._wizard(FINGERPRINT, self.hr)
        self.assertEqual(wizard.action_preview()['report_type'], 'qweb-html')
        self.assertIn(self.alice.name, self._html(wizard))
        action = self._wizard(FINGERPRINT, self.hr, output_format='xlsx').action_print()
        self.assertEqual(action['type'], 'ir.actions.act_url')
        self.assertIn('download=true', action['url'])

    def _queries_for(self, how_many):
        for n in range(how_many):
            person = self._employee(self.branch)
            self.Day.create({'employee_id': person.id, 'date': date(2026, 8, 12),
                             'state': 'ok', 'shift_type_id': self.shift.id,
                             'actual_check_in': datetime(2026, 8, 12, 6, 0),
                             'actual_check_out': datetime(2026, 8, 12, 15, 0),
                             'worked_hours': 9.0})
            self._overtime(person, 1.0, 'approved', 12)
        wizard = self._wizard(FINGERPRINT, self.hr, department_ids=[(6, 0, self.branch.ids)])
        self.env.flush_all()
        self.env.invalidate_all()
        before = self.env.cr.sql_log_count
        wizard._sheet_values()
        return self.env.cr.sql_log_count - before

    def test_five_people_or_fifty_cost_the_same_queries(self):
        five = self._queries_for(5)
        fifty = self._queries_for(45)
        self.assertLessEqual(fifty, five + 3,
                             "%s queries for 5 people, %s for 50" % (five, fifty))
