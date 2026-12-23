from datetime import datetime
from zoneinfo import ZoneInfo

from dateutil.relativedelta import relativedelta

from odoo import api, models


class ResCompany(models.Model):
    """The one calendar every payroll-adjacent screen has to agree on.

    Retail Chain's financial month runs the 21st of one calendar month to the 20th of the next --
    not the 1st to the last day of the calendar month. Payslips, the monthly attendance close, the
    permission-balance reset, the forgotten-punch counter and both dashboards' "this month" all
    used to compute a calendar-month window on their own, which is exactly how they can quietly
    drift apart. One method here, called from all of them, is the fix: they cannot disagree about
    a date they never compute themselves.

    Changed from 25th-to-25th to 21st-to-20th, at the owner's explicit instruction
    superseding the earlier cycle. Every caller reaches the window through this one method, so the
    boundary only had to move here.
    """
    _inherit = 'res.company'

    @api.model
    def _retail_today(self):
        """Today on the branches' wall clock, whoever asks. The reader's own timezone -- or UTC
        for a scheduled job with none -- put the hours after midnight in yesterday, and on the
        21st before three in the morning that is last month."""
        name = (self.env['ir.config_parameter'].sudo().get_param('ar_attendance.timezone')
                or 'Africa/Cairo').strip()
        try:
            zone = ZoneInfo(name)
        except Exception:  # noqa: BLE001 -- a mistyped setting must not stop every screen
            zone = ZoneInfo('Africa/Cairo')
        return datetime.now(zone).date()

    @api.model
    def _retail_financial_month(self, anchor=None):
        """The financial-month window (date_from, date_to) that contains `anchor` (today if unset).

        The 20th itself belongs to the window ENDING that day, not the one starting -- a report
        run on the 20th still describes the month just closing. The window rolls over the day
        after: the 21st already sits in the next one.
        """
        anchor = anchor or self._retail_today()
        if anchor.day > 20:
            date_from = anchor.replace(day=21)
            date_to = date_from + relativedelta(months=1, days=-1)
        else:
            date_to = anchor.replace(day=20)
            date_from = (date_to - relativedelta(months=1)).replace(day=21)
        return date_from, date_to

    @api.model
    def _retail_final_pay_day(self, last_day):
        """The day somebody who left is paid what they leave with: the 10th after the financial
        month of their last working day. Clause 25's 10th, read with the
        payroll month: whoever left between the 21st and the 20th is paid together on the 10th
        after, once that last month's attendance is closed and worked out."""
        if not last_day:
            return False
        _start, end = self._retail_financial_month(last_day)
        return (end + relativedelta(months=1)).replace(day=10)
