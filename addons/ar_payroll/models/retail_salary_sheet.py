"""The payroll sheet, as HR's own Excel template has it.

Arabic only and written straight, not through the translation files: it is HR's Arabic template,
and an English sheet would be nobody's.

One row per payslip, the columns in the template's order, right to left. The figures are the
payslip's own -- what was or will be paid -- never the template's formulas worked again, so the
sheet and the payslip cannot disagree. Where the system deducts something the template had no
column for, it was given one: forgotten punches, unpaid leave and its reason,
and social insurance for the insured. Every row is checked: its earnings less its deductions are
its net, or the row says so.
"""
import base64
import io
import re
from collections import OrderedDict
from datetime import timedelta

import xlsxwriter
from xlsxwriter.utility import xl_rowcol_to_cell

from odoo import _, fields, models
from odoo.exceptions import UserError

from .retail_salary_charge import DISCIPLINARY_REASON_TYPES

PENALTY_LAW = "حد أجر ٥ أيام في الشهر — المادتان ١٤٠ و١٤٣ من قانون العمل ١٤ لسنة ٢٠٢٥"

# (key, Arabic header, kind). kind: 'text', 'date', 'days', 'signed_days', 'money'. The template's
# own headers, word for word, so HR reads the sheet they already know. Beside the unpaid leave's own
# days, what the month's length makes of them: +2 for one unpaid day in a 28-day month, -1 for two
# in a 31-day month.
COLUMNS = [
    ('file_number', "رقم وظيفي\nCode", 'text'),
    ('code', "الكود الجديد", 'text'),
    ('name', "إسم الموظف\nEmployees Name", 'text'),
    ('branch', "الإدارة / الفرع\nDept. / Store", 'text'),
    ('section', "القسم\nSection", 'text'),
    ('job', "الوظيفه\nPosition", 'text'),
    ('service', "موقف الخدمة", 'text'),
    ('hire_date', "تاريخ التعيين\nHiring Date", 'date'),
    ('wage', "الراتب الأساسي", 'money'),
    ('transport_monthly', "بدل انتقال", 'money'),
    ('total_wage', "الراتب الإجمالي", 'money'),
    ('days', "ايام العمل الفعلية", 'days'),
    ('basic', "الأساسي", 'money'),
    ('transport', "بدل الأنتقال", 'money'),
    ('ot_hours', "ساعات إضافي", 'days'),
    ('ot', "قيمة ساعات الأضافي", 'money'),
    ('other_earnings', "إستحقاقات أخري", 'money'),
    ('bonus', "مكافأة", 'money'),
    ('incentive', "حوافز", 'money'),
    ('earnings', "إجمالي الإستحقاقات", 'money'),
    ('sick_days', "أيام مرضي", 'days'),
    ('sick', "قيمة أيام المرضي", 'money'),
    ('penalty_days', "أيام جزاءات", 'days'),
    ('penalty', "قيمة الجزاءات", 'money'),
    ('absence_days', "أيام غياب", 'days'),
    ('absence', "قيمة أيام الغياب", 'money'),
    ('unexcused_days', "جزاء ايام الغياب بدون اذن", 'days'),
    ('unexcused', "قيمة جزاء الغياب بدون اذن", 'money'),
    ('late_days', "تأخير", 'days'),
    ('late', "القيمة", 'money'),
    ('motammem_minutes', "وقت متمم (دقيقة)", 'days'),
    ('motammem', "قيمة الوقت المتمم", 'money'),
    ('missing_days', "نسيان البصمة", 'days'),
    ('missing', "قيمة نسيان البصمة", 'money'),
    # (change 17): HR's deduction on a day is no penalty, so its own column.
    ('manual_day_days', "أيام خصم يدوي", 'days'),
    ('manual_day', "خصم يدوي", 'money'),
    ('relief', "المُعفى من الخصومات", 'money'),
    ('unpaid_days', "إجازة بدون أجر", 'days'),
    ('unpaid_month_diff', "فرق أيام الشهر", 'signed_days'),
    ('unpaid', "قيمة الإجازة بدون أجر", 'money'),
    ('unpaid_reason', "سبب الإجازة بدون أجر", 'text'),
    ('advance', "سلفة", 'money'),
    ('standing_advance', "سلفة مستديمة", 'money'),
    ('charges', "خصم", 'money'),
    ('other_deductions', "إستقطاعات أخري", 'money'),
    ('insurance', "التأمينات (١١٪)", 'money'),
    ('deductions', "إجمالي الأستقطاعات", 'money'),
    ('net', "صافي الراتب", 'money'),
    # A correction of this payslip recorded before it was paid is paid with it: beside the net, not
    # inside it, since the payslip itself is not recomputed.
    ('corrections_with', 'تسويات تُصرف معها', 'money'),
    ('to_pay', "إجمالي الصرف", 'money'),
    ('payment', "طريقة الصرف", 'text'),
    # What was changed by hand, written out and coloured: who took a deduction off or lowered an
    # overtime day, and why.
    ('waived', 'خصم أُلغي', 'text'),
    ('ot_changed', 'إضافي معدّل', 'text'),
    ('notes', "ملاحظات", 'text'),
    ('status', "الحالة", 'text'),
]
EARNINGS = ('basic', 'transport', 'ot', 'other_earnings', 'bonus', 'incentive')
DEDUCTIONS = ('sick', 'penalty', 'absence', 'unexcused', 'late', 'motammem', 'missing',
              'manual_day', 'unpaid',
              'advance', 'standing_advance', 'charges', 'other_deductions', 'insurance')
