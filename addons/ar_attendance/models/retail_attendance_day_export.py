"""The day list's overtime column and its Excel export (HR change 18): the columns of HR's
daily sheet, from the same day figures the detailed attendance report prints."""
import base64
import io

import xlsxwriter

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .clock import hhmm


class RetailAttendanceDayExport(models.Model):
    _inherit = 'retail.attendance.day'

    overtime_minutes = fields.Integer(
        compute='_compute_overtime_minutes', string="Overtime (min)",
        help="Minutes worked past the shift end on this day, as the overtime run counted them "
             "from the scans, before the whole-hour rule and before anybody approved them.")

    @api.depends('attendance_ids.retail_overtime_minutes')
    def _compute_overtime_minutes(self):
        for day in self:
            day.overtime_minutes = sum(day.sudo().attendance_ids.mapped(
                'retail_overtime_minutes'))

    def action_export_xlsx(self):
        """The chosen days as HR's daily sheet. HR and the General Manager, like the detailed
        report."""
        Report = self.env['report.ar_attendance.report_attendance_detailed']
        Report._check_hr()
        if not self:
            raise UserError(_("Select the days to export."))
        # Before anything is read in sudo, the user's own rights on the days and their people.
        self.check_access('read')
        self.env['hr.employee'].browse(self.sudo().employee_id.ids).check_access('read')
        days = self.sorted(lambda day: (day.date, day.employee_id.name or ''))
        rows = Report._day_rows(days)
        output = io.BytesIO()
        book = xlsxwriter.Workbook(output, {'in_memory': True})
        sheet = book.add_worksheet(_("الحضور"))
        sheet.right_to_left()
        head = book.add_format({'bold': True, 'bg_color': '#d9d9d9', 'border': 1,
                                'align': 'center'})
        cell = book.add_format({'border': 1, 'align': 'center'})
        # HR's sheet, in its order and its words (the Arabic is the source text).
        sheet.write_row(0, 0, (
            _("التاريخ"), _("الوردية"), _("الكود"), _("الاسم"), _("حضور"), _("انصراف"),
            _("تأخير"), _("إضافي"), _("متمم"), _("إذن"), _("مأمورية"), _("إجازة"), _("غياب"),
            _("يدوي"), _("ساعات العمل")), head)
        sheet.set_column(0, 1, 14)
        sheet.set_column(3, 3, 28)
        sheet.freeze_panes(1, 0)
        mark = lambda flag: "✓" if flag else ""
        for index, day in enumerate(days, start=1):
            row = rows[day.id]
            sheet.write_row(index, 0, (
                day.date.strftime('%Y/%m/%d'), row['shift'], day.employee_id.employee_code or '',
                day.employee_id.name, row['check_in'], row['check_out'],
                hhmm(row['late_minutes']), hhmm(row['overtime_minutes']),
                hhmm(row['motammem_minutes']), mark(row['permission']), mark(row['mission']),
                mark(row['leave']), mark(row['absent']), mark(row['manual']),
                hhmm(row['worked_minutes'])), cell)
        book.close()
        # Attached to a report wizard of the user's own, as the other exports do: only its maker
        # can read it, where a file on a day would be open to everybody who reads that day.
        owner = self.env['retail.attendance.report'].create(
            {'date_from': days[0].date, 'date_to': days[-1].date})
        attachment = self.env['ir.attachment'].create({
            'name': _("الحضور %(start)s - %(end)s.xlsx", start=days[0].date, end=days[-1].date),
            'datas': base64.b64encode(output.getvalue()),
            'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            'res_model': owner._name, 'res_id': owner.id})
        return {'type': 'ir.actions.act_url', 'target': 'self',
                'url': '/web/content/%s?download=true' % attachment.id}
