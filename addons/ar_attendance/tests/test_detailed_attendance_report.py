"""The detailed attendance report (HR change 13): HR's paper form, one row a day, from the figures
the attendance days already hold."""
import base64
import io
import re
import zipfile
from datetime import date, datetime

from lxml import etree

from odoo.exceptions import AccessError
from odoo.tests import tagged

from ..models.clock import hhmm
from ..models.retail_attendance_pairing import PARAM_TIMEZONE
from .common import RetailAttendanceCase

AUGUST = (date(2026, 8, 1), date(2026, 8, 31))
REPORT = 'report.ar_attendance.report_attendance_detailed'


@tagged('post_install', '-at_install')
class TestDetailedAttendanceReport(RetailAttendanceCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # The clock is read in UTC here so the times below print as they are written.
        cls.env['ir.config_parameter'].sudo().set_param(PARAM_TIMEZONE, 'UTC')

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Detail Branch", parent_id=root.id)
        self.management = self._department("Detail Management", parent_id=self.branch.id)
        self.section = self._department("Detail Section", parent_id=self.management.id)
        self.shift = self.env['retail.shift.type'].create({
            'name': 'Detail 09-18', 'code': 'DETAIL_0918', 'shift_family': 'fixed',
            'hour_from': 9.0, 'hour_to': 18.0, 'effective_date': '2024-01-01'})

    def _person(self, name, department=None):
        employee = self._employee(name, department_id=(department or self.section).id,
                                  job_id=self.env['hr.job'].create({'name': 'Detail Job'}).id)
        employee.sudo().ssnid = '78607005'
        return employee

    def _attendance(self, employee, check_in, check_out, **values):
        """An attendance of the day, with the figures the overtime run left on it."""
        day = self.env['retail.attendance.day'].sudo().search(
            [('employee_id', '=', employee.id), ('date', '=', check_in.date())])
        return self.env['hr.attendance'].sudo().create({
            'employee_id': employee.id, 'check_in': check_in, 'check_out': check_out,
            'retail_shift_day': check_in.date(), 'retail_day_id': day.id, **values})

    def _month(self, employee):
        """A normal day, lateness, overtime, a shortfall under a permission, an absence, the rest
        day, a forgotten punch, a day nobody rostered short of the full day, the weekly rest
        worked, leave and an errand."""
        Day = self.env['retail.attendance.day'].sudo()

        def at(day, hour, minute=0):
            return datetime(2026, 8, day, hour, minute)

        base = {'employee_id': employee.id, 'shift_type_id': self.shift.id,
                'shift_source': 'roster'}
        for day, values in (
                (1, {'state': 'ok', 'actual_check_in': at(1, 9), 'actual_check_out': at(1, 18)}),
                (2, {'state': 'deduction', 'deduction_days': 0.25, 'late_minutes': 40,
                     'late_arrival': True, 'actual_check_in': at(2, 9, 40),
                     'actual_check_out': at(2, 18)}),
                (3, {'state': 'ok', 'actual_check_in': at(3, 9),
                     'actual_check_out': at(3, 20, 30)}),
                (4, {'state': 'permission', 'permission_used': True, 'early_leave_minutes': 45,
                     'motammem_minutes': 45,
                     'actual_check_in': at(4, 9), 'actual_check_out': at(4, 17, 15)}),
                (5, {'state': 'absent', 'deduction_days': 1.5}),
                (6, {'state': 'rest', 'shift_type_id': False, 'shift_source': 'rest'}),
                (7, {'state': 'warning', 'missing_punch': True}),
                (8, {'state': 'review', 'shift_type_id': False, 'shift_source': 'unset',
                     'excess_minutes': 30, 'motammem_minutes': 30, 'actual_check_in': at(8, 10),
                     'actual_check_out': at(8, 18, 30)}),
                (9, {'state': 'ok', 'actual_check_in': at(9, 9), 'actual_check_out': at(9, 17)}),
                (10, {'state': 'leave'}),
                (11, {'state': 'mission'})):
            Day.create({**base, 'date': date(2026, 8, day), **values})
        self._attendance(employee, at(3, 9), at(3, 20, 30), retail_overtime_minutes=150)
        self._attendance(employee, at(9, 9), at(9, 17), retail_overtime_minutes=480,
                         retail_overtime_rest_day=True,
                         retail_manually_confirmed=True)
        # The forgotten punch's one scan, on the daily check in / out row.
        self.env['ar.daily.attendance'].sudo().create({
            'employee_id': employee.id, 'date': date(2026, 8, 7), 'check_in': at(7, 9, 5),
            'punch_count': 1})

    def _sheets(self, employees, user=None):
        report = self.env[REPORT].with_user(user) if user else self.env[REPORT]
        return report._detailed_sheets(employees, *AUGUST)

    def test_detailed_report_matches_the_paper(self):
        employee = self._person("Detail Person")
        self._month(employee)

        sheet, = self._sheets(employee)

        self.assertEqual(sheet['branch'], "Detail Branch")
        self.assertEqual(sheet['management'], "Detail Management")
        self.assertEqual(sheet['section'], "Detail Section")
        self.assertEqual(sheet['code'], employee.employee_code or '')
        self.assertEqual(sheet['name'], "Detail Person")
        self.assertEqual(sheet['insurance'], '78607005')
        self.assertEqual(sheet['job'], 'Detail Job')
        self.assertEqual(sheet['shift'], 'Detail 09-18, Open shift',
                         "a day nobody rostered is the open shift")

        rows = sheet['rows']
        self.assertEqual(len(rows), 31, "one row a day of the period, days with no record too")
        columns = ('check_in', 'check_out', 'worked_minutes', 'late_minutes', 'overtime_minutes',
                   'motammem_minutes', 'leave', 'mission', 'permission', 'rest', 'absent',
                   'manual', 'grey')
        expected = {
            1: ('09:00', '18:00', 540, 0, 0, 0, False, False, False, False, False, False, False),
            2: ('09:40', '18:00', 500, 40, 0, 0, False, False, False, False, False, False, False),
            3: ('09:00', '20:30', 690, 0, 150, 0, False, False, False, False, False, False, False),
            4: ('09:00', '17:15', 495, 0, 0, 45, False, False, True, False, False, False, False),
            5: ('', '', 0, 0, 0, 0, False, False, False, False, True, False, True),
            6: ('', '', 0, 0, 0, 0, False, False, False, True, False, False, True),
            7: ('09:05', '', 0, 0, 0, 0, False, False, False, False, False, False, False),
            8: ('10:00', '18:30', 510, 0, 0, 30, False, False, False, False, False, False, False),
            9: ('09:00', '17:00', 480, 0, 480, 0, False, False, False, False, False, True, False),
            10: ('', '', 0, 0, 0, 0, True, False, False, False, False, False, False),
            11: ('', '', 0, 0, 0, 0, False, True, False, False, False, False, False),
            12: ('', '', 0, 0, 0, 0, False, False, False, False, False, False, False),
        }
        for day, values in expected.items():
            row = rows[day - 1]
            self.assertEqual(row['date'], date(2026, 8, day))
            self.assertEqual(row['date_text'], '2026/08/%02d' % day)
            self.assertEqual(row['weekday'], date(2026, 8, day).strftime('%A'))
            self.assertEqual(tuple(row[column] for column in columns), values,
                             "the row of 2026-08-%02d" % day)

        self.assertEqual(sheet['totals'], {
            'work_days': 7, 'mission_days': 1, 'worked_minutes': 3215,
            'rest_days': 1, 'leave_days': 1, 'absent_days': 1,
            'overtime_normal': 150, 'overtime_rest': 480, 'overtime_total': 630,
            'late_minutes': 40, 'motammem_minutes': 75,
        })

        html = self.env['ir.actions.report']._render_qweb_html(
            'ar_attendance.report_attendance_detailed', employee.ids,
            data={'date_from': '2026-08-01', 'date_to': '2026-08-31'})[0].decode()
        for text in ('Detail Person', '78607005', '2026/08/31', '02:30', '00:40', '01:15',
                     '53:35', '10:30', '630', 'rc-grey'):
            self.assertIn(text, html)

    def test_only_hr_and_the_general_manager_print_the_report(self):
        employee = self._person("Detail Guarded")
        self._month(employee)
        leader = self._user_in('ar_hr.group_team_leader', 'rc_detail_leader')
        hr_officer = self._user_in('hr.group_hr_user', 'rc_detail_hr')

        with self.assertRaises(AccessError):
            self._sheets(employee, user=leader)
        with self.assertRaises(AccessError):
            self.env[REPORT].with_user(leader)._get_report_values(employee.ids)
        with self.assertRaises(AccessError):
            self.env['retail.attendance.report'].with_user(leader).create({
                'date_from': AUGUST[0], 'date_to': AUGUST[1]})

        sheet, = self._sheets(employee, user=hr_officer)
        self.assertEqual(sheet['totals']['work_days'], 7)
        action = self.env['retail.attendance.report'].with_user(hr_officer).create({
            'date_from': AUGUST[0], 'date_to': AUGUST[1],
            'department_ids': [(6, 0, self.branch.ids)]}).action_print_detailed()
        self.assertEqual(action['context']['active_ids'], employee.ids)
        self.assertEqual(action['data']['date_from'], '2026-08-01')

        general_manager = self._user_in('ar_hr.group_ceo', 'rc_detail_gm')
        sheet, = self._sheets(employee, user=general_manager)
        self.assertEqual(sheet['totals']['work_days'], 7)
        action = self.env['retail.attendance.report'].with_user(general_manager).create({
            'date_from': AUGUST[0], 'date_to': AUGUST[1],
            'employee_ids': [(6, 0, employee.ids)]}).action_print_detailed()
        html = self.env['ir.actions.report'].with_user(general_manager)._render_qweb_html(
            action['report_name'], None, data=action['data'])[0].decode()
        self.assertIn("Detail Guarded", html)

    def test_form_one_may_2026_open_shift(self):
        """HR's form 1 (open shift, May 2026), all 31 rows: 7 days of two scans, 13 of one
        (7 in, 6 out) and 11 absent. Footer: hours 72:58, absent 11, «عمل» 14 (the days with a
        check-in), متمم 5:16. Two days carry seconds: each time is floored to the minute first."""
        employee = self._person("Detail Form One")
        Day = self.env['retail.attendance.day'].sudo()
        base = {'employee_id': employee.id, 'shift_source': 'unset'}

        def at(day, hour, minute, second=0):
            return datetime(2026, 5, day, hour, minute, second)

        for day in (1, 2, 3, 4, 7, 8, 13, 15, 16, 19, 24):
            Day.create({**base, 'date': date(2026, 5, day), 'state': 'absent'})
        lone = {5: ('check_in', at(5, 10, 29)), 6: ('check_in', at(6, 10, 22)),
                9: ('check_out', at(9, 21, 22)), 10: ('check_out', at(11, 0, 13)),
                11: ('check_out', at(11, 20, 36)), 14: ('check_out', at(14, 20, 3)),
                17: ('check_out', at(17, 23, 18)), 21: ('check_in', at(21, 10, 24)),
                22: ('check_out', at(22, 22, 42)), 23: ('check_in', at(23, 10, 28)),
                26: ('check_in', at(26, 10, 57)), 29: ('check_in', at(29, 11, 15)),
                30: ('check_in', at(30, 10, 12))}
        for day, (side, moment) in lone.items():
            Day.create({**base, 'date': date(2026, 5, day), 'state': 'warning',
                        'missing_punch': True})
            self.env['ar.daily.attendance'].sudo().create({
                'employee_id': employee.id, 'date': date(2026, 5, day), side: moment,
                'punch_count': 1})
        pairs = {12: (at(12, 10, 55, 40), at(12, 20, 58, 10)), 18: (at(18, 10, 55), at(18, 20, 4)),
                 20: (at(20, 9, 28), at(20, 20, 7)), 25: (at(25, 10, 44), at(25, 23, 8)),
                 27: (at(27, 7, 51), at(28, 1, 50)), 28: (at(28, 15, 27), at(28, 20, 0)),
                 31: (at(31, 10, 12, 50), at(31, 18, 23, 20))}
        # «المتمم» as the day's judgement leaves it: the full nine hours less the time worked.
        motammem = {28: 267, 31: 49}
        for day, (check_in, check_out) in pairs.items():
            Day.create({**base, 'date': date(2026, 5, day), 'state': 'review',
                        'actual_check_in': check_in, 'actual_check_out': check_out,
                        'motammem_minutes': motammem.get(day, 0)})

        sheet, = self.env[REPORT]._detailed_sheets(employee, date(2026, 5, 1), date(2026, 5, 31))

        rows = {row['date'].day: row for row in sheet['rows']}
        self.assertEqual(len(rows), 31)
        self.assertEqual({day: rows[day]['worked_minutes'] for day in pairs},
                         {12: 603, 18: 549, 20: 639, 25: 744, 27: 1079, 28: 273, 31: 491})
        self.assertEqual((rows[10]['check_in'], rows[10]['check_out']), ('', '00:13'))
        self.assertEqual((rows[5]['check_in'], rows[5]['check_out']), ('10:29', ''))
        totals = sheet['totals']
        self.assertEqual(hhmm(totals['worked_minutes']), '72:58')
        self.assertEqual(totals['absent_days'], 11)
        self.assertEqual(totals['work_days'], 14)
        self.assertEqual({day: rows[day]['motammem_minutes'] for day in (28, 31)},
                         {28: 267, 31: 49})
        self.assertEqual(hhmm(totals['motammem_minutes']), '05:16')

    def test_work_hours_are_the_arrival_to_the_departure(self):
        """HR's paper counts 09:00 to 18:00 as 09:00, whatever the attendance's own worked
        hours say after the working schedule's lunch."""
        employee = self._person("Detail Lunch")
        self.env['retail.attendance.day'].sudo().create({
            'employee_id': employee.id, 'date': date(2026, 8, 3), 'state': 'ok',
            'actual_check_in': datetime(2026, 8, 3, 9),
            'actual_check_out': datetime(2026, 8, 3, 18),
            'worked_hours': 8.0})

        sheet, = self._sheets(employee)

        self.assertEqual(sheet['rows'][2]['worked_minutes'], 540)
        self.assertEqual(sheet['totals']['worked_minutes'], 540)

    def test_a_long_gone_archived_person_is_not_printed_with_the_department(self):
        """Archived with no departure date, no contract end and no day in the period: no page
        of empty rows. Archived with a day in it, or leaving during it, still printed."""
        stayer = self._person("Detail Dept Stayer")
        gone = self._person("Detail Dept Gone")
        with_day = self._person("Detail Dept With Day")
        leaving = self._person("Detail Dept Leaving")
        self.env['retail.attendance.day'].sudo().create({
            'employee_id': with_day.id, 'date': date(2026, 8, 2), 'state': 'ok'})
        leaving.sudo().departure_date = date(2026, 8, 10)
        (gone | with_day | leaving).sudo().write({'active': False})

        action = self.env['retail.attendance.report'].create({
            'date_from': AUGUST[0], 'date_to': AUGUST[1],
            'department_ids': [(6, 0, self.section.ids)]}).action_print_detailed()

        self.assertEqual(action['context']['active_ids'],
                         (stayer | with_day | leaving).sorted('name').ids)

    def test_both_buttons_print_the_way_the_web_client_asks(self):
        """With data on the action the web client asks /report/pdf/<name> with no record ids, and
        the controller renders with docids None: the people travel in the data."""
        employee = self._person("Detail Client")
        self._month(employee)
        hr_officer = self._user_in('hr.group_hr_user', 'rc_detail_client_hr')
        for values in ({'employee_ids': [(6, 0, employee.ids)]},
                       {'department_ids': [(6, 0, self.section.ids)]}):
            action = self.env['retail.attendance.report'].with_user(hr_officer).create({
                'date_from': AUGUST[0], 'date_to': AUGUST[1], **values}).action_print_detailed()
            Report = self.env['ir.actions.report'].with_user(hr_officer)
            html = Report.with_context(action['context'])._render_qweb_html(
                action['report_name'], None,
                data=dict(action['data'], context=action['context']))[0].decode()
            self.assertIn("Detail Client", html)
            self.assertIn("53:35", html)

    def test_a_department_reads_in_the_same_queries_whatever_its_size(self):
        def queries(count):
            department = self._department("Detail Dept %s" % count, parent_id=self.section.id)
            employees = self.env['hr.employee']
            for n in range(count):
                employee = self._person("Detail %s-%s" % (count, n), department)
                self._month(employee)
                employees |= employee
            # Once to fill the registry's caches (the language, the timezone setting), then
            # counted on a cold record cache.
            self._sheets(employees)
            self.env.invalidate_all()
            before = self.env.cr.sql_log_count
            sheets = self._sheets(employees)
            spent = self.env.cr.sql_log_count - before
            self.assertEqual(len(sheets), count)
            self.assertTrue(all(s['totals']['overtime_total'] == 630 for s in sheets))
            return spent

        self.assertEqual(queries(2), queries(6))

    def test_the_day_list_exports_hr_s_daily_sheet(self):
        """HR change 18: the day list's Excel export, in the columns of HR's daily sheet."""
        employee = self._person("Detail Exported")
        self._month(employee)
        days = self.env['retail.attendance.day'].search([('employee_id', '=', employee.id)])
        self.assertEqual(days.filtered(lambda d: d.date == date(2026, 8, 3)).overtime_minutes, 150)
        branch_manager = self._user_in('ar_hr.group_team_leader', 'rc_export_bm')
        with self.assertRaises(AccessError):
            days.with_user(branch_manager).action_export_xlsx()

        action = days.with_user(self._user_in('hr.group_hr_user', 'rc_export_hr')) \
            .action_export_xlsx()

        attachment = self.env['ir.attachment'].browse(
            int(re.search(r'/web/content/(\d+)', action['url']).group(1)))
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(attachment.datas))) as book:
            strings = book.read('xl/sharedStrings.xml').decode()
        for text in ("التاريخ", "الوردية", "حضور", "انصراف", "متمم", "يدوي", "ساعات العمل",
                     "Detail Exported", "2026/08/03", "20:30", "02:30", "11:30"):
            self.assertIn(text, strings)

    def test_the_general_manager_exports_the_day_list(self):
        """The export button on the day list is for HR and the General Manager, and works for both.
        A branch manager does not see it."""
        employee = self._person("Detail GM Export")
        self._month(employee)
        days = self.env['retail.attendance.day'].search([('employee_id', '=', employee.id)])
        view = self.env.ref('ar_attendance.view_attendance_day_list')

        def buttons(user):
            arch = days.with_user(user).get_views([(view.id, 'list')])['views']['list']['arch']
            # The list's own buttons: retail_reports adds one that opens its fingerprint report.
            return etree.fromstring(arch).xpath("//header/button[@type='object']/@name")

        general_manager = self._user_in('ar_hr.group_ceo', 'rc_export_gm')
        self.assertIn('action_export_xlsx', buttons(general_manager))
        self.assertIn('action_export_xlsx',
                      buttons(self._user_in('hr.group_hr_user', 'rc_export_button_hr')))
        self.assertNotIn('action_export_xlsx', buttons(
            self._user_in('ar_hr.group_team_leader', 'rc_export_button_bm')))
        action = days.with_user(general_manager).action_export_xlsx()
        self.assertIn('/web/content/', action['url'])

    def test_hr_picks_departments_by_their_full_names(self):
        """Every branch has its own كاشير: HR sees «Branch / كاشير»."""
        arch = self.env['retail.attendance.report'].with_user(
            self._user_in('hr.group_hr_user', 'rc_detail_picker_hr')).get_views(
                [(False, 'form')])['views']['form']['arch']
        hr_picker, = etree.fromstring(arch).xpath("//field[@name='department_ids']")
        self.assertNotIn('hierarchical_naming', hr_picker.get('context') or '')