# HR's template also had a grants fund column; the company has none, so it is gone.

# The workbook's layout. A branch tab: title, subtitle, the groups' band, the headings, the note
# under them, then the rows. The totals tab: title, subtitle, the four figures, band, headings.
BAND_ROW, HEADER_ROW, FIRST_ROW = 2, 3, 5
TOTALS_BAND_ROW, TOTALS_HEADER_ROW = 6, 7
TOTALS_TAB = "الإجمالي"
NO_BRANCH = "بدون فرع"
SUMMED = ('money', 'days', 'signed_days')
WIDE = {'name': 28, 'branch': 18, 'section': 18, 'job': 18, 'payment': 18,
        'unpaid_reason': 26, 'notes': 34, 'net': 15, 'waived': 40, 'ot_changed': 40}
TAB_COLORS = ('#1F4E78', '#548235', '#C55A11', '#7030A0', '#BF8F00', '#2E75B6', '#C00000',
              '#375623', '#806000', '#203864', '#843C0C')
GROUP_LABELS = {'who': "بيانات الموظف", 'earn': "الاستحقاقات", 'deduct': "الاستقطاعات",
                'net': "الصافي", 'other': "الصرف والملاحظات", 'settle': "التصفية"}
# Dark for the band over the group, light for its headings.
GROUP_COLORS = {'who': ('#44546A', '#D6DCE4'), 'earn': ('#548235', '#E2EFDA'),
                'deduct': ('#C00000', '#FCE4D6'), 'net': ('#1F4E78', '#BDD7EE'),
                'other': ('#595959', '#EDEDED'), 'settle': ('#7030A0', '#E4DFEC')}
_KEYS = [key for key, _label, _kind in COLUMNS]


def _span(first, last):
    return _KEYS[_KEYS.index(first):_KEYS.index(last) + 1]


_GROUP_OF = dict(
    [(key, 'who') for key in _span('file_number', 'hire_date')]
    + [(key, 'earn') for key in _span('wage', 'earnings')]
    + [(key, 'deduct') for key in _span('sick_days', 'deductions')]
    + [(key, 'net') for key in _span('net', 'to_pay')])


def _column_group(key):
    return _GROUP_OF.get(key, 'other')


class SheetLayout:
    """What a workbook built by the payroll sheet's writer lays out: its columns, the group
    each column sits under, the column that is its net, and the words on its tabs. The payroll
    sheet is one; the final settlements sheet is
    the payroll sheet's columns for the final month followed by the settlement's own."""

    def __init__(self, columns, branch_title, totals_title, unit, figures, net_key='net',
                 groups=None):
        self.columns = columns
        self.branch_title = branch_title
        self.totals_title = totals_title
        self.unit = unit
        # (label, the row key it adds up -- None counts the rows --, 'count'/'money'/'net')
        self.figures = figures
        self.net_key = net_key
        self.groups = groups or {}

    def group(self, key):
        return self.groups.get(key) or _column_group(key)


PAYROLL_LAYOUT = SheetLayout(
    COLUMNS, 'كشف رواتب %s', 'كشف الرواتب — الإجمالي العام', "قسيمة",
    [("عدد الموظفين", None, 'count'), ("إجمالي الاستحقاقات", 'earnings', 'money'),
     ("إجمالي الاستقطاعات", 'deductions', 'money'), ('صافي الرواتب', 'net', 'net')])

# The final month's payslip in the payroll sheet's own columns, then what the settlement adds and
# takes, and what it pays.
_SETTLEMENT_OWN = [
    ('leave_days', "أيام رصيد الإجازات", 'days'),
    ('leave_cash', "بدل رصيد الإجازات", 'money'),
    ('gratuity', "مكافأة نهاية الخدمة", 'money'),
    ('other_additions', "إضافات أخرى", 'money'),
    ('payroll_corrections', "تسويات", 'money'),
    ('advance_recovered', "السلفة الباقية", 'money'),
    ('deductions_recovered', "خصومات مسجلة", 'money'),
    ('other_settlement_deductions', "استقطاعات أخرى", 'money'),
    ('total_payable', "صافي التصفية", 'money'),
    ('last_day', "آخر يوم عمل", 'date'),
    ('pay_date', "يوم الصرف", 'date'),
]
SETTLEMENT_LAYOUT = SheetLayout(
    [(key, "صافي الشهر الأخير" if key == 'net' else label, kind)
     for key, label, kind in COLUMNS
     if _column_group(key) != 'other' and key not in ('corrections_with', 'to_pay')]
    + _SETTLEMENT_OWN
    + [('payment', "طريقة الصرف", 'text'), ('notes', "ملاحظات", 'text'),
       ('status', "الحالة", 'text')],
    "تصفيات %s", "التصفيات — الإجمالي العام", "تصفية",
    [('عدد المغادرين', None, 'count'), ("صافي الشهور الأخيرة", 'net', 'money'),
     ("بدل رصيد الإجازات", 'leave_cash', 'money'), ("صافي التصفيات", 'total_payable', 'net')],
    net_key='total_payable',
    groups=dict([(key, 'settle') for key, _label, _kind in _SETTLEMENT_OWN]
                + [('total_payable', 'net')]))


def _tab_names(branches):
    """{branch: its tab's name}: what Excel allows in a tab name (31 characters, none of
    []:*?/\\), never the totals tab's, never twice."""
    taken = {TOTALS_TAB}
    names = {}
    for branch in branches:
        base = re.sub(r"[\[\]:*?/\\]", "", branch or NO_BRANCH).strip().strip("'")[:31] \
            or NO_BRANCH
        name, n = base, 2
        while name.casefold() in {t.casefold() for t in taken}:
            suffix = " (%s)" % n
            name, n = base[:31 - len(suffix)] + suffix, n + 1
        taken.add(name)
        names[branch] = name
    return names


