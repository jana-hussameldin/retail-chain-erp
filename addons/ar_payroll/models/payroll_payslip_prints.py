"""OCA payroll's own payslip prints, corrected from here."""
from odoo import models


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    def _retail_printed_address(self):
        """The employee's home address on one line, or a dash when their file has none."""
        self.ensure_one()
        parts = (self.private_street, self.private_street2, self.private_city)
        return ", ".join(part for part in parts if part) or "-"


class PayslipDetailsReport(models.AbstractModel):
    _inherit = 'report.payroll.report_payslipdetails'

    def get_details_by_rule_category(self, payslip_lines):
        """A category is printed above its lines as their subtotal. Over a single line it only
        repeated that line's amount, so it is printed over two lines or more."""
        details = super().get_details_by_rule_category(payslip_lines)
        for slip_id, rows in details.items():
            groups = []
            for row in rows:
                if not row['level']:
                    groups.append([])
                groups[-1].append(row)
            kept = []
            for group in groups:
                depth = group[-1]['level']
                lines = [row for row in group if row['level'] == depth]
                if len(lines) > 1:
                    kept.append(dict(group[depth - 1], level=0))
                kept += [dict(line, level=int(len(lines) > 1)) for line in lines]
            details[slip_id] = kept
        return details
