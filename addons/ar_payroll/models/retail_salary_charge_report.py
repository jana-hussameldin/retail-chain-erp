"""The monthly report: the month's payroll, and the deductions and advances behind it.

Since (owner's request) the sheet opens on the payroll itself: every CONFIRMED payslip
of the period, one row per employee with each deduction by kind, a total per branch, and the
company's own summary -- total pay, total deductions, net paid, the employer's insurance share and
the cost to the company. A payslip that is not confirmed yet is left out: it can still change, so
it is not yet what the company owes. The payroll part is shown to whoever may read pay (payroll,
HR managers, finance, the general manager); a branch accountant keeps the sheet below it.

What follows is the original sheet, unchanged, with its sign-off at the end.

--- the deductions and advances sheet ---

This is the sheet the branch accountant used to email at closing -- name, advance, deduction, total,
note -- as something that can be printed and signed. The figures are not kept anywhere new: they are
read from retail.salary.charge at the moment the report is asked for, so the sheet and the
records behind it cannot drift apart the way an emailed spreadsheet did.

WHAT IS COUNTED, AND WHAT IS NOT
The main table is what a payslip will take or has taken: `approved` and `posted`, the same two
states the payslip reads. A charge still waiting for somebody is listed underneath instead, with
which of the three signatures it has and which it is missing. That second table is the approval
path -- it is where the people who sign this sheet see what is stopping the rest of it -- and it is
kept out of the totals because a number that includes money nobody has agreed to take is the number
that gets someone's pay wrong.

Nothing here decides anything. It reads charges as the person printing it, so the record rules that
limit an accountant to their own branch limit the report too.
"""
from collections import OrderedDict
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.addons.ar_attendance.models.retail_attendance_day_escalation import (
    SPLIT_BALANCE_FROM)
from odoo.exceptions import ValidationError

# The same two states hr.payslip counts (approved) or has already counted (posted).
COUNTED = ('approved', 'posted')
# Recorded but not yet in effect: not submitted by the branch yet, or waiting on its approvals.
PENDING = ('draft', 'to_approve')


