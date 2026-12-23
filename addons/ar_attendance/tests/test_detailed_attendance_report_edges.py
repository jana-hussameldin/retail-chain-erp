"""The detailed attendance report and the day list's Excel export at their edges: periods across
the month end and with no days, a night shift, people who moved or left, the department tree,
closed months, overtime kinds, the clock format, the Excel columns and who may read it all."""
import base64
import io
import re
import zipfile
from datetime import date, datetime
from unittest.mock import patch

from lxml import etree

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from ..models.clock import hhmm
from ..models.retail_attendance_pairing import PARAM_TIMEZONE
from .common import RetailAttendanceCase

REPORT = 'report.ar_attendance.report_attendance_detailed'
JANUARY = (date(2026, 1, 1), date(2026, 1, 31))
XLSX_NS = {'m': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
ZERO_TOTALS = {
    'work_days': 0, 'mission_days': 0, 'worked_minutes': 0, 'rest_days': 0, 'leave_days': 0,
    'absent_days': 0, 'overtime_normal': 0, 'overtime_rest': 0, 'overtime_total': 0,
    'late_minutes': 0, 'motammem_minutes': 0}


def at(day, hour, minute=0, month=1, year=2026):
    return datetime(year, month, day, hour, minute)


@tagged('post_install', '-at_install')
class TestDetailedAttendanceReportEdges(RetailAttendanceCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].sudo().set_param(PARAM_TIMEZONE, 'UTC')

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Edge Branch", parent_id=root.id)
        self.management = self._department("Edge Management", parent_id=self.branch.id)
        self.section = self._department("Edge Section", parent_id=self.management.id)
        self.other_branch = self._department("Edge Other Branch", parent_id=root.id)
        self.shift = self.env['retail.shift.type'].create({
            'name': 'Edge 09-17', 'code': 'EDGE_0917', 'shift_family': 'fixed',
            'hour_from': 9.0, 'hour_to': 17.0, 'effective_date': '2024-01-01'})
        self.Day = self.env['retail.attendance.day'].sudo()

    # ------------------------------------------------------------------ helpers

    def _person(self, name, department=None):
        return self._employee(name, department_id=(department or self.section).id)

    def _day(self, employee, day, **values):
        return self.Day.create({'employee_id': employee.id, 'date': day,
                                'shift_type_id': self.shift.id, 'shift_source': 'roster',
                                'state': 'ok', **values})

    def _worked(self, employee, day, hours=8.0, **values):
        """A normal day 09:00 to 09:00 + hours, UTC."""
        start = datetime(day.year, day.month, day.day, 9)
        return self._day(employee, day, actual_check_in=start,
                         actual_check_out=start.replace(hour=9 + int(hours),
                                                        minute=int(round(hours % 1 * 60))),
                         **values)

    def _attendance(self, employee, check_in, check_out, **values):
        day = self.Day.search([('employee_id', '=', employee.id), ('date', '=', check_in.date())])
        return self.env['hr.attendance'].sudo().create({
            'employee_id': employee.id, 'check_in': check_in, 'check_out': check_out,
            'retail_shift_day': check_in.date(), 'retail_day_id': day.id, **values})

    def _sheets(self, employees, date_from=JANUARY[0], date_to=JANUARY[1], user=None):
        report = self.env[REPORT].with_user(user) if user else self.env[REPORT]
        return report._detailed_sheets(employees, date_from, date_to)

    def _row(self, sheet, day):
        row, = [row for row in sheet['rows'] if row['date'] == day]
        return row

    def _wizard(self, user=None, **values):
        Wizard = self.env['retail.attendance.report']
        if user:
            Wizard = Wizard.with_user(user)
        return Wizard.create({'date_from': JANUARY[0], 'date_to': JANUARY[1], **values})

    def _xlsx_rows(self, action):
        attachment = self.env['ir.attachment'].browse(
            int(re.search(r'/web/content/(\d+)', action['url']).group(1)))
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(attachment.datas))) as book:
            shared = etree.fromstring(book.read('xl/sharedStrings.xml'))
            sheet = etree.fromstring(book.read('xl/worksheets/sheet1.xml'))
        strings = [''.join(si.itertext()) for si in shared.findall('m:si', XLSX_NS)]
        rows = []
        for row in sheet.findall('.//m:sheetData/m:row', XLSX_NS):
            cells = [''] * 15
            for cell in row.findall('m:c', XLSX_NS):
                column = ord(re.match(r'[A-Z]+', cell.get('r')).group()) - ord('A')
                value = cell.find('m:v', XLSX_NS)
                if value is not None:
                    cells[column] = strings[int(value.text)] if cell.get('t') == 's' \
                        else value.text
            rows.append(cells)
        return rows

    def _other_company_hr(self):
        company = self.env['res.company'].create({'name': "Edge Other Company"})
        return self.env['res.users'].create({
            'name': 'rc_edge_other_hr', 'login': 'rc_edge_other_hr',
            'company_id': company.id, 'company_ids': [(6, 0, company.ids)],
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('hr.group_hr_user').id])]})

    # ------------------------------------------------------------------ periods

    def test_the_financial_month_crosses_the_calendar_month(self):
        employee = self._person("Edge Financial")
        for day in (date(2026, 1, 20), date(2026, 1, 21), date(2026, 1, 31), date(2026, 2, 1),
                    date(2026, 2, 20), date(2026, 2, 21)):
            self._worked(employee, day)

        sheet, = self._sheets(employee, date(2026, 1, 21), date(2026, 2, 20))

        rows = sheet['rows']
        self.assertEqual(len(rows), 31)
        self.assertEqual((rows[0]['date_text'], rows[-1]['date_text']),
                         ('2026/01/21', '2026/02/20'))
        self.assertEqual([row['date'] for row in rows if row['worked_minutes']],
                         [date(2026, 1, 21), date(2026, 1, 31), date(2026, 2, 1),
                          date(2026, 2, 20)], "the 20th and the 21st outside are left out")
        for row in rows:
            self.assertEqual(row['weekday'], row['date'].strftime('%A'), row['date_text'])
        self.assertEqual(sheet['totals']['work_days'], 4)
        self.assertEqual(sheet['totals']['worked_minutes'], 1920)

    def test_without_dates_the_report_prints_the_financial_month_of_today(self):
        employee = self._person("Edge Default Period")
        Company = type(self.env['res.company'])
        with patch.object(Company, '_retail_today', lambda self: date(2026, 2, 5)):
            values = self.env[REPORT]._get_report_values(employee.ids)
        self.assertEqual((values['date_from'], values['date_to']),
                         (date(2026, 1, 21), date(2026, 2, 20)))
        self.assertEqual(len(values['sheets'][0]['rows']), 31)

        with patch.object(Company, '_retail_today', lambda self: date(2026, 2, 21)):
            values = self.env[REPORT]._get_report_values(employee.ids)
        self.assertEqual((values['date_from'], values['date_to']),
                         (date(2026, 2, 21), date(2026, 3, 20)))
        self.assertEqual(len(values['sheets'][0]['rows']), 28)

    def test_a_single_day(self):
        employee = self._person("Edge Single")
        self._day(employee, date(2026, 1, 14), state='deduction', late_minutes=25,
                  actual_check_in=at(14, 9, 25), actual_check_out=at(14, 17))
        self._worked(employee, date(2026, 1, 15))

        sheet, = self._sheets(employee, date(2026, 1, 14), date(2026, 1, 14))

        row, = sheet['rows']
        self.assertEqual((row['date_text'], row['check_in'], row['check_out'],
                          row['worked_minutes'], row['late_minutes']),
                         ('2026/01/14', '09:25', '17:00', 455, 25))
        self.assertEqual(sheet['totals'], dict(ZERO_TOTALS, work_days=1, worked_minutes=455,
                                               late_minutes=25))
        self.assertEqual(sheet['shift'], 'Edge 09-17')

    def test_a_period_with_no_days_prints_empty_and_the_wizard_refuses_it(self):
        employee = self._person("Edge Empty")
        self._worked(employee, date(2026, 1, 14))

        sheet, = self._sheets(employee, date(2026, 1, 15), date(2026, 1, 14))
        self.assertEqual(sheet['rows'], [])
        self.assertEqual(sheet['totals'], ZERO_TOTALS)
        self.assertEqual(sheet['shift'], '')

        with self.assertRaises(ValidationError):
            self._wizard(date_from=date(2026, 1, 15), date_to=date(2026, 1, 14),
                         employee_ids=[(6, 0, employee.ids)])

    def test_a_person_with_no_day_at_all_gets_blank_rows(self):
        employee = self._person("Edge Nobody")

        sheet, = self._sheets(employee)

        self.assertEqual(len(sheet['rows']), 31)
        self.assertEqual(sheet['totals'], ZERO_TOTALS)
        for row in sheet['rows']:
            self.assertEqual((row['check_in'], row['check_out'], row['worked_minutes'],
                              row['grey'], row['shift']), ('', '', 0, False, ''))
        html = self.env['ir.actions.report']._render_qweb_html(
            'ar_attendance.report_attendance_detailed', employee.ids,
            data={'date_from': '2026-01-01', 'date_to': '2026-01-31'})[0].decode()
        self.assertIn('Edge Nobody', html)
        self.assertNotIn('class="rc-grey"', html)

    # ------------------------------------------------------------------ night shift

    def test_a_night_shift_stays_on_its_start_day_in_the_branch_clock(self):
        """Cairo is UTC+2 in January. 22:00 to 06:30 is on the 14th; a 00:30 arrival for the
        night of the 16th is on the 16th."""
        self.env['ir.config_parameter'].sudo().set_param(PARAM_TIMEZONE, 'Africa/Cairo')
        employee = self._person("Edge Night")
        self._day(employee, date(2026, 1, 14), actual_check_in=at(14, 20),
                  actual_check_out=at(15, 4, 30))
        self._day(employee, date(2026, 1, 16), state='deduction', late_minutes=90,
                  actual_check_in=at(16, 22, 30), actual_check_out=at(17, 5))
        # A forgotten punch on the night of the 18th: its one scan, after midnight local.
        self._day(employee, date(2026, 1, 18), state='warning', missing_punch=True)
        self.env['ar.daily.attendance'].sudo().create({
            'employee_id': employee.id, 'date': date(2026, 1, 18),
            'check_out': at(19, 4), 'punch_count': 1})

        sheet, = self._sheets(employee)

        self.assertEqual(
            {day: (self._row(sheet, date(2026, 1, day))['check_in'],
                   self._row(sheet, date(2026, 1, day))['check_out'],
                   self._row(sheet, date(2026, 1, day))['worked_minutes'])
             for day in (14, 15, 16, 17, 18, 19)},
            {14: ('22:00', '06:30', 510), 15: ('', '', 0), 16: ('00:30', '07:00', 390),
             17: ('', '', 0), 18: ('', '06:00', 0), 19: ('', '', 0)})
        self.assertEqual(sheet['totals']['work_days'], 2, "the 18th has its check-out only")
        self.assertEqual(sheet['totals']['worked_minutes'], 900)

        days = self.Day.search([('employee_id', '=', employee.id)])
        rows = self._xlsx_rows(days.with_user(
            self._user_in('hr.group_hr_user', 'rc_edge_night_hr')).action_export_xlsx())
        self.assertEqual([(row[0], row[4], row[5]) for row in rows[1:]],
                         [('2026/01/14', '22:00', '06:30'), ('2026/01/16', '00:30', '07:00'),
                          ('2026/01/18', '', '06:00')])

    # ------------------------------------------------------------------ who is printed

    def test_a_person_moved_to_another_branch_inside_the_period_keeps_every_day(self):
        employee = self._person("Edge Mover")
        self._worked(employee, date(2026, 1, 5))
        wizard = self.env['retail.employee.transfer.wizard'].create({
            'employee_id': employee.id, 'kind': 'transfer',
            'to_department_id': self.other_branch.id, 'date': date(2026, 1, 15),
            'reason': "Needed at the other branch"})
        wizard.action_confirm()
        self._worked(employee, date(2026, 1, 25), hours=7.0)
        self.assertEqual(employee.department_id, self.other_branch)

        action = self._wizard(department_ids=[(6, 0, self.other_branch.ids)]) \
            .action_print_detailed()
        self.assertEqual(action['context']['active_ids'], employee.ids)

        sheet, = self._sheets(employee)
        self.assertEqual(self._row(sheet, date(2026, 1, 5))['worked_minutes'], 480)
        self.assertEqual(self._row(sheet, date(2026, 1, 25))['worked_minutes'], 420)
        self.assertEqual(sheet['totals']['work_days'], 2)
        self.assertEqual(sheet['totals']['worked_minutes'], 900)

    def test_somebody_who_left_mid_period_is_printed_with_their_branch(self):
        """Left on the 10th and archived: January's sheet of the branch still needs their page,
        as the attendance report beside it counts them (its scope reads archived people)."""
        stayer = self._person("Edge A Stayer")
        leaver = self._person("Edge B Leaver")
        self._worked(stayer, date(2026, 1, 5))
        for day in range(1, 11):
            self._worked(leaver, date(2026, 1, day))
        leaver.sudo().write({'active': False})

        action = self._wizard(department_ids=[(6, 0, self.branch.ids)]).action_print_detailed()

        self.assertEqual(action['context']['active_ids'], (stayer | leaver).ids,
                         "the leaver's January is missing from the branch's print")

    def test_an_archived_person_chosen_by_name_prints_their_days(self):
        leaver = self._person("Edge Chosen Leaver")
        for day in range(1, 11):
            self._worked(leaver, date(2026, 1, day))
        leaver.sudo().write({'active': False})

        action = self._wizard(employee_ids=[(6, 0, leaver.ids)]).action_print_detailed()
        self.assertEqual(action['context']['active_ids'], leaver.ids)
        sheet, = self._sheets(leaver)
        self.assertEqual(sheet['totals']['work_days'], 10)
        self.assertEqual(sheet['totals']['worked_minutes'], 4800)

    def test_a_branch_prints_everybody_under_it_by_name(self):
        gamma = self._person("Edge Gamma", self.section)
        alpha = self._person("Edge Alpha", self.branch)
        beta = self._person("Edge Beta", self.management)
        self._person("Edge Outsider", self.other_branch)

        action = self._wizard(department_ids=[(6, 0, self.branch.ids)]).action_print_detailed()
        self.assertEqual(action['context']['active_ids'], (alpha | beta | gamma).ids)

        action = self._wizard(department_ids=[(6, 0, self.section.ids)]).action_print_detailed()
        self.assertEqual(action['context']['active_ids'], gamma.ids)

        sheets = self._sheets(alpha | beta | gamma)
        self.assertEqual([(s['branch'], s['management'], s['section']) for s in sheets], [
            ("Edge Branch", '', ''),
            ("Edge Branch", "Edge Management", ''),
            ("Edge Branch", "Edge Management", "Edge Section")])

    def test_a_department_with_nobody_in_it_is_refused(self):
        empty = self._department("Edge Empty Section", parent_id=self.management.id)
        with self.assertRaises(UserError):
            self._wizard(department_ids=[(6, 0, empty.ids)]).action_print_detailed()

    # ------------------------------------------------------------------ closed months

    def test_closed_and_open_month_days_print_alike(self):
        employee = self._person("Edge Closing")
        closed_day = self._day(employee, date(2026, 1, 15), state='deduction', late_minutes=50,
                               actual_check_in=at(15, 9, 50), actual_check_out=at(15, 17))
        self._day(employee, date(2026, 1, 25), state='deduction', late_minutes=50,
                  actual_check_in=at(25, 9, 50), actual_check_out=at(25, 17))
        close = self.env['retail.attendance.month.close'].create({
            'date_from': '2025-12-21', 'date_to': '2026-01-20', 'department_id': self.branch.id})
        close.sudo().write({'state': 'closed'})
        closed_day.write({'close_id': close.id})
        self.assertTrue(closed_day.is_closed)

        sheet, = self._sheets(employee, date(2026, 1, 10), date(2026, 1, 30))

        closed_row = self._row(sheet, date(2026, 1, 15))
        open_row = self._row(sheet, date(2026, 1, 25))
        for row in (closed_row, open_row):
            self.assertEqual((row['check_in'], row['check_out'], row['worked_minutes'],
                              row['late_minutes']), ('09:50', '17:00', 430, 50))
        self.assertEqual(sheet['totals']['late_minutes'], 100)
        self.assertEqual(sheet['totals']['worked_minutes'], 860)

    # ------------------------------------------------------------------ overtime

    def test_overtime_on_the_rest_day_and_on_a_normal_day_are_split(self):
        employee = self._person("Edge Overtime")
        self._worked(employee, date(2026, 1, 10), hours=9.5)
        self._attendance(employee, at(10, 9), at(10, 18, 30), retail_overtime_minutes=90,
                         retail_overtime_state='approved')
        self._worked(employee, date(2026, 1, 11), hours=2.0)
        self._attendance(employee, at(11, 9), at(11, 11), retail_overtime_minutes=125,
                         retail_overtime_rest_day=True,
                         retail_overtime_state='approved')
        # Refused: the minutes were still worked; the sheet says what was worked, not paid.
        self._worked(employee, date(2026, 1, 12), hours=11.0)
        self._attendance(employee, at(12, 9), at(12, 20), retail_overtime_minutes=180,
                         retail_overtime_state='refused')
        self._worked(employee, date(2026, 1, 13), hours=8.0)

        sheet, = self._sheets(employee)

        self.assertEqual([self._row(sheet, date(2026, 1, d))['overtime_minutes']
                          for d in (10, 11, 12, 13)], [90, 125, 180, 0])
        self.assertEqual([self._row(sheet, date(2026, 1, d))['overtime_rest_minutes']
                          for d in (10, 11, 12, 13)], [0, 125, 0, 0])
        totals = sheet['totals']
        self.assertEqual((totals['overtime_normal'], totals['overtime_rest'],
                          totals['overtime_total']), (270, 125, 395))
        html = self.env['ir.actions.report']._render_qweb_html(
            'ar_attendance.report_attendance_detailed', employee.ids,
            data={'date_from': '2026-01-01', 'date_to': '2026-01-31'})[0].decode()
        self.assertIn('06:35', html, "395 minutes as a clock")

    # ------------------------------------------------------------------ the clock

    def test_minutes_are_written_as_hours_and_minutes(self):
        self.assertEqual([hhmm(m) for m in (0, None, 59, 60, 61, 1439, 1440, 1501, 6005)],
                         ['00:00', '00:00', '00:59', '01:00', '01:01', '23:59', '24:00', '25:01',
                          '100:05'])
        self.assertEqual(hhmm(59.6), '01:00', "a fraction rounds into the next hour")
        self.assertEqual(hhmm(0.4), '00:00')

    def test_worked_hours_floor_each_time_and_total_past_a_day(self):
        employee = self._person("Edge Rounding")
        self._day(employee, date(2026, 1, 5), actual_check_in=at(5, 9),
                  actual_check_out=at(5, 16, 59).replace(second=59))
        self._day(employee, date(2026, 1, 6), actual_check_in=at(6, 9),
                  actual_check_out=at(6, 16, 59))
        self._day(employee, date(2026, 1, 7), actual_check_in=at(7, 9),
                  actual_check_out=at(7, 9).replace(second=29))
        self._day(employee, date(2026, 1, 8), actual_check_in=at(8, 9),
                  actual_check_out=at(8, 17, 59).replace(second=36))

        sheet, = self._sheets(employee)

        self.assertEqual([self._row(sheet, date(2026, 1, d))['worked_minutes']
                          for d in (5, 6, 7, 8)], [479, 479, 0, 539],
                         "each time floored to the minute, then subtracted")
        self.assertEqual(sheet['totals']['worked_minutes'], 1497)
        self.assertEqual(sheet['totals']['work_days'], 4)
        html = self.env['ir.actions.report']._render_qweb_html(
            'ar_attendance.report_attendance_detailed', employee.ids,
            data={'date_from': '2026-01-01', 'date_to': '2026-01-31'})[0].decode()
        self.assertIn('24:57', html, "the footer's 1497 minutes")

    # ------------------------------------------------------------------ the Excel export

    def test_the_export_has_hr_s_columns_and_the_pdf_s_figures(self):
        anna = self._person("Edge Anna")
        omar = self._person("Edge Omar")
        self._worked(anna, date(2026, 1, 3))
        self._day(anna, date(2026, 1, 4), state='deduction', late_minutes=70,
                  actual_check_in=at(4, 10, 10), actual_check_out=at(4, 17))
        self._attendance(anna, at(4, 10, 10), at(4, 17), retail_manually_confirmed=True)
        self._day(anna, date(2026, 1, 5), state='permission', permission_used=True,
                  early_leave_minutes=65, motammem_minutes=65, actual_check_in=at(5, 9),
                  actual_check_out=at(5, 15, 55))
        self._day(anna, date(2026, 1, 6), state='absent', deduction_days=1.5)
        self._day(anna, date(2026, 1, 7), state='leave')
        self._day(anna, date(2026, 1, 8), state='mission')
        self._worked(anna, date(2026, 1, 9), hours=10.0)
        self._attendance(anna, at(9, 9), at(9, 19), retail_overtime_minutes=120)
        self._worked(omar, date(2026, 1, 3), hours=7.0)
        days = self.Day.search([('employee_id', 'in', (anna | omar).ids)])

        rows = self._xlsx_rows(days.with_user(
            self._user_in('hr.group_hr_user', 'rc_edge_export_hr')).action_export_xlsx())

        self.assertEqual(rows[0], ["التاريخ", "الوردية", "الكود", "الاسم", "حضور", "انصراف",
                                   "تأخير", "إضافي", "متمم", "إذن", "مأمورية", "إجازة", "غياب",
                                   "يدوي", "ساعات العمل"])
        self.assertEqual([(row[0], row[3]) for row in rows[1:]], [
            ('2026/01/03', "Edge Anna"), ('2026/01/03', "Edge Omar"), ('2026/01/04', "Edge Anna"),
            ('2026/01/05', "Edge Anna"), ('2026/01/06', "Edge Anna"), ('2026/01/07', "Edge Anna"),
            ('2026/01/08', "Edge Anna"), ('2026/01/09', "Edge Anna")])
        self.assertEqual(rows[3], ['2026/01/04', 'Edge 09-17', anna.employee_code or '',
                                   "Edge Anna", '10:10', '17:00', '01:10', '00:00', '00:00', '',
                                   '', '', '', "✓", '06:50'])
        self.assertEqual(rows[4][8:10], ['01:05', "✓"])
        self.assertEqual(rows[8][7], '02:00')

        sheets = {s['name']: s for s in self._sheets(anna | omar)}
        mark = lambda flag: "✓" if flag else ""
        for row in rows[1:]:
            pdf = self._row(sheets[row[3]], datetime.strptime(row[0], '%Y/%m/%d').date())
            self.assertEqual(row, [
                pdf['date_text'], pdf['shift'], sheets[row[3]]['code'], sheets[row[3]]['name'],
                pdf['check_in'], pdf['check_out'], hhmm(pdf['late_minutes']),
                hhmm(pdf['overtime_minutes']), hhmm(pdf['motammem_minutes']),
                mark(pdf['permission']), mark(pdf['mission']), mark(pdf['leave']),
                mark(pdf['absent']), mark(pdf['manual']), hhmm(pdf['worked_minutes'])],
                "the Excel row of %s %s" % (row[0], row[3]))

    def test_exporting_nothing_is_refused(self):
        hr = self._user_in('hr.group_hr_user', 'rc_edge_export_none')
        with self.assertRaises(UserError):
            self.env['retail.attendance.day'].with_user(hr).action_export_xlsx()

    # ------------------------------------------------------------------ who may read it

    # Every call starts on a cold cache: the fixtures were built as the superuser, and a field
    # already in the cache is served to any user without its record rule being checked.

    def _locked_out_of_the_data(self, user, employee):
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            self._sheets(employee, user=user)
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            self.env[REPORT].with_user(user)._get_report_values(
                employee.ids, data={'date_from': '2026-01-01', 'date_to': '2026-01-31'})

    def _locked_out_of_the_pdf(self, user, employee):
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            self.env['ir.actions.report'].with_user(user)._render_qweb_html(
                'ar_attendance.report_attendance_detailed', employee.ids,
                data={'date_from': '2026-01-01', 'date_to': '2026-01-31'})

    def _locked_out_of_the_wizard(self, user, employee):
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            self._wizard(user=user, employee_ids=[(6, 0, employee.ids)]).action_print_detailed()

    def _locked_out_of_the_export(self, user, employee):
        days = self.Day.search([('employee_id', '=', employee.id)])
        self.assertTrue(days)
        attachments = self.env['ir.attachment'].sudo().search_count([])
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            days.with_user(user).action_export_xlsx()
        self.assertEqual(self.env['ir.attachment'].sudo().search_count([]), attachments,
                         "no file was left behind")

    def _guarded(self):
        employee = self._person("Edge Guarded")
        self._worked(employee, date(2026, 1, 5))
        return employee

    def test_a_plain_internal_user_gets_nothing(self):
        employee = self._guarded()
        plain = self.env['res.users'].create({
            'name': 'rc_edge_plain', 'login': 'rc_edge_plain',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id])]})
        self._locked_out_of_the_data(plain, employee)
        self._locked_out_of_the_pdf(plain, employee)
        self._locked_out_of_the_wizard(plain, employee)
        self._locked_out_of_the_export(plain, employee)

    def test_hr_of_another_company_gets_nothing_from_the_data_method(self):
        employee = self._guarded()
        self._locked_out_of_the_data(self._other_company_hr(), employee)

    def test_hr_of_another_company_gets_no_pdf(self):
        employee = self._guarded()
        self._locked_out_of_the_pdf(self._other_company_hr(), employee)

    def test_hr_of_another_company_gets_nothing_from_the_wizard(self):
        employee = self._guarded()
        self._locked_out_of_the_wizard(self._other_company_hr(), employee)

    def test_hr_of_another_company_gets_no_export(self):
        employee = self._guarded()
        self._locked_out_of_the_export(self._other_company_hr(), employee)

    def test_hr_of_another_company_prints_nobody_from_a_branch_it_cannot_see(self):
        self._person("Edge Foreign Branch")
        with self.assertRaises(UserError):
            self._wizard(user=self._other_company_hr(),
                         department_ids=[(6, 0, self.branch.ids)]).action_print_detailed()
