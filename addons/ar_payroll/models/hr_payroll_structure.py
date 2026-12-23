import logging

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

# The one salary structure, rule by rule, in payslip order. Every figure is worked out on the
# payslip itself (models/hr_payslip.py, _retail_pay) and the rule only reads it: the rules
# decide where a figure sits and which way it counts, the payslip decides what it is. Deductions
# are negative so that NET is a plain sum and the sign lives with the rule that owns it.
#
# (xmlid, code, sequence, category xmlid, English name, Arabic name, payslip field or None,
#  appears on the payslip)
RULES = [
    ('rule_basic', 'BASIC', 10, 'category_basic',
     "Basic Wage", "الأجر الأساسي", 'retail_basic_amount', True),
    ('rule_transport', 'TRANSPORT', 20, 'category_allowance',
     "Transport, Travel and Transfer Allowances", "بدل المواصلات والسفر والانتقال",
     'retail_transport_amount', True),
    ('rule_overtime', 'OT', 30, 'category_allowance',
     "Overtime", "الأجر الإضافي", 'retail_overtime_amount', True),
    ('rule_adjustment_addition', 'ADJ_ADD', 40, 'category_allowance',
     "Manual Additions", "إضافات يدوية", 'retail_adjustment_addition', True),
    # A bonus is entered by HR only, approved by the General Manager with the payslip, and has its
    # own line so the payroll sheet can give it its own column.
    ('rule_bonus', 'BONUS', 42, 'category_allowance',
     "Bonus", "مكافأة", 'retail_bonus_amount', True),
    # (change 20): incentives are their own line, entered like the bonus.
    ('rule_incentive', 'INCENTIVE', 43, 'category_allowance',
     "Incentives", "حوافز", 'retail_incentive_amount', True),
    # Work regulation, unused annual leave HR decided to pay in cash.
    ('rule_leave_cash', 'LEAVE_CASH', 45, 'category_allowance',
     "Unused Annual Leave Paid", "بدل رصيد الإجازات السنوية", 'retail_leave_cash_amount', True),
    # HR and official holiday balance paid in cash once the General Manager approves HR's request,
    # at a day's basic wage.
    ('rule_holiday_cash', 'HOLIDAY_CASH', 46, 'category_allowance',
     "Official Holiday Balance Paid", "بدل رصيد الإجازات الرسمية",
     'retail_holiday_cash_amount', True),
    ('rule_gross', 'GROSS', 100, 'category_gross',
     "Gross", "إجمالي المستحق", None, True),
    ('rule_absence', 'ABS', 110, 'category_deduction',
     "Absence Without Permission", "الغياب بدون إذن", 'retail_absence_amount', True),
    ('rule_unpaid_leave', 'UNPAID', 112, 'category_deduction',
     "Unpaid Leave", "إجازة بدون أجر", 'retail_unpaid_leave_amount', True),
    ('rule_sick_leave', 'SICK', 114, 'category_deduction',
     "Sick Leave at Reduced Pay (Clause 12)", "إجازة مرضية بأجر مخفض (بند 12)",
     'retail_sick_leave_amount', True),
    ('rule_lateness', 'LATE', 120, 'category_deduction',
     "Lateness", "التأخير", 'retail_lateness_amount', True),
    # «وقت متمم»: the time not worked, by the minute, outside the cap.
    ('rule_motammem', 'MOTAMMEM', 125, 'category_deduction',
     "Time Not Worked", "وقت متمم", 'retail_motammem_amount', True),
    # (change 17): days HR deducted by hand on an attendance day are no penalty, so they have their
    # own line, outside PEN and outside the five-day cap.
    ('rule_manual_day', 'MANUAL', 127, 'category_deduction',
     "Manual Deduction on an Attendance Day", "خصم يدوي", 'retail_manual_day_amount', True),
    ('rule_missing_punch', 'MISSP', 130, 'category_deduction',
     "Forgotten Punches", "نسيان البصمة", 'retail_missing_punch_amount', True),
    ('rule_penalties', 'PEN', 140, 'category_deduction',
     "Penalties and Recorded Deductions", "الجزاءات والخصومات المسجلة",
     'retail_penalty_amount', True),
    ('rule_penalty_cap', 'CAP', 150, 'category_deduction',
     "Five-Day Penalty Cap (Articles 140, 143)",
     "رد ما يتجاوز سقف الخمسة أيام (المادتان 140 و143)",
     'retail_penalty_cap_relief', True),
    ('rule_adjustment_deduction', 'ADJ_DED', 160, 'category_deduction',
     "Manual Deductions", "خصومات يدوية", 'retail_adjustment_deduction', True),
    ('rule_advance', 'ADV', 170, 'category_deduction',
     "Salary Advance Instalment", "قسط السلفة", 'retail_advance_amount', True),
    ('rule_insurance_employee', 'SIEE', 180, 'category_deduction',
     "Social Insurance (Employee Share)", "التأمينات الاجتماعية (حصة العامل)",
     'retail_insurance_employee', True),
    # Owner's rule: income tax is the company's own liability, never the employee's -- informational
    # on the payslip, like SIER, and never part of NET (NET sums BASIC + ALW + DED only, and this is
    # not in category_deduction any more).
    ('rule_income_tax', 'TAX', 190, 'category_company',
     "Salary Income Tax", "ضريبة كسب العمل — تتحملها الشركة", 'retail_income_tax', True),
    ('rule_net', 'NET', 200, 'category_net',
     "Net Pay", 'صافي الراتب', None, True),
    ('rule_insurance_employer', 'SIER', 300, 'category_company',
     "Social Insurance (Employer Share)", "التأمينات الاجتماعية (حصة صاحب العمل)",
     'retail_insurance_employer', False),
]