class _SheetStyle:
    """The workbook's formats, made once: Arial throughout, a thin grey grid, every other row
    shaded, the net in blue, the totals white on navy."""

    def __init__(self, book, draft=False):
        self.draft = draft

        def make(**props):
            return book.add_format(dict({'font_name': 'Arial', 'font_size': 10,
                                         'valign': 'vcenter'}, **props))
        grid = {'border': 1, 'border_color': '#BFBFBF'}
        # A zero is a dash, as an accountant's sheet has it.
        money = '#,##0.00;[Red]-#,##0.00;"-"'
        numbers = {'text': {}, 'date': {'num_format': 'dd/mm/yyyy', 'align': 'center'},
                   'days': {'num_format': '0.##;-0.##;"-"', 'align': 'center'},
                   'signed_days': {'num_format': '+0.##;-0.##;"-"', 'align': 'center'},
                   'money': {'num_format': money}}
        shades = ('#FFFFFF', '#F3F6FA')
        navy = '#1F3864'
        # A draft's title is red, not navy: a sheet passed on by hand must not read as final.
        self.title = make(bold=True, font_size=16, font_color='#FFFFFF',
                          bg_color='#C00000' if draft else navy, align='center')
        self.subtitle = make(font_color=navy, bg_color='#D9E1F2', align='center')
        self.band = {group: make(bold=True, font_color='#FFFFFF', bg_color=dark, align='center',
                                 **grid)
                     for group, (dark, _light) in GROUP_COLORS.items()}
        self.head = {group: make(bold=True, bg_color=light, text_wrap=True, align='center',
                                 **grid)
                     for group, (_dark, light) in GROUP_COLORS.items()}
        self.note = make(italic=True, font_size=8, text_wrap=True, align='center',
                         valign='top', font_color='#595959', **grid)
        self.cell = {kind: [make(bg_color=shade, **dict(grid, **props)) for shade in shades]
                     for kind, props in numbers.items()}
        self.net = [make(bold=True, num_format=money, font_color=navy, bg_color=shade, **grid)
                    for shade in ('#DDEBF7', '#D2E3F3')]
        self.link = [make(font_color='#0563C1', underline=1, bold=True, bg_color=shade, **grid)
                     for shade in shades]
        self.warn = make(bold=True, num_format=money, bg_color='#F8CBAD', **grid)
        # What was changed by hand, coloured: a deduction taken off in blue, overtime lowered in
        # amber.
        self.changed = {key: make(bg_color=colour, text_wrap=True, valign='top', **grid)
                        for key, colour in (('waived', '#DDEBF7'), ('ot_changed', '#FFF2CC'))}
        total = dict(bold=True, font_color='#FFFFFF', bg_color=navy, border=1,
                     border_color='#FFFFFF')
        self.total_text = make(**total)
        self.total = {kind: make(**dict(total, **numbers[kind])) for kind in SUMMED}
        self.figure_label = make(bold=True, font_color='#595959', bg_color='#F2F2F2',
                                 align='center', top=2, top_color=navy)
        self.figure_count = make(bold=True, font_size=18, font_color=navy, bg_color='#F2F2F2',
                                 align='center', num_format='#,##0')
        self.figure_money = make(bold=True, font_size=16, font_color=navy, bg_color='#F2F2F2',
                                 align='center', num_format='#,##0.00')
        self.figure_net = make(bold=True, font_size=18, font_color='#FFFFFF', bg_color='#1F4E78',
                               align='center', num_format='#,##0.00')


