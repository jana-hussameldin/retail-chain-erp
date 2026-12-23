"""The month's payroll at a glance, at the head of its run.

A run opened on a name, two dates and a list of 130 payslips; whether it was ready to confirm,
and how much it came to, meant opening them. The head now says where the run is (five steps,
from nothing generated to closed), what it comes to (gross, deductions, the company's taxes and
insurance on top, and the net to pay), the same by branch, and what to look at before confirming.
Read only: every figure is the payslips' own (_retail_report_figures), and nothing here
changes a slip.
"""
from collections import defaultdict

from odoo import _, api, fields, models
from odoo.tools.misc import formatLang


class HrPayslipRunCockpit(models.Model):
    _inherit = 'hr.payslip.run'

    retail_cockpit_html = fields.Html(
        string="At a glance", compute='_compute_retail_cockpit', sanitize=False)

    @api.depends('state', 'slip_ids.state', 'slip_ids.line_ids.total')
    def _compute_retail_cockpit(self):
        for run in self:
            run.retail_cockpit_html = self.env['ir.qweb']._render(
                'ar_payroll.payroll_run_cockpit', run._retail_cockpit_values())

    def _retail_cockpit_values(self):
        self.ensure_one()
        slips = self.slip_ids.filtered(lambda slip: slip.state != 'cancel')
        if self.state == 'close':
            step = 5
        elif slips and all(slip.state == 'done' for slip in slips):
            step = 4
        elif getattr(self, 'retail_gm_pending_count', 0):
            step = 3
        else:
            step = 2 if slips else 1
        totals = defaultdict(float)
        branches = defaultdict(lambda: defaultdict(float))
        not_positive = 0
        for slip in slips:
            figures = slip._retail_report_figures()
            not_positive += figures['net'] <= 0
            row = branches[self._retail_branch_name(slip.employee_id)]
            row['count'] += 1
            for key in ('gross', 'deductions', 'net'):
                row[key] += figures[key]
                totals[key] += figures[key]
            totals['company'] += figures['tax'] + figures['employer_insurance']
        money = lambda amount: formatLang(self.env, amount, digits=0)
        top = max((row['net'] for row in branches.values()), default=0) or 1
        checks = []
        if not_positive:
            checks.append(('bad', _("%s payslips with nothing or less to pay", not_positive)))
        flagged = len(slips.filtered('retail_needs_review'))
        if flagged:
            checks.append(('warn', _("%s payslips flagged for review", flagged)))
        waiting = len(slips.filtered(lambda slip: slip.state in ('draft', 'verify')))
        if waiting:
            checks.append(('info', _("%s payslips not confirmed yet", waiting)))
        if slips and not checks:
            checks.append(('good', _("Nothing to look at before confirming")))
        return {
            # The third step is what waits for approval: HR's own Confirm needs none, so it is named
            # for the approval and no longer for the General Manager.
            'steps': list(enumerate((_("Draft"), _("Computed"), _("Approval"),
                                     _("Confirmed"), _("Closed")), start=1)),
            'step': step,
            'kpis': [
                ('gross', _("Gross"), money(totals['gross'])),
                ('deductions', _("Deductions and advances"), money(totals['deductions'])),
                ('company', _("Tax and company insurance"), money(totals['company'])),
                ('net', _("Net to pay"), money(totals['net'])),
            ],
            'branches': [
                {'name': name, 'count': int(row['count']), 'gross': money(row['gross']),
                 'deductions': money(row['deductions']), 'net': money(row['net']),
                 'share': round(100 * row['net'] / top)}
                for name, row in sorted(branches.items(), key=lambda item: -item[1]['net'])],
            'checks': checks,
            'empty': not slips,
        }