# Every deduction field holds a positive figure and the rule negates it -- except the cap, which
# gives back what the other deduction lines took above the legal limit.
POSITIVE_DEDUCTIONS = {'CAP'}

# The lines whose total carries the payslip field's own sign; every other line is the field negated.
POSITIVE_CODES = POSITIVE_DEDUCTIONS | {
    'BASIC', 'TRANSPORT', 'OT', 'ADJ_ADD', 'BONUS', 'INCENTIVE', 'LEAVE_CASH', 'HOLIDAY_CASH', 'SIER',
    'TAX', 'GROSS', 'NET'}

# The payslip field each line was placed from. A confirmed payslip reads its figures back from its
# lines (hr_payslip._retail_settled_figures), so this is the one place that pairing is written.
FIGURE_OF_CODE = dict(
    [(code, field_name) for _x, code, _s, _c, _n, _a, field_name, _v in RULES if field_name]
    + [('GROSS', 'retail_gross_amount'), ('NET', 'retail_net_amount')])

# Rules this structure used to carry and no longer does. Kept as records (old payslip lines point
# at them) but archived and taken off the structure.
RETIRED = ['rule_charges']


class HrPayrollStructure(models.Model):
    """The one structure every Retail Chain payslip runs, kept exactly as RULES says.

    THE NOUPDATE TRAP, AND WHY THIS REPLACES FIVE SEPARATE REPAIRS
    The rules used to be seeded in XML inside noupdate="1", so every change to one reached a fresh
    install and never an existing database. That needed a repair function per change -- linking
    CHARGES, linking OT, linking LATE, rewriting TRANSPORT twice -- and each was found only after it
    had silently done nothing on production.

    The owner has since made the structure fixed: one for everybody, nobody picks or edits it
, and nothing is changed from the interface (house rule). So there is no hand
    adjustment left for noupdate to protect, and the rules are written from RULES on every
    install and upgrade instead. A rule edited on the database is put back the next upgrade --
    which is what fixed means.
    """
    _inherit = 'hr.payroll.structure'

    # One structure for the whole of Retail Chain, and every branch is its own company. OCA makes
    # the structure belong to one company and its multi-company rule then hides it from anybody
    # working inside a branch -- computing a payslip there failed with an access error on the
    # structure itself. No company means every company, which is what "one structure for everybody"
    # is.
    company_id = fields.Many2one(required=False)

    @api.model
    def _retail_rule_amount_code(self, code, field_name):
        if field_name is None:
            if code == 'GROSS':
                return 'result = categories.BASIC + categories.ALW'
            return 'result = categories.BASIC + categories.ALW + categories.DED'
        sign = '' if code in POSITIVE_CODES else '-'
        return 'result = %spayslip.%s' % (sign, field_name)

    @api.model
    def _retail_sync_rules(self):
        """Write the structure and every rule exactly as RULES gives them."""
        Data = self.env['ir.model.data'].sudo()
        Rule = self.env['hr.salary.rule'].sudo().with_context(active_test=False)
        structure = self.env.ref('ar_payroll.structure_retail')
        Law = self.env['retail.payroll.law']

        # The Arabic line names are written straight onto the rule, for whichever Arabic the
        # database has active, rather than left to the .po: these records are made here, after
        # the module's translations have already been loaded for the data files.
        arabic_langs = [code for code, _name in self.env['res.lang'].get_installed()
                        if code.startswith('ar')]
        rules = Rule.browse()
        for xmlid, code, sequence, category, name, arabic, field_name, visible in RULES:
            values = {
                'name': name,
                'code': code,
                'sequence': sequence,
                'category_id': self.env.ref('ar_payroll.%s' % category).id,
                'active': True,
                'appears_on_payslip': visible,
                'condition_select': 'none' if field_name is None or code == 'BASIC'
                else 'python',
                'condition_python': 'result = bool(payslip.%s)' % field_name
                if field_name else 'result = True',
                'amount_select': 'code',
                'amount_python_compute': self._retail_rule_amount_code(code, field_name),
                'note': Law.with_context(lang='en_US')._reference(code),
            }
            rule = self.env.ref('ar_payroll.%s' % xmlid, raise_if_not_found=False)
            if rule:
                rule.sudo().write(values)
            else:
                rule = Rule.create(values)
                Data.create({'module': 'ar_payroll', 'name': xmlid, 'model': 'hr.salary.rule',
                             'res_id': rule.id, 'noupdate': True})
            if arabic_langs:
                rule.update_field_translations('name', dict.fromkeys(arabic_langs, arabic))
            rules |= rule

        for xmlid in RETIRED:
            rule = self.env.ref('ar_payroll.%s' % xmlid, raise_if_not_found=False)
            if rule:
                rule.sudo().active = False

        if structure.rule_ids != rules:
            structure.sudo().rule_ids = [(6, 0, rules.ids)]
        # Shared by every branch company -- see company_id above.
        for records in (structure.sudo(), rules.sudo(), rules.sudo().category_id):
            records.filtered('company_id').write({'company_id': False})
        return True

    @api.model
    def _retail_attach_to_every_contract(self):
        """Every employee's contract carries the structure, and every open payslip is recomputed.

        hr_version.create fills it in for a contract created from now on, but every employee
        who already existed kept an empty struct_id -- and OCA's engine runs no rule at all for a
        contract without one, so every payslip came out with zero lines. This is that backfill.
        """
        structure = self.env.ref('ar_payroll.structure_retail')
        versions = self.env['hr.version'].sudo().with_context(active_test=False).search(
            [('struct_id', '!=', structure.id)])
        if versions:
            versions.write({'struct_id': structure.id})
            _logger.info("retail payroll: salary structure attached to %s contract versions",
                         len(versions))
        open_slips = self.env['hr.payslip'].sudo().search([('state', 'in', ('draft', 'verify'))])
        open_slips._retail_recompute_lines()
        return len(versions)