class RetailSalarySheet(models.TransientModel):
    _inherit = 'retail.salary.charge.report'

    def _salary_sheet_payslips(self):
        """The month's payslips: confirmed, and the ones still on their way, marked as drafts.

        Not those of somebody who left inside the payslip's month: the End-of-Service Settlement
        pays them, final month and all, and the sheet is the month's payroll."""
        self.ensure_one()
        slips = self.env['hr.payslip'].sudo().search(
            self._payslip_domain(states=('draft', 'verify', 'done')), order='id')
        return slips - slips._retail_paid_by_settlement()

    def _salary_sheet_batch(self, slips):
        """What the rows ask the database for, asked once for all the payslips, then handed to
        each row: one query per kind, not one per row."""
        slips = slips.sudo()
        days = slips._retail_attendance_days_by_slip()
        unpaid_type = self.env.ref('ar_leave.leave_type_unpaid', raise_if_not_found=False)
        leaves = self.env['hr.leave'].sudo().search([
            ('employee_id', 'in', slips.employee_id.ids), ('holiday_status_id', '=', unpaid_type.id),
            ('state', '=', 'validate'),
            ('request_date_from', '<=', max(slips.mapped('date_to'))),
            ('request_date_to', '>=', min(slips.mapped('date_from'))),
        ]) if unpaid_type and slips else self.env['hr.leave']
        repayments = self.env['retail.advance.repayment'].sudo().search(
            [('payslip_id', 'in', slips.filtered(lambda s: s.state == 'done').ids)])
        waivers = slips._retail_manual_waivers()
        overtime = slips._retail_manual_overtime()
        corrections = self.env['retail.payroll.correction'].sudo().search([
            ('corrected_payslip_id', 'in', slips.filtered(lambda s: s.state == 'done').ids),
            ('state', '=', 'approved'), ('adjustment_id', '=', False),
            ('final_settlement_id', '=', False)])
        batch = {}
        for slip in slips:
            employee, first, last = slip.employee_id, slip.date_from, slip.date_to
            batch[slip.id] = {
                'days': days[slip.id],
                'unpaid': leaves.filtered(lambda leave: leave.employee_id == employee
                                          and leave.request_date_from <= last
                                          and leave.request_date_to >= first),
                'repayments': repayments.filtered(lambda r: r.payslip_id == slip),
                'waivers': waivers.filtered(lambda w: w.employee_id == employee
                                            and first <= w.date <= last),
                'overtime': overtime.filtered(
                    lambda a: a.retail_payslip_id == slip
                    or (a.employee_id == employee and first <= a.retail_shift_day <= last)),
                # Paid with this payslip: waiting with it, or paid by its final approval.
                'corrections_with': corrections.filtered(
                    lambda c: c.corrected_payslip_id == slip
                    and (c.paid_with_payslip_id == slip or c._retail_rides_corrected())),
            }
        return batch

    def _salary_sheet_row(self, slip, batch=None):
        slip = slip.sudo()
        if batch is None:
            batch = self._salary_sheet_batch(slip)[slip.id]
        employee = slip.employee_id
        lines = {}
        for line in slip.line_ids:
            lines[line.code] = lines.get(line.code, 0.0) + line.total
        rate = slip.retail_daily_rate or 0.0
        standing = min(self._salary_sheet_standing_advance(slip, batch['repayments']),
                       -lines.get('ADV', 0.0))
        days = batch['days']
        absent = days.filtered(lambda d: d.state == 'absent')
        unexcused = absent.filtered(lambda d: d._retail_absence_unexcused())
        unexcused_value = round(sum(unexcused.mapped('deduction_days')) * rate, 2)
        absence_total = -lines.get('ABS', 0.0)

        charges = slip.retail_charge_ids
        disciplinary = sum(c.amount for c in charges
                           if c.reason_type in DISCIPLINARY_REASON_TYPES)
        penalty = round(disciplinary, 2)
        # What the five-day cap and the net floor gave back, its own column: taken off the penalties
        # alone it drove that column below zero for a month whose relief came out of lateness or
        # forgotten punches.
        relief = round(lines.get('CAP', 0.0), 2)
        other_charges = round(sum(c.amount for c in charges
                                  if c.reason_type not in DISCIPLINARY_REASON_TYPES), 2)

        fixed_transport = slip.retail_transport_allowance_amount or 0.0
        unpaid_leaves = batch['unpaid']
        reasons = dict(unpaid_leaves._fields['retail_unpaid_reason']._description_selection(
            self.env)) if unpaid_leaves else {}
        unpaid_reason = "، ".join(filter(None, (
            (reasons.get(leave.retail_unpaid_reason, '')
             + (": " + leave.retail_unpaid_details if leave.retail_unpaid_details else ''))
            for leave in unpaid_leaves)))

        wage = round(rate * 30, 2)
        transport_monthly = slip.retail_transport_monthly or 0.0
        departed = employee.departure_date and employee.departure_date <= slip.date_to
        # The branch the month ended in; a transfer inside it is spelled out in the notes.
        department = employee._retail_filed_department_on(slip.date_to)
        row = {
            'file_number': employee.retail_legacy_job_number or '',
            'code': employee.employee_code or '',
            'name': employee.name,
            'branch': self._branch_of(department).name or '',
            'section': department.name or '',
            'job': employee.job_id.name or employee.job_title or '',
            'service': "خارج الخدمة" if departed or not employee.active else "داخل الخدمة",
            'hire_date': employee.hire_date,
            'wage': wage,
            'transport_monthly': transport_monthly,
            'total_wage': round(wage + transport_monthly, 2),
            'days': slip.retail_paid_working_days,
            'basic': lines.get('BASIC', 0.0),
            'transport': round(fixed_transport, 2),
            'ot_hours': slip.retail_overtime_hours,
            'ot': lines.get('OT', 0.0),
            'other_earnings': round(lines.get('TRANSPORT', 0.0) - fixed_transport
                                    + lines.get('ADJ_ADD', 0.0)
                                    + lines.get('LEAVE_CASH', 0.0)
                                    + lines.get('HOLIDAY_CASH', 0.0), 2),
            'bonus': lines.get('BONUS', 0.0),
            'incentive': lines.get('INCENTIVE', 0.0),
            'earnings': lines.get('GROSS', 0.0),
            'sick_days': slip.retail_sick_leave_days,
            'sick': -lines.get('SICK', 0.0),
            'penalty_days': round(disciplinary / rate, 2) if rate else 0.0,
            'penalty': penalty,
            'relief': relief,
            'absence_days': len(absent - unexcused),
            'absence': round(absence_total - unexcused_value, 2),
            'unexcused_days': len(unexcused),
            'unexcused': unexcused_value,
            'late_days': slip.retail_lateness_days,
            'late': -lines.get('LATE', 0.0),
            'motammem_minutes': slip.retail_motammem_minutes,
            'motammem': -lines.get('MOTAMMEM', 0.0),
            'missing_days': slip.retail_missing_punch_days,
            'missing': -lines.get('MISSP', 0.0),
            # A payslip confirmed before the line existed carried these days on LATE.
            'manual_day_days': slip.retail_manual_day_days if 'MANUAL' in lines else 0.0,
            'manual_day': -lines.get('MANUAL', 0.0),
            'unpaid_days': slip.retail_unpaid_leave_days,
            'unpaid_month_diff': slip.retail_unpaid_month_days_difference,
            'unpaid': -lines.get('UNPAID', 0.0),
            'unpaid_reason': unpaid_reason,
            'advance': round(-lines.get('ADV', 0.0) - standing, 2),
            'standing_advance': standing,
            'charges': other_charges,
            'other_deductions': -lines.get('ADJ_DED', 0.0),
            'insurance': -lines.get('SIEE', 0.0),
            'net': lines.get('NET', 0.0),
            'corrections_with': round(sum(batch['corrections_with'].mapped('signed_amount')), 2),
            'payment': slip._retail_payment_label(),
            'waived': self._salary_sheet_waived(slip, batch['waivers']),
            'ot_changed': self._salary_sheet_overtime_changed(slip, batch['overtime']),
            'notes': " — ".join(filter(None, (self._salary_sheet_transfer_note(slip),
                                              self._salary_sheet_corrections_note(
                                                  slip, batch['corrections_with']),
                                              self._salary_sheet_manual_carry_note(slip),
                                              slip.retail_sheet_note,
                                              slip.retail_gm_approval_note))),
            # A draft never computed has its contract's wage and nothing else: earnings, deductions
            # and net all 0.00 beside a full wage, which the tester took for a sheet that does not
            # add up. It says why instead.
            'status': "معتمدة" if slip.state == 'done'
            else "بانتظار المدير العام" if slip.retail_gm_state == 'pending'
            else 'مسودة — لم تُحسب بعد' if not slip.line_ids
            else "مسودة",
            'draft': slip.state != 'done',
        }
        row['deductions'] = round(sum(row[key] for key in DEDUCTIONS) - row['relief'], 2)
        row['mismatch'] = round(row['earnings'] - row['deductions'] - row['net'], 2) != 0
        row['to_pay'] = round(row['net'] + row['corrections_with'], 2)
        return row

    def _salary_sheet_waived(self, slip, waivers=None):
        """Each deduction taken off the payslip: the day, what it was, the days, who and why."""
        kinds = {'missing_punch': "نسيان بصمة", 'absence': "غياب"}
        lines = []
        for waiver in slip._retail_manual_waivers() if waivers is None else waivers:
            day = waiver.day_id
            kind = kinds.get(waiver.kind, '')
            if waiver.kind == 'lateness':
                kind = {'both': 'تأخير وانصراف مبكر', 'early': 'انصراف مبكر'}.get(
                    day._retail_ladder_sides(), "تأخير")
            text = '%s %s %g يوم — أزاله %s: %s' % (
                waiver.date.strftime('%d/%m'), kind,
                waiver.days_waived or 0.0, waiver.waived_by.name or '', waiver.reason or '')
            if waiver.state == 'refused':
                text += ' (عاد للراتب)'
            lines.append(text)
        return "\n".join(lines)

    def _salary_sheet_overtime_changed(self, slip, overtime=None):
        """Each overtime day lowered: the day, the hours before and after, who and why."""
        hours = slip._retail_hours
        if overtime is None:
            overtime = slip._retail_manual_overtime()
        return "\n".join(
            '%s من %s إلى %s — %s: %s' % (
                attendance.retail_shift_day.strftime('%d/%m'),
                hours(attendance.retail_overtime_calculated_hours),
                hours(attendance.retail_overtime_hours),
                attendance.retail_overtime_adjusted_by.name or '',
                attendance.retail_overtime_adjustment_reason or '')
            for attendance in overtime)

    def _salary_sheet_standing_advance(self, slip, repayments=None):
        """The part of the month's advance line that is an instalment of a loan spread over
        several months. An advance taken
        back in one month stays in the "سلفة" column. A confirmed payslip reads what it actually
        took; an open one what it would take."""
        if slip.state == 'done':
            if repayments is None:
                repayments = self.env['retail.advance.repayment'].sudo().search(
                    [('payslip_id', '=', slip.id)])
            return round(sum(r.amount for r in repayments
                             if r.advance_id.installment_count > 1), 2)
        return round(sum(advance._retail_installment_due(slip.date_to)
                         for advance in slip.retail_advance_ids.sudo()
                         if advance.installment_count > 1), 2)

    def _salary_sheet_corrections_note(self, slip, corrections_with=None):
        """The corrections this payslip pays or takes back, by reference, so the sheet matches the
        corrections report line for line. Those carried as its
        adjustments are in the other earnings and other deductions columns; those paid with it, in
        their own column beside the net."""
        carried = slip.sudo().retail_correction_ids.filtered(lambda c: c.state == 'approved')
        corrections = (carried | (corrections_with or carried.browse())).sorted('id')
        return "، ".join(
            "تسوية %s عن %s: %s%s" % (
                correction.name, correction.corrected_month.strftime('%m/%Y'),
                '+' if correction.direction == 'to_employee' else '-',
                format(correction.amount, ',.2f'))
            for correction in corrections)

    @staticmethod
    def _salary_sheet_manual_carry_note(slip):
        """The manual deduction the month could not cover, carried to the next payslip, and what
        this one brought from the last (change 17: the net never goes below zero)."""
        notes = []
        if slip.retail_manual_day_brought:
            notes.append('خصم يدوي مُرحّل من الشهر الماضي %s'
                         % format(slip.retail_manual_day_brought, ',.2f'))
        if slip.retail_manual_day_carried:
            notes.append('خصم يدوي مُرحّل للشهر التالي %s'
                         % format(slip.retail_manual_day_carried, ',.2f'))
        return " — ".join(notes)

    def _salary_sheet_transfer_note(self, slip):
        """The transfer inside the month, and where its days are filed. A transfer takes its
        whole month to the new branch, so the note usually says just that; the
        days are counted per branch only when the month was already closed on one side when the
        transfer was recorded (filed_from, ar_hr)."""
        employee = slip.employee_id.sudo()
        transfers = employee.retail_transfer_ids.filtered(
            lambda t: t.applied and t.kind == 'transfer'
            and slip.date_from < t.date <= slip.date_to)
        if not transfers:
            return ''
        transfers = transfers.sorted(lambda t: (t.filed_from or t.date, t.date, t.id))
        first, last = slip._retail_employed_span()
        # [(days, branch)] in the order they were filed, the empty stretches left out.
        stretches, start = [], first
        for transfer in transfers:
            cut = min(max(transfer.filed_from or transfer.date, first), last + timedelta(days=1))
            stretches.append(((cut - start).days, transfer.from_department_id))
            start = max(start, cut)
        stretches.append(((last - start).days + 1, transfers[-1].to_department_id))
        stretches = [(days, branch) for days, branch in stretches if days > 0]
        if len(stretches) <= 1:
            whole = stretches[0][1] if stretches else transfers[-1].to_department_id
            return "نُقل من %s إلى %s يوم %s، والشهر كله في %s" % (
                self._branch_of(transfers[0].from_department_id).name,
                self._branch_of(transfers[-1].to_department_id).name,
                transfers[-1].date.strftime('%d/%m/%Y'), self._branch_of(whole).name)
        return "نُقل في الشهر: " + "، ".join(
            "%s يوم في %s" % (days, self._branch_of(branch).name) for days, branch in stretches)

    def _salary_sheet_rows(self):
        self.ensure_one()
        if not self._may_read_pay():
            raise UserError(_("The payroll sheet is for HR, Finance and the General Manager."))
        slips = self._salary_sheet_payslips()
        batch = self._salary_sheet_batch(slips)
        rows = [self._salary_sheet_row(slip, batch[slip.id]) for slip in slips]
        branches = OrderedDict()
        for row in sorted(rows, key=lambda r: (r['branch'], r['name'])):
            branches.setdefault(row['branch'], []).append(row)
        return branches

    def _salary_sheet_xlsx(self, branches=None, layout=None):
        """A tab per branch and a first tab with every branch's totals, each branch a link to
        its own tab.

        The rows are the payslips' figures, as before. The totals are SUM formulas that carry
        their value too, so a reader that does not calculate still shows the right number, and
        the totals tab reads each branch tab's own total row.

        While any payslip is unconfirmed every title says «مسودة» on red."""
        self.ensure_one()
        layout = layout or PAYROLL_LAYOUT
        if branches is None:
            branches = self._salary_sheet_rows()
        all_rows = [row for rows in branches.values() for row in rows]
        drafts = sum(1 for row in all_rows if row['draft'])
        output = io.BytesIO()
        book = xlsxwriter.Workbook(output, {'in_memory': True})
        style = _SheetStyle(book, draft=bool(drafts))

        period = "من %s إلى %s" % (self.date_from.strftime('%d/%m/%Y'),
                                   self.date_to.strftime('%d/%m/%Y'))
        draft_note = " — مسودة: %s من %s %s لم تُؤكَّد بعد، والأرقام قد تتغير" % (
            drafts, len(all_rows), layout.unit) if drafts else ""
        stamp = fields.Datetime.context_timestamp(self, fields.Datetime.now())
        printed = "استُخرج %s" % stamp.strftime('%d/%m/%Y %H:%M')

        summary = book.add_worksheet(TOTALS_TAB)
        names = _tab_names(branches)
        totals_rows = {}
        for index, (branch, rows) in enumerate(branches.items()):
            sheet = book.add_worksheet(names[branch])
            sheet.set_tab_color(TAB_COLORS[index % len(TAB_COLORS)])
            totals_rows[branch] = self._salary_sheet_branch_tab(
                sheet, style, branch or NO_BRANCH, rows, period + draft_note, printed, layout)
        self._salary_sheet_totals_tab(summary, style, branches, names, totals_rows,
                                      period + draft_note, printed, layout)
        summary.activate()
        book.close()
        return output.getvalue()

    def _salary_sheet_frame(self, sheet, style, width, title, subtitle, header_row):
        """What every tab shares: right to left, the title band, the subtitle, and a page set up
        to print the whole width on A3 with the headings on every page."""
        sheet.right_to_left()
        sheet.hide_gridlines(2)
        if style.draft:
            title = "مسودة — %s" % title
        sheet.merge_range(0, 0, 0, width - 1, title, style.title)
        sheet.merge_range(1, 0, 1, width - 1, subtitle, style.subtitle)
        sheet.set_row(0, 34)
        sheet.set_row(1, 22)
        sheet.set_landscape()
        sheet.set_paper(8)
        sheet.fit_to_pages(1, 0)
        sheet.set_margins(left=0.3, right=0.3, top=0.6, bottom=0.6)
        sheet.repeat_rows(0, header_row)
        sheet.set_footer('&C&"Arial"&9صفحة &P من &N')

    def _salary_sheet_group_band(self, sheet, style, row, columns, offset=0, layout=None):
        """The band over the headings: who, what was earned, what was taken, and the net."""
        layout = layout or PAYROLL_LAYOUT
        start = 0
        while start < len(columns):
            group = layout.group(columns[start][0])
            end = start
            while end + 1 < len(columns) and layout.group(columns[end + 1][0]) == group:
                end += 1
            label = GROUP_LABELS[group]
            if end > start:
                sheet.merge_range(row, offset + start, row, offset + end, label, style.band[group])
            else:
                sheet.write(row, offset + start, label, style.band[group])
            start = end + 1

    def _salary_sheet_branch_tab(self, sheet, style, branch, rows, subtitle, printed,
                                 layout=None):
        """One branch's rows in the layout's columns, its total row last. Returns the total
        row's index, for the totals tab to read."""
        layout = layout or PAYROLL_LAYOUT
        columns = layout.columns
        width = len(columns)
        net = sum(row[layout.net_key] for row in rows)
        self._salary_sheet_frame(
            sheet, style, width, layout.branch_title % branch,
            "%s   |   عدد الموظفين %s   |   صافي الفرع %s   |   %s" % (
                subtitle, len(rows), "{:,.2f}".format(net), printed), HEADER_ROW + 1)
        self._salary_sheet_group_band(sheet, style, BAND_ROW, columns, layout=layout)
        for col, (key, label, kind) in enumerate(columns):
            group = layout.group(key)
            sheet.write(HEADER_ROW, col, label, style.head[group])
            sheet.write(HEADER_ROW + 1, col, PENALTY_LAW if key == 'relief' else '', style.note)
            sheet.set_column(col, col, WIDE.get(key, 13))
        sheet.set_row(BAND_ROW, 20)
        sheet.set_row(HEADER_ROW, 44)
        sheet.set_row(HEADER_ROW + 1, 34)
        sheet.freeze_panes(FIRST_ROW, 3)

        r = FIRST_ROW
        for index, row in enumerate(rows):
            band = index % 2
            for col, (key, _label, kind) in enumerate(columns):
                value = row[key]
                cell = style.warn if row['mismatch'] and key == 'net' else \
                    style.net[band] if key == layout.net_key else \
                    style.changed[key] if key in style.changed and value else \
                    style.cell[kind][band]
                if kind == 'date':
                    if value:
                        sheet.write_datetime(r, col, fields.Datetime.to_datetime(value), cell)
                    else:
                        sheet.write_blank(r, col, None, cell)
                elif kind == 'text':
                    sheet.write(r, col, value or '', cell)
                elif not value:
                    sheet.write_blank(r, col, None, cell)
                else:
                    sheet.write_number(r, col, value, cell)
            r += 1
        last = r - 1
        sheet.autofilter(HEADER_ROW, 0, last, width - 1)
        sheet.write(r, 0, '', style.total_text)
        sheet.write(r, 1, '', style.total_text)
        sheet.write(r, 2, "إجمالي %s" % branch, style.total_text)
        for col, (key, _label, kind) in enumerate(columns):
            if col < 3:
                continue
            if kind in SUMMED:
                value = round(sum(row[key] or 0.0 for row in rows), 2)
                sheet.write_formula(r, col, '=SUM(%s:%s)' % (
                    xl_rowcol_to_cell(FIRST_ROW, col), xl_rowcol_to_cell(last, col)),
                    style.total[kind], value)
            else:
                sheet.write(r, col, '', style.total_text)
        sheet.set_row(r, 24)
        return r

    def _salary_sheet_totals_tab(self, sheet, style, branches, names, totals_rows, subtitle,
                                 printed, layout=None):
        """Every branch on one row, in the branch tabs' own columns and colours, read from each
        tab's total row; the figures on top; the grand total last."""
        layout = layout or PAYROLL_LAYOUT
        columns = [(key, label, kind) for key, label, kind in layout.columns if kind in SUMMED]
        width = len(columns) + 2
        self._salary_sheet_frame(sheet, style, width, layout.totals_title,
                                 "%s   |   %s" % (subtitle, printed), TOTALS_HEADER_ROW)
        rows = [row for branch_rows in branches.values() for row in branch_rows]
        cells = {'count': style.figure_count, 'money': style.figure_money,
                 'net': style.figure_net}
        figures = [(label, len(rows) if key is None else sum(r[key] for r in rows), cells[kind])
                   for label, key, kind in layout.figures]
        for index, (label, value, cell) in enumerate(figures):
            col = 1 + index * 3
            sheet.merge_range(3, col, 3, col + 1, label, style.figure_label)
            sheet.merge_range(4, col, 4, col + 1, round(value, 2), cell)
        sheet.set_row(3, 20)
        sheet.set_row(4, 34)

        sheet.merge_range(TOTALS_BAND_ROW, 0, TOTALS_BAND_ROW, 1, GROUP_LABELS['who'],
                          style.band['who'])
        self._salary_sheet_group_band(sheet, style, TOTALS_BAND_ROW, columns, offset=2,
                                      layout=layout)
        sheet.write(TOTALS_HEADER_ROW, 0, "الفرع", style.head['who'])
        sheet.write(TOTALS_HEADER_ROW, 1, "عدد الموظفين", style.head['who'])
        sheet.set_column(0, 0, 26)
        sheet.set_column(1, 1, 12)
        for index, (key, label, _kind) in enumerate(columns):
            sheet.write(TOTALS_HEADER_ROW, index + 2, label, style.head[layout.group(key)])
            sheet.set_column(index + 2, index + 2, WIDE.get(key, 13))
        sheet.set_row(TOTALS_BAND_ROW, 20)
        sheet.set_row(TOTALS_HEADER_ROW, 44)
        sheet.freeze_panes(TOTALS_HEADER_ROW + 1, 1)

        col_of = {key: col for col, (key, _l, _k) in enumerate(layout.columns)}
        r = TOTALS_HEADER_ROW + 1
        for index, (branch, branch_rows) in enumerate(branches.items()):
            band = index % 2
            tab = names[branch].replace("'", "''")
            sheet.write_url(r, 0, "internal:'%s'!A1" % tab, style.link[band],
                            string=branch or NO_BRANCH)
            sheet.write_number(r, 1, len(branch_rows), style.cell['days'][band])
            for index_col, (key, _label, kind) in enumerate(columns):
                value = round(sum(row[key] or 0.0 for row in branch_rows), 2)
                cell = style.net[band] if key == layout.net_key else style.cell[kind][band]
                sheet.write_formula(r, index_col + 2, "='%s'!%s" % (
                    tab, xl_rowcol_to_cell(totals_rows[branch], col_of[key])), cell, value)
            r += 1
        last = r - 1
        sheet.write(r, 0, "الإجمالي العام", style.total_text)
        sheet.write_formula(r, 1, '=SUM(%s:%s)' % (
            xl_rowcol_to_cell(TOTALS_HEADER_ROW + 1, 1), xl_rowcol_to_cell(last, 1)),
            style.total['days'], len(rows))
        for index_col, (key, _label, kind) in enumerate(columns):
            col = index_col + 2
            value = round(sum(row[key] or 0.0 for row in rows), 2)
            sheet.write_formula(r, col, '=SUM(%s:%s)' % (
                xl_rowcol_to_cell(TOTALS_HEADER_ROW + 1, col), xl_rowcol_to_cell(last, col)),
                style.total[kind], value)
        sheet.set_row(r, 26)

    # ------------------------------------------------------------------ the final settlements

    def _final_settlement_sheet_rows(self, settlements):
        """{branch: rows}: each final settlement as the payroll sheet has its final month, then
        what the settlement adds and takes and what it pays."""
        self.ensure_one()
        if not self._may_read_pay():
            raise UserError(_("The payroll sheet is for HR, Finance and the General Manager."))
        settlements = settlements.sudo().filtered(lambda s: s.state != 'cancel')
        slips = settlements.final_payslip_id
        batch = self._salary_sheet_batch(slips) if slips else {}
        rows = []
        for settlement in settlements:
            slip = settlement.final_payslip_id
            row = self._salary_sheet_row(slip, batch[slip.id]) if slip \
                else self._final_settlement_blank_row(settlement)
            paid_with_payroll = settlement.final_month_paid == 'paid'
            notes = [row.get('notes') or '', settlement.other_note or '',
                     settlement.gratuity_note or '']
            if paid_with_payroll:
                notes.insert(0, 'صُرف الشهر الأخير مع رواتب الشهر')
            row.update({
                'leave_days': settlement.leave_days_unused,
                'leave_cash': settlement.leave_cash_amount,
                'gratuity': settlement.gratuity_amount or 0.0,
                'other_additions': settlement.other_additions or 0.0,
                'payroll_corrections': settlement.payroll_correction_amount,
                'advance_recovered': settlement.advance_residual,
                'deductions_recovered': settlement.deductions_amount,
                'other_settlement_deductions': settlement.other_deductions or 0.0,
                'total_payable': settlement.total_amount,
                'last_day': settlement.last_working_day,
                'pay_date': settlement.pay_date,
                'payment': settlement._retail_paid_label(),
                'notes': " — ".join(filter(None, notes)),
                'status': 'صُرفت' if settlement.retail_paid_on
                else 'أُقفلت' if settlement.state == 'done' else "مسودة",
                'draft': settlement.state != 'done',
                'branch': row['branch'] or self._branch_of(settlement.department_id).name or '',
            })
            rows.append(row)
        branches = OrderedDict()
        for row in sorted(rows, key=lambda r: (r['branch'], r['name'])):
            branches.setdefault(row['branch'], []).append(row)
        return branches

    def _final_settlement_blank_row(self, settlement):
        """The payroll columns of somebody whose final month has no payslip of its own."""
        employee = settlement.employee_id
        row = dict.fromkeys(
            [key for key, _label, kind in SETTLEMENT_LAYOUT.columns if kind in SUMMED], 0.0)
        row.update({
            'file_number': employee.retail_legacy_job_number or '',
            'code': employee.employee_code or '', 'name': employee.name,
            'branch': self._branch_of(settlement.department_id).name or '',
            'section': settlement.department_id.name or '',
            'job': employee.job_id.name or employee.job_title or '',
            'service': "خارج الخدمة", 'hire_date': employee.hire_date, 'unpaid_reason': '',
            'notes': '', 'mismatch': False,
        })
        return row

    def _final_settlement_sheet_xlsx(self, settlements):
        return self._salary_sheet_xlsx(self._final_settlement_sheet_rows(settlements),
                                       layout=SETTLEMENT_LAYOUT)

    def action_salary_sheet_xlsx(self):
        self.ensure_one()
        branches = self._salary_sheet_rows()
        content = self._salary_sheet_xlsx(branches)
        draft = any(row['draft'] for rows in branches.values() for row in rows)
        name = 'كشف الرواتب %s%s - %s.xlsx' % (
            "(مسودة) " if draft else "", self.date_from, self.date_to)
        attachment = self.env['ir.attachment'].create({
            'name': name, 'datas': base64.b64encode(content), 'res_model': self._name,
            'res_id': self.id,
            'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'})
        return {'type': 'ir.actions.act_url', 'target': 'self',
                'url': '/web/content/%s?download=true' % attachment.id}
