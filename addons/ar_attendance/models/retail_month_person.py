"""What a press on the month map opens: one person's month, every day with what happened and how its deduction was
reached. Read in one call, so a day pressed, the days beside it and the whole month are one read.

Nothing is judged here: every word is the attendance day's own, the ones its form shows."""
from zoneinfo import ZoneInfo

from odoo import _, api, fields, models
from odoo.tools import format_date

from .clock import format_clock, hhmm
from .retail_month_map import _tone


class RetailMonthPerson(models.AbstractModel):
    _inherit = 'retail.attendance.month.map'

    @api.model
    def retail_month_person(self, employee_id, anchor=False):
        """{name, branch, job, label, totals, days} of one person's financial month, through the
        reader's own access to the days, as the map is read."""
        date_from, date_to = self.env['res.company']._retail_financial_month(
            fields.Date.to_date(anchor) if anchor else None)
        days = self.env['retail.attendance.day'].with_context(active_test=False).search([
            ('employee_id', '=', employee_id),
            ('date', '>=', date_from), ('date', '<=', date_to)], order='date')
        employee = days.employee_id
        rows, deducted, not_worked = [], 0.0, 0
        for day in days:
            deducted += day.final_deduction_days
            not_worked += day.motammem_minutes
            rows.append(dict(day._retail_month_details(), deducted_so_far=round(deducted, 2)))
        return {
            # A day filed under the reader's branch may be of somebody since moved to another,
            # whose file Odoo hides: the name in sudo, and the month's figures only with the file.
            'name': employee.sudo().name or '',
            'branch': days[-1:].department_id.name or '',
            'job': employee.sudo().job_id.name or '',
            'label': _("%(start)s to %(end)s", start=date_from.strftime('%d/%m/%Y'),
                       end=date_to.strftime('%d/%m/%Y')),
            'totals': employee.retail_month_summary(date_from, date_to)
            if employee and employee.has_access('read') else [],
            'deducted': round(deducted, 2),
            'not_worked': not_worked,
            'days': rows,
        }


class RetailAttendanceDayDetails(models.Model):
    _inherit = 'retail.attendance.day'

    def _retail_month_details(self):
        self.ensure_one()
        # «المتمم» is no step of the ladder, and costs money all the same.
        not_worked = _("%(minutes)s min not worked, deducted by the minute",
                       minutes=self.motammem_minutes) if self.motammem_minutes else ''
        return {
            'id': self.id,
            'date': fields.Date.to_string(self.date),
            'date_label': format_date(self.env, self.date, date_format='EEEE d MMMM'),
            'tone': _tone(self),
            'state': dict(self._fields['state']._description_selection(self.env)).get(
                self.state, ''),
            'summary': self.day_summary or '',
            'why': self.explanation or '',
            'step': " · ".join(filter(None, (self.ladder_step, not_worked))),
            'deducted': self.final_deduction_days,
            'law': self._retail_month_law(),
            'hr': self.final_banner or '',
            'closed': self.is_closed,
            'facts': [{'label': label, 'value': value}
                      for label, value in self._retail_month_facts() if value],
        }

    def _retail_month_law(self):
        """The rules this day was judged by, in the regulation's words (ar_payroll holds them)."""
        return []

    def _retail_month_facts(self):
        """(label, value) in the order the day went; an empty value is left out."""
        self.ensure_one()
        minutes = lambda count: _("%(minutes)s min", minutes=count) if count else ''
        sources = dict(self._fields['shift_source']._description_selection(self.env))
        shift = self.shift_type_id.name
        if shift and self.shift_window:
            shift = "%s · %s" % (shift, self.shift_window)
        charged = ''
        if self.permission_used and self.permission_balance_applied:
            charged = _("%(charged)s min taken, %(left)s of %(total)s min left",
                        charged=self.permission_minutes_charged,
                        left=self.permission_balance_left, total=self.permission_balance_applied)
        return [
            (_("Shift"), shift or self.shift_window or sources.get(self.shift_source)),
            (_("Scans"), self._retail_month_scans()),
            (_("Time at work"), hhmm(self.present_hours * 60) if self.present_hours else ''),
            (_("Late"), minutes(self.late_minutes)),
            (_("Grace period"), minutes(self.grace_minutes_applied) if self.late_minutes else ''),
            (_("Minutes counted as late"), minutes(self.excess_minutes)),
            (_("Left early"), minutes(self.early_leave_minutes)),
            (_("Time not worked, deducted by the minute"), minutes(self.motammem_minutes)),
            (_("Permission balance"), charged),
            (_("Entered by hand"), self.by_hand_label),
            (_("Official errand"), self.mission_id.sudo().display_name if self.mission_id else ''),
            (_("The system's own result"), self.hr_system_result if self.hr_decision else ''),
            (_("Decided on"), format_date(self.env, fields.Datetime.context_timestamp(
                self, self.hr_decision_on).date()) if self.hr_decision_on else ''),
            (_("Decided by"), self.hr_decision_by.sudo().name),
        ]

    def _retail_month_scans(self):
        """Every pair the terminal gave the day, or the one scan that found no pair."""
        tz = self.env['ar.daily.attendance']._local_timezone()
        clock = lambda moment: format_clock(self.env, moment.replace(
            tzinfo=ZoneInfo('UTC')).astimezone(tz)) if moment else '—'
        pairs = [_("in %(start)s, out %(end)s", start=clock(attendance.check_in),
                   end=clock(attendance.check_out))
                 for attendance in self.sudo().attendance_ids.sorted('check_in')]
        if not pairs and self.unpaired_scan_time:
            pairs = [_("one scan at %(time)s", time=clock(self.unpaired_scan_time))]
        return " · ".join(pairs)
