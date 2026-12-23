from odoo import models


class RetailAttendanceReport(models.TransientModel):
    _inherit = 'retail.attendance.report'

    def _report_prefill(self, employees, memo):
        super()._report_prefill(employees, memo)
        Day = self.env['retail.attendance.day']
        Day._retail_memo_leaves(employees, memo)
        Day._retail_memo_reviews(employees, memo)
