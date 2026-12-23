"""The payslip as HR's paper form 4, «شريط القبض» (change 16), and the figures the salary receipt
sheet (form 3) prints beside each name.

Every figure is read off the payslip's own lines, so the slip, the receipt sheet and the payroll
sheet carry one gross, one total of deductions and one net: the lines are what was paid.

Open question 1 of the plan, «المرتب المتغير»: HR's form shows a monthly and a variable salary and
does not say what the variable one is made of. Until HR says otherwise it is every earning line
other than the monthly basic (incentives, bonus, overtime, allowances), printed as one figure with
its lines underneath. MONTHLY_CODES is the one place that decides it.
"""
from collections import defaultdict

import babel.dates
import pytz

from odoo import api, fields, models

# The earning lines the form calls «المرتب الشهري»; every other earning line is «مرتب متغير».
MONTHLY_CODES = ('BASIC',)
EARNING_CATEGORIES = ('BASIC', 'ALW')
# Form 4 names three deductions in its own words; every other deduction line keeps its own name.
FORM_LABELS = {'ADV': "سلفة قصيرة", 'MOTAMMEM': "وقت متمم", 'SIEE': "التأمينات ح.الموظف"}
FORM_FIRST = ('ADV', 'MOTAMMEM', 'SIEE')


def org_of(env, department):
    """(branch, administration, section) of a department, as the forms head a page: the branch
    under the branches root (head office for the head office tree), the administration just
    under it, and the department itself as the section."""
    # The id, cached, rather than env.ref: that checks the record exists, a query per page.
    root = env['ir.model.data']._xmlid_to_res_id('ar_hr.branches_department',
                                                 raise_if_not_found=False)
    chain = []
    node = department.sudo()
    while node:
        chain.append(node)
        if node.parent_id.id == root:
            break
        node = node.parent_id
    if not chain:
        return department, department, department
    branch = chain[-1]
    administration = chain[-2] if len(chain) > 1 else branch
    return branch, administration, chain[0]


def arabic_lang(env):
    """The Arabic the database has installed, or None: HR's forms print in Arabic."""
    return next((code for code, _name in env['res.lang'].get_installed()
                 if code.startswith('ar')), None)


def printed_at(env):
    tz = pytz.timezone(env.user.tz or 'Africa/Cairo')
    return pytz.utc.localize(fields.Datetime.now()).astimezone(tz).strftime('%d/%m/%Y %H:%M')


def month_label(day, lang):
    return babel.dates.format_date(day, 'MMMM/y', locale=(lang or 'ar_EG').replace('_001', '_EG'))


class HrPayslipForm(models.Model):
    _inherit = 'hr.payslip'

    def _retail_form_figures(self):
        """{payslip id: figures} for every payslip in self, from their lines read in one go.

        figures: monthly, variable, variable_lines [(label, amount)], gross, deductions
        [(code, label, amount)] (form 4's three first, then the payslip's order), total
        deductions, net."""
        lines_by_slip = defaultdict(list)
        for line in self.sudo().line_ids:
            lines_by_slip[line.slip_id.id].append(line)
        result = {}
        for slip in self:
            totals = defaultdict(float)
            variable_lines, deductions = [], []
            for line in sorted(lines_by_slip[slip.id], key=lambda l: (l.sequence, l.id)):
                totals[line.code] += line.total
                category = line.category_id.code
                if not line.total or line.code in MONTHLY_CODES:
                    continue
                if category in EARNING_CATEGORIES:
                    variable_lines.append((line.name, round(line.total, 2)))
                elif category == 'DED':
                    deductions.append((line.code, FORM_LABELS.get(line.code) or line.name,
                                       round(-line.total, 2)))
            deductions.sort(key=lambda d: FORM_FIRST.index(d[0]) if d[0] in FORM_FIRST
                            else len(FORM_FIRST))
            gross = round(totals['GROSS'], 2)
            net = round(totals['NET'], 2)
            result[slip.id] = {
                'monthly': round(sum(totals[code] for code in MONTHLY_CODES), 2),
                'variable': round(sum(amount for _label, amount in variable_lines), 2),
                'variable_lines': variable_lines,
                'gross': gross,
                'deductions': deductions,
                'deductions_total': round(gross - net, 2),
                'net': net,
            }
        return result


class ReportPayslipForm(models.AbstractModel):
    _name = 'report.retail_reports.report_payslip_form'
    _inherit = 'retail.report.parser'
    _description = "Payslip (Form 4) Values"

    @api.model
    def _get_report_values(self, docids, data=None):
        self._check_report_groups()
        payslips = self.env['hr.payslip'].browse(docids)
        # The report url renders whatever ids it is given; the payslip's own rules decide.
        if not self.env.su:
            payslips.check_access('read')
        lang = arabic_lang(self.env)
        payslips = payslips.sudo().with_context(lang=lang) if lang else payslips.sudo()
        figures = payslips._retail_form_figures()
        # The payment method is a pay reader's field: read for every payslip at once, not by
        # _retail_payment_label one contract at a time.
        payslips.contract_id.sudo().fetch(['retail_payment_method'])
        printed = printed_at(self.env)
        slips = []
        for payslip in payslips:
            employee = payslip.employee_id
            branch, administration, section = org_of(
                self.env, payslip.retail_department_id or employee.department_id)
            slips.append({
                'branch': branch.name or '', 'administration': administration.name or '',
                'section': section.name or '',
                'payment': payslip._retail_payment_label(),
                'code': employee.employee_code or '', 'name': employee.name,
                'job': employee.job_id.name or employee.job_title or '',
                'month': month_label(payslip.date_to, lang), 'printed': printed,
                'draft': payslip.state != 'done',
                **figures[payslip.id],
            })
        return {'doc_ids': payslips.ids, 'doc_model': 'hr.payslip', 'docs': payslips,
                'slips': slips, 'currency': self.env.company.currency_id,
                'printed_on': fields.Date.context_today(self)}