class RetailSalaryChargeReport(models.TransientModel):
    _name = 'retail.salary.charge.report'
    _description = "Monthly Deductions and Advances Report"

    date_from = fields.Date(
        required=True,
        default=lambda self: self.env.company._retail_financial_month()[0],
        help="First day covered. Opens on the start of the current financial month (the 21st).")
    date_to = fields.Date(
        required=True,
        default=lambda self: self.env.company._retail_financial_month()[1],
        help="Last day covered. Opens on the end of the current financial month (the 20th).")
    branch_domain = fields.Binary(
        compute='_compute_branch_domain',
        help="The domain the branch picker uses, kept beside the field so it always offers real "
             "branches rather than every department under them.")

    @api.depends_context('uid')
    def _compute_branch_domain(self):
        domain = self.env['hr.department']._retail_branches_domain()
        for record in self:
            record.branch_domain = domain

    # One month, for the whole company, one branch or place, or one person. Stored and editable but
    # worked out from the pickers when nobody chooses, so a report opened with branches or people
    # already picked reads as what was picked.
    scope_kind = fields.Selection(
        [('company', "The whole company"),
         ('department', "A branch or place"),
         ('employee', "One employee")],
        string="For", compute='_compute_scope_kind', store=True, readonly=False, required=True,
        precompute=True)
    department_ids = fields.Many2many(
        'hr.department', string="Branch or Place",
        help="A branch or Administration, with everything under it.")
    employee_ids = fields.Many2many(
        'hr.employee', string="Employees",
        # A person who left is archived: without this the list reads empty and the report is
        # everybody's.
        context={'active_test': False},
        help="Only these people.")

    @api.depends('department_ids', 'employee_ids')
    def _compute_scope_kind(self):
        for report in self:
            report.scope_kind = ('employee' if report.employee_ids
                                 else 'department' if report.department_ids else 'company')

    report_scope = fields.Selection(
        [('full', "Management report: payroll and all spending"),
         ('deductions', "Deductions and advances only"),
         ('statements', "Salary statements for the employees to sign")],
        string="Report", default='full', required=True,
        help="The full report opens on the month's payroll and what the month cost the company; "
             "the short one is the deductions and advances sheet alone.")
    # Owner: the full report prints either the totals with one line per employee, or the totals page
    # first and then every employee on a page of their own.
    layout = fields.Selection(
        [('summary', "Totals and one line per employee"),
         ('per_employee', "Totals page, then a page for each employee")],
        string="Print", default='summary', required=True)

    # ------------------------------------------------------------------ the period buttons

    def _reopen(self):
        action = {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                  'view_mode': 'form', 'target': 'new', 'name': _("Monthly Report")}
        # Opened from the payslips, the payroll sheet stays the payroll sheet.
        if self.env.context.get('retail_salary_sheet'):
            action.update(name=_("Payroll Sheet"), context=self.env.context,
                          views=[(self.env.ref('ar_payroll.view_salary_sheet_form').id, 'form')])
        return action

    def action_current_month(self):
        """The financial month containing today (21st to 20th)."""
        self.ensure_one()
        date_from, date_to = self.env.company._retail_financial_month()
        self.write({'date_from': date_from, 'date_to': date_to})
        return self._reopen()

    def action_previous_month(self):
        """The financial month before today's -- the one payroll normally closes."""
        self.ensure_one()
        start, _end = self.env.company._retail_financial_month()
        date_from, date_to = self.env.company._retail_financial_month(
            start - timedelta(days=1))
        self.write({'date_from': date_from, 'date_to': date_to})
        return self._reopen()
    employee_domain = fields.Binary(
        compute='_compute_employee_domain',
        help="The employee picker follows the branches: pick a branch and only its people are "
             "offered; pick none and everybody is.")

    @api.depends('department_ids')
    def _compute_employee_domain(self):
        for record in self:
            record.employee_domain = (
                [('department_id', 'child_of', record.department_ids.ids)]
                if record.department_ids else [])

    @api.onchange('department_ids')
    def _onchange_department_ids_drop_outsiders(self):
        """A person picked earlier who is not in the branches now chosen would be printed under a
        branch nobody asked for, or silently not at all. Take them off the list instead."""
        if self.department_ids and self.employee_ids:
            inside = self.env['hr.employee'].with_context(active_test=False).search(
                [('id', 'in', self.employee_ids.ids),
                 ('department_id', 'child_of', self.department_ids.ids)])
            self.employee_ids = inside

    @api.constrains('date_from', 'date_to')
    def _check_dates(self):
        for report in self:
            if report.date_from and report.date_to and report.date_to < report.date_from:
                raise ValidationError(_("The end of the period is before its start."))

    # ------------------------------------------------------------------ what the report reads

    def _employee_scope(self, field='employee_id'):
        """The scope as a domain on `field`, the employee of whatever is being read. The one
        definition the payroll part, the deductions sheet, the statements and the regulation
        check all use -- there were four, and the employee picker meant something different in
        each."""
        self.ensure_one()
        if self.scope_kind == 'employee':
            if not self.employee_ids:
                raise ValidationError(_("Choose the employee the report is for."))
            return [(field, 'in', self.employee_ids.ids)]
        if self.scope_kind == 'department':
            if not self.department_ids:
                raise ValidationError(_("Choose the branch or place the report is for."))
            under = self.department_ids.sudo()._retail_subtree()
            return [(field + '.department_id', 'in', under.ids)]
        return []

    def _charge_domain(self):
        self.ensure_one()
        domain = [('date', '>=', self.date_from), ('date', '<=', self.date_to)]
        scope = self._employee_scope()
        if self.scope_kind != 'department':
            return domain + scope
        # The branch written on the charge, which the sheet groups by: by the person's branch
        # today, a transfer moved last month's advance to the new branch's report.
        return domain + [
            ('department_id', 'in', self.department_ids.sudo()._retail_subtree().ids)]

    def _branch_of(self, department):
        """The branch a department belongs to: the node just under the branches root, or, for head
        office, the top of its own tree. A section is not a branch, and a report that listed
        "Tills" and "Delivery" as if they were branches would split one branch's total in three."""
        # The cached id: env.ref checks the record exists, a query a row.
        root = self.env['ir.model.data']._xmlid_to_res_id(
            'ar_hr.branches_department', raise_if_not_found=False)
        node = department.sudo()
        while node.parent_id and node.parent_id.id != root:
            node = node.parent_id
        return node

    def _label(self, charge, field_name):
        return dict(charge._fields[field_name]._description_selection(self.env)).get(
            charge[field_name], '')

    @api.model
    def _may_read_pay(self):
        user = self.env.user
        # The operations manager joined, with every report opened to him the same day.
        return any(user.has_group(group) for group in (
            'payroll.group_payroll_user', 'ar_payroll.group_payroll_officer',
            'hr.group_hr_manager', 'ar_hr.group_finance_manager', 'ar_hr.group_ceo',
            'ar_hr.group_executive_viewer', 'ar_hr.group_operations_manager'))

    def _payslip_domain(self, states=('done',)):
        self.ensure_one()
        domain = [('state', 'in', states), ('credit_note', '!=', True),
                  ('date_from', '>=', self.date_from), ('date_to', '<=', self.date_to)]
        scope = self._employee_scope()
        if self.scope_kind != 'department':
            return domain + scope
        # A branch's payslips are the ones of the people in it THAT month, as the Finance request
        # counts them: by today's branch, a transfer after the month moved the whole month's pay to
        # the new branch's report and sheet.
        under = set(self.department_ids.sudo()._retail_subtree().ids)
        slips = self.env['hr.payslip'].sudo().search(domain).filtered(
            lambda slip: slip.employee_id._retail_filed_department_on(slip.date_to).id in under)
        return domain + [('id', 'in', slips.ids)]

    def _payroll_values(self):
        """The payroll part of the sheet: confirmed payslips only, per employee, per branch, and
        for the whole company. Read as whoever prints it may read pay; nobody else gets it."""
        self.ensure_one()
        if self.report_scope != 'full' or not self._may_read_pay():
            return None
        Payslip = self.env['hr.payslip']
        columns = [column for column, _codes in Payslip.REPORT_COLUMNS] \
            + ['recorded_deductions', 'deductions', 'cost']
        slips = Payslip.sudo().search(self._payslip_domain(), order='id')
        excluded = set(self.env['retail.payslip.line.exclusion'].sudo().search(
            [('payslip_id', 'in', slips.ids), ('code', '=', 'SIEE')]).payslip_id.ids)

        branches = OrderedDict()
        for slip in slips:
            employee = slip.employee_id.sudo()
            branch = self._branch_of(employee._retail_filed_department_on(slip.date_to))
            entry = branches.setdefault(branch.id, {
                'name': branch.name or _("No branch"), 'people': [],
                **dict.fromkeys(columns, 0.0)})
            figures = slip._retail_report_figures()
            entry['people'].append({
                'code': employee.employee_code or '', 'name': employee.name,
                'job': employee.job_id.name or employee.job_title or '',
                'branch': entry['name'], 'insured': slip.retail_insured,
                'insurance_excluded': slip.id in excluded,
                **figures})
            for column in columns:
                entry[column] = round(entry[column] + figures[column], 2)

        ordered = sorted(branches.values(), key=lambda e: e['name'])
        for entry in ordered:
            entry['people'].sort(key=lambda p: p['name'])
            entry['count'] = len(entry['people'])
        totals = {column: round(sum(e[column] for e in ordered), 2) for column in columns}
        return {
            'branches': ordered,
            'totals': totals,
            'employee_count': len(set(slips.mapped('employee_id').ids)),
            'payslip_count': len(slips),
        }

    # ------------------------------------------------------------------ the statements to sign

    def _statement_values(self):
        """One salary statement per confirmed payslip of the scope, for the employee to sign when
        paid.

        The employee's own pay and nothing of the company's: every line of the payslip except
        the company's own category -- the income tax the company bears and its insurance share --
        and none of the cost or the internal checks. Each line carries what is behind it: the
        dates and days of an absence, the minutes of a lateness, the reason of a penalty. The
        lines are read off the payslip, so the statement adds up to its NET line by construction.
        """
        self.ensure_one()
        if self.report_scope != 'statements' or not self._may_read_pay():
            return []
        steps = self._deduction_steps()
        company_category = self.env.ref('ar_payroll.category_company')
        statements = []
        slips = self.env['hr.payslip'].sudo().search(self._payslip_domain())
        days_of = slips._retail_statement_days()
        for slip in slips:
            employee = slip.employee_id.sudo()
            rate = slip.retail_daily_rate or 0.0
            # A waived day takes nothing, so it is not listed as a deduction of so much.
            days, waived = days_of[slip.id]
            details = self._statement_details(slip, days - waived, rate, steps)
            self._explain_older_payslip(slip, days - waived, rate, details)
            earnings, deductions = [], []
            lines = slip.line_ids.filtered(
                lambda l: l.category_id != company_category and l.code not in ('GROSS', 'NET')
                and l.total).sorted('sequence')
            for line in lines:
                item = {'code': line.code, 'label': line.name,
                        'amount': round(abs(line.total), 2),
                        'details': details.get(line.code, []), 'law': line.retail_legal_reference}
                # The cap gives back part of the penalties: shown among them, as a minus.
                if line.total < 0 or line.code == 'CAP':
                    item['amount'] = round(-line.total, 2)
                    deductions.append(item)
                else:
                    earnings.append(item)
            by_code = {code: sum(slip.line_ids.filtered(lambda l, c=code: l.code == c)
                                 .mapped('total')) for code in ('GROSS', 'NET')}
            policy = employee._retail_policy()
            balance = policy.permission_balance_minutes if policy else 240
            late_used, requested_used = days._retail_split_used(balance)
            corrections = round(sum(slip._retail_corrections_paid_with().mapped(
                'signed_amount')), 2)
            statements.append({
                'name': employee.name, 'code': employee.employee_code or '',
                'job': employee.job_id.name or employee.job_title or '',
                'branch': self._branch_of(
                    slip.retail_department_id or employee.department_id).name or '',
                'company': employee.company_id.root_id.name or employee.company_id.name or '',
                'date_from': slip.date_from, 'date_to': slip.date_to,
                'working_days': slip.retail_cycle_working_days,
                'paid_days': slip.retail_paid_working_days,
                'daily_rate': rate,
                'earnings': earnings,
                'deductions': deductions,
                # The ADV and SIEE lines are deductions like any other; an exclusion zeroes SIEE
                # and the line simply does not print.
                'gross': round(by_code['GROSS'], 2),
                'deductions_total': round(sum(item['amount'] for item in deductions), 2),
                'net': round(by_code['NET'], 2),
                # Paid with the month, as the payroll sheet and the bank letter pay it.
                'corrections': corrections,
                'paid': round(by_code['NET'] + corrections, 2),
                # Two balances since 21 December 2026; an earlier month prints the one it had.
                'split_balance': slip.date_to >= SPLIT_BALANCE_FROM,
                'late_used': late_used, 'requested_used': requested_used,
                'late_left': balance // 2 - late_used,
                'requested_left': balance // 2 - requested_used,
                'permission_used': sum(days.mapped('permission_minutes_charged')),
                'permission_balance': balance,
                'permission_left': max(0, balance - sum(days.mapped('permission_minutes_charged'))),
                'insured': slip.retail_insured,
            })
        statements.sort(key=lambda s: (s['branch'], s['name']))
        return statements

    @api.model
    def _deduction_steps(self):
        return dict(self.env['retail.attendance.day']._fields['deduction_step']
                    ._description_selection(self.env))

    @api.model
    def _retail_line_sentences(self, slip, code, days):
        """What the statement says of `days` under one payslip line, a sentence a line."""
        details = self._statement_details(
            slip, days, slip.retail_daily_rate or 0.0, self._deduction_steps())
        # The cap is worked out over the penalties of all three, which start with their date.
        codes = ('ABS', 'LATE', 'MISSP') if code == 'CAP' else (code,)
        return "\n".join(sorted(line for name in codes for line in details[name]))

    def _explain_older_payslip(self, slip, days, rate, details):
        """Two things a payslip confirmed under older code cannot say by itself. Until 13 December 2026 a day HR deducted by hand was inside the lateness
        line, so its reason moves there. And the days were not kept at confirmation: a line they
        no longer add up to says that a day changed, not nothing. No amount changes here."""
        recorded = slip.retail_confirmed_figures or {}
        if slip.state != 'done' or 'statement_days' in recorded:
            return
        manual = days.filtered(lambda d: d._retail_manual_deduction_days())
        if 'retail_manual_day_days' not in recorded:
            details['LATE'] = [_("%(line)s (HR's decision, not lateness)", line=line)
                               for line in details['MANUAL']] + details['LATE']
        else:
            days -= manual
        missing = days.filtered('missing_punch') - manual
        absent = days.filtered(lambda d: d.state == 'absent') - missing - manual
        for code, behind in (('ABS', absent), ('MISSP', missing),
                             ('LATE', days - absent - missing)):
            amount = -sum(slip.line_ids.filtered(lambda l, c=code: l.code == c).mapped('total'))
            # A pound of tolerance: the older lines were rounded a day at a time.
            if amount - sum(behind.mapped('deduction_days')) * rate > 1:
                details[code].append(
                    _("A day behind this amount was changed after the payslip was confirmed"))

    def _statement_details(self, slip, days, rate, steps):
        """{line code: [what is behind it, one sentence each]}."""
        details = {}
        details['ABS'] = [
            _("%(date)s: absent, %(days)s day(s)", date=day.date, days="%g" % day.deduction_days)
            for day in days.filtered(lambda d: d.state == 'absent' and d.deduction_days)]
        late = []
        manual = days.filtered(lambda d: d._retail_manual_deduction_days())
        details['MANUAL'] = [
            _("%(date)s: %(days)s day(s) = %(amount)s - %(reason)s", date=day.date,
              days="%g" % day.deduction_days, amount="{:,.2f}".format(day.deduction_days * rate),
              reason=day.hr_decision_reason or '')
            for day in manual]
        if slip.retail_manual_day_brought:
            details['MANUAL'].append(_("%(amount)s brought from last month",
                                       amount="{:,.2f}".format(slip.retail_manual_day_brought)))
        if slip.retail_manual_day_carried:
            details['MANUAL'].append(_(
                "%(amount)s carried to next month: this month's pay does not cover it",
                amount="{:,.2f}".format(slip.retail_manual_day_carried)))
        for day in (days - manual).filtered(
                lambda d: not d.missing_punch and d.state != 'absent'
                and (d.late_minutes or d.deduction_days)):
            # The balance may cover a part of the minutes and the rest be deducted: both print.
            outcomes = []
            if day.permission_used:
                outcomes.append(
                    _("from the permission balance (%(minutes)s min)",
                      minutes=day.permission_minutes_charged)
                    if day.deduction_days or day.state == 'warning' else
                    _("from the permission balance (%(minutes)s min), nothing deducted",
                      minutes=day.permission_minutes_charged))
            if day.state == 'warning':
                outcomes.append(_("written warning, nothing deducted"))
            elif day.deduction_days:
                outcomes.append(_("%(step)s = %(amount)s", step=steps.get(day.deduction_step, ''),
                                  amount="{:,.2f}".format(day.deduction_days * rate)))
            outcome = " + ".join(outcomes) or _("within the grace period")
            late.append(
                _("%(date)s: %(minutes)s min late, %(outcome)s",
                  date=day.date, minutes=day.late_minutes, outcome=outcome) if day.late_minutes
                else _("%(date)s: left %(minutes)s min early, %(outcome)s",
                       date=day.date, minutes=day.early_leave_minutes, outcome=outcome))
        details['LATE'] = late
        details['MOTAMMEM'] = [
            _("%(date)s: %(minutes)s min not worked", date=day.date, minutes=day.motammem_minutes)
            for day in days.filtered('motammem_minutes')]
        details['MISSP'] = [
            _("%(date)s: %(outcome)s", date=day.date,
              outcome=_("warning") if not day.deduction_days else "%s = %s" % (
                  steps.get(day.deduction_step, ''),
                  "{:,.2f}".format(day.deduction_days * rate)))
            for day in days.filtered('missing_punch')]
        details['PEN'] = [
            "%s: %s - %s" % (charge.date, "{:,.2f}".format(charge.amount),
                             charge.reason or self._label(charge, 'reason_type'))
            for charge in slip.retail_charge_ids]
        details['ADV'] = [
            _("Advance of %(amount)s given on %(date)s, %(left)s still owed",
              amount="{:,.2f}".format(advance.amount), date=advance.date,
              left="{:,.2f}".format(advance.residual))
            for advance in slip.retail_advance_ids]
        adjustments = slip.retail_adjustment_ids
        details['ADJ_ADD'] = adjustments.filtered(
            lambda a: a.kind == 'addition' and a.addition_type not in ('bonus', 'incentive')
        ).mapped('reason')
        for code, addition_type in (('BONUS', 'bonus'), ('INCENTIVE', 'incentive')):
            details[code] = adjustments.filtered(
                lambda a, t=addition_type: a.kind == 'addition' and a.addition_type == t
            ).mapped('reason')
        details['HOLIDAY_CASH'] = [
            _("%(days)s day(s) of %(year)s: %(reason)s", days="%g" % request.days,
              year=request.year, reason=request.reason or "")
            for request in self.env['retail.holiday.cash.request'].sudo().search(
                [('payslip_id', '=', slip.id)]) or slip._retail_holiday_cash()]
        details['ADJ_DED'] = adjustments.filtered(lambda a: a.kind == 'deduction').mapped('reason')
        for code, xmlid in (('UNPAID', 'ar_leave.leave_type_unpaid'),
                            ('SICK', 'ar_leave.leave_type_sick')):
            details[code] = [
                _("%(start)s - %(end)s", start=leave.request_date_from, end=leave.request_date_to)
                for leave in slip._retail_leaves_in_period(xmlid).sorted('request_date_from')]
        difference = slip.retail_unpaid_month_days_difference
        if difference:
            details['UNPAID'].append(_("Month days difference: %(days)s",
                                       days="%+g" % difference))
        details['TRANSPORT'] = (
            ([slip.retail_transport_detail] if slip.retail_transport_detail else [])
            + [request.display_name for request in slip.retail_travel_ids])
        if slip.retail_overtime_hours:
            details['OT'] = [_("%(hours)s approved hour(s)",
                               hours="%g" % round(slip.retail_overtime_hours, 2))]
        return details

    def _report_values(self):
        """Everything the printed sheet shows, as plain data so the template only lays it out."""
        self.ensure_one()
        # Every company the reader belongs to, as the salaries beside them: by the companies
        # ticked in the switcher, the whole company's advances were head office's alone.
        charges = self.env['retail.salary.charge'].with_context(
            allowed_company_ids=self.env.user.company_ids.ids).search(
            self._charge_domain(), order='date, id')
        counted = charges.filtered(lambda c: c.state in COUNTED)
        pending = charges.filtered(lambda c: c.state in PENDING)

        branches = OrderedDict()
        for charge in counted:
            branch = self._branch_of(charge.department_id)
            entry = branches.setdefault(branch.id, {
                'name': branch.name or _("No branch"), 'people': OrderedDict(),
                'advance': 0.0, 'deduction': 0.0})
            # sudo for the name and the code only. The accountant may not read hr.employee -- Odoo
            # answers a plain user's fetch with an access error as soon as anything private is
            # prefetched -- yet the charge list already shows them these very names. The record
            # rule on the charges is what limits whose people appear here, and it has been applied.
            employee = charge.employee_id.sudo()
            person = entry['people'].setdefault(employee.id, {
                'code': employee.employee_code or '', 'name': employee.name,
                'advance': 0.0, 'deduction': 0.0, 'notes': []})
            person[charge.charge_type] += charge.amount
            entry[charge.charge_type] += charge.amount
            person['notes'].append({
                'kind': self._label(charge, 'charge_type'), 'amount': charge.amount,
                'reason': charge.reason or ''})

        rows_by_branch = []
        for entry in sorted(branches.values(), key=lambda e: e['name']):
            people = sorted(entry['people'].values(), key=lambda p: p['name'])
            for person in people:
                person['total'] = person['advance'] + person['deduction']
            rows_by_branch.append({
                'name': entry['name'], 'people': people,
                'advance': entry['advance'], 'deduction': entry['deduction'],
                'total': entry['advance'] + entry['deduction']})

        advance = sum(b['advance'] for b in rows_by_branch)
        deduction = sum(b['deduction'] for b in rows_by_branch)
        # The recorded deductions behind each person, for their own page in the full report.
        notes_by_code = {person['code']: person['notes']
                         for branch in rows_by_branch for person in branch['people']
                         if person['code']}
        payroll = self._payroll_values()
        return {
            'statements': self._statement_values(),
            # The employee's copy is in Arabic whoever prints it; None leaves the printer's own
            # language where Arabic is not installed.
            'statement_lang': next((code for code, _name in self.env['res.lang'].get_installed()
                                    if code.startswith('ar')), None),
            'notes_by_code': notes_by_code,
            'branches': rows_by_branch,
            'advance': advance,
            'deduction': deduction,
            'total': advance + deduction,
            # What the payslip has already taken versus what it is still going to: the accountant's
            # first question about the total is "is this in yet".
            'carried': sum(counted.filtered(lambda c: c.state == 'posted').mapped('amount')),
            'to_carry': sum(counted.filtered(lambda c: c.state == 'approved').mapped('amount')),
            'pending': [self._pending_line(charge) for charge in pending],
            'refused': len(charges.filtered(lambda c: c.state == 'refused')),
            'prepared_by': self.env.user.name,
            'printed_on': fields.Datetime.now(),
            'payroll': payroll,
            'spending': self._spending_values(counted, payroll),
            'approval': self._approval_values(),
            'scope': self._scope_label(),
        }

    def _spending_values(self, counted, payroll):
        """What the month cost the company, in the full report: the payroll's own cost (gross,
        the employer's insurance share and the income tax the company bears) plus the advances
        paid out in the period, which leave the till before any payslip recovers them."""
        self.ensure_one()
        if not payroll:
            return None
        totals = payroll['totals']
        advances = sum(counted.filtered(lambda c: c.charge_type == 'advance').mapped('amount'))
        rows = [
            (_("Salaries (gross)"), totals['gross']),
            (_("Employer's insurance share"), totals['employer_insurance']),
            (_("Income tax borne by the company"), totals['tax']),
            (_("Advances paid out in the period"), advances),
        ]
        return {'rows': rows, 'total': round(sum(amount for _label, amount in rows), 2)}

    def _scope_label(self):
        """What the sheet covers, in words; people only as a count beyond a handful -- the old
        sheet printed every name of the company in one paragraph under the title."""
        self.ensure_one()
        if self.scope_kind == 'employee':
            people = self.employee_ids.sudo()
            return ", ".join(people.mapped('name')) if len(people) <= 3 \
                else _("%(count)s employees", count=len(people))
        if self.scope_kind == 'department':
            return ", ".join(self.department_ids.sudo().mapped('name'))
        return _("All branches")

    def _expense_approvals(self):
        """The approvals this month's payroll went through, if the month has been closed.

        Closing the month raises one expense request for it (ar_payroll's close bridge); the
        accounts manager and the General Manager sign that request, and the printed report shows
        their signatures rather than empty boxes. The closes of the chosen branches, or of every
        branch; with none of the chosen ones closed, the company-wide close of the period.
        """
        self.ensure_one()
        closes = self.env['retail.attendance.month.close'].sudo().search([
            ('date_from', '=', self.date_from), ('date_to', '=', self.date_to),
            ('expense_approval_id', '!=', False),
        ])
        if self.department_ids:
            closes = closes.filtered(lambda c: c.department_id in self.department_ids) \
                or closes.filtered(lambda c: not c.department_id)
        elif self.scope_kind == 'employee':
            closes = closes.filtered(lambda c: not c.department_id)
        return closes.expense_approval_id

    def _approval_values(self):
        self.ensure_one()
        requests = self._expense_approvals().sudo()
        if not requests:
            return {'state': 'not_raised', 'label': _("Month not closed yet"),
                    'finance': False, 'finance_on': False, 'gm': False, 'gm_on': False,
                    'refused_by': False}
        # One sheet over several closes is approved when the last of them is.
        waiting = requests.filtered(lambda r: r.state != 'approved')
        request = waiting.sorted(lambda r: r.state != 'refused')[:1] or requests.sorted(
            lambda r: str(r.approved_gm_on or ''))[-1:]
        labels = dict(request._fields['state']._description_selection(self.env))
        return {
            'state': request.state,
            'label': _("%(done)s of %(all)s approved", done=len(requests - waiting),
                       all=len(requests)) if waiting and len(requests) > 1
            else labels.get(request.state, ''),
            'finance': request.approved_finance_by.name or False,
            'finance_on': request.approved_finance_on,
            'gm': request.approved_gm_by.name or False,
            'gm_on': request.approved_gm_on,
            'refused_by': request.decided_by.name if request.state == 'refused' else False,
        }

    def _pending_line(self, charge):
        branch = self._branch_of(charge.department_id)
        needs_signatures = charge.state == 'to_approve'
        labels = {charge.HR_APPROVER: _("HR"), charge.GM_APPROVER: _("General Manager"),
                  charge.OPS_APPROVER: _("Operations Manager")}
        return {
            'date': charge.date,
            'employee': charge.employee_id.sudo().name,
            'branch': branch.name or '',
            'kind': self._label(charge, 'charge_type'),
            'amount': charge.amount,
            'reason': charge.reason or '',
            'state': self._label(charge, 'state'),
            # Only a submitted charge asks for signatures, and only the ones it needs: HR always,
            # then the General Manager or the operations manager when a second one is asked. A
            # draft is still with the branch. A branch printing it sees HR's slot alone (see
            # _retail_visible_steps).
            'signatures': [
                (labels[group], charge[by_field.replace('_by', '_on')])
                for group, by_field in charge._retail_visible_steps()
            ] if needs_signatures else [],
        }

    # ------------------------------------------------------------------ buttons

    def action_print(self):
        self.ensure_one()
        # config=False: for an administrator whose company has no document layout chosen, Odoo
        # answers a report action with the layout wizard instead. This sheet is laid out by the
        # plain internal layout and never uses the company letterhead, so that wizard would only
        # stand between the accountant and the page.
        return self.env.ref('ar_payroll.action_report_salary_charge_monthly').report_action(
            self, config=False)

    def action_preview(self):
        """The same sheet on screen, for checking it before it is printed or when the PDF engine is
        unavailable -- the browser prints it too."""
        action = self.action_print()
        action['report_type'] = 'qweb-html'
        return action

    def action_view_pending(self):
        """The charges the sheet lists as waiting, opened as records so that whoever holds the
        missing signature can give it. The report says what is stuck; this is the way out."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Awaiting approval"),
            'res_model': 'retail.salary.charge',
            'view_mode': 'list,form',
            'domain': self._charge_domain() + [('state', 'in', PENDING)],
        }

    def action_view_records(self):
        """The records behind the totals, grouped by person."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Deductions and Advances"),
            'res_model': 'retail.salary.charge',
            'view_mode': 'list,form',
            'domain': self._charge_domain(),
            'context': {'search_default_by_employee': 1},
        }


class ReportSalaryChargeMonthly(models.AbstractModel):
    _name = 'report.ar_payroll.report_salary_charge_monthly'
    _description = "Monthly Deductions and Advances Report Values"

    @api.model
    def _get_report_values(self, docids, data=None):
        wizards = self.env['retail.salary.charge.report'].browse(docids)
        return {
            'doc_ids': wizards.ids,
            'doc_model': 'retail.salary.charge.report',
            'docs': wizards,
            'sheets': {wizard.id: wizard._report_values() for wizard in wizards},
        }
