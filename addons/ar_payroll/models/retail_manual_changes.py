"""What somebody changed by hand, shown again when the payroll is closed.

: every deduction HR took
off and every overtime day somebody lowered, beside who did it, when and why, on the payslip and on
the month's payroll run, each in its own colour -- the deduction taken off blue, the overtime
changed amber, a deduction put back red. Shown, not asked: nothing here holds the payslips.

Read as the system and written out as a table, so a payroll officer who cannot open attendance
records still sees every change on the payslips he pays.
"""
from collections import defaultdict

from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.tools import format_date, format_datetime

from .hr_version import HrVersion

PAY_READERS = HrVersion._PAY_READERS


class RetailDeductionWaiverShown(models.Model):
    _inherit = 'retail.deduction.waiver'
    # Its «الفروع» side panel lists every branch (ar_hr, retail_branch_panel).
    _retail_branch_panel_fields = ('department_id',)

    department_id = fields.Many2one(
        'hr.department', related='day_id.department_id', store=True, string="Branch",
        index=True)
    kind = fields.Selection(related='day_id.retail_kind', string="Deduction")
    amount = fields.Monetary(
        string="Value", compute='_compute_amount', currency_field='currency_id',
        groups=PAY_READERS, help="The days taken off at the employee's daily wage.")
    currency_id = fields.Many2one('res.currency', related='employee_id.company_id.currency_id')

    @api.depends('days_waived', 'employee_id')
    def _compute_amount(self):
        for waiver in self:
            rate = waiver.employee_id.sudo().version_id.retail_daily_rate or 0.0
            waiver.amount = round((waiver.days_waived or 0.0) * rate, 2)


class HrAttendanceChangeShown(models.Model):
    _inherit = 'hr.attendance'

    retail_overtime_cut_amount = fields.Monetary(
        string="Value Taken Off", compute='_compute_retail_overtime_cut_amount',
        currency_field='retail_overtime_currency_id', groups=PAY_READERS)

    def _retail_overtime_adjust(self, hours, reason):
        """An open payslip already holding these hours shows the new figure at once."""
        result = super()._retail_overtime_adjust(hours, reason)
        record = self.sudo()
        if record.retail_shift_day:
            self.env['hr.payslip'].sudo().search([
                ('employee_id', '=', record.employee_id.id), ('state', 'in', ('draft', 'verify')),
                ('date_to', '>=', record.retail_shift_day),
            ])._retail_recompute_lines()
        return result

    def _compute_retail_overtime_cut_amount(self):
        for attendance in self:
            record = attendance.sudo()
            cut = (record.retail_overtime_calculated_hours or 0.0) \
                - (record.retail_overtime_hours or 0.0)
            attendance.retail_overtime_cut_amount = round(
                max(cut, 0.0) * (record.retail_overtime_rate or 0.0), 2) \
                if record.retail_overtime_adjusted else 0.0


class HrPayslipManualChanges(models.Model):
    _inherit = 'hr.payslip'

    retail_manual_waiver_count = fields.Integer(
        compute='_compute_retail_manual_changes', string="Deductions Taken Off")
    retail_manual_overtime_count = fields.Integer(
        compute='_compute_retail_manual_changes', string="Overtime Days Changed")
    retail_manual_changes_html = fields.Html(
        compute='_compute_retail_manual_changes', sanitize=False,
        string="Changed by Hand")

    # ------------------------------------------------------------------ what changed

    def _retail_manual_waivers(self):
        """The waivers on days these payslips cover, standing or put back, oldest first."""
        Waiver = self.env['retail.deduction.waiver'].sudo()
        found = Waiver
        periods = defaultdict(list)
        for slip in self:
            if slip.employee_id and slip.date_from and slip.date_to:
                periods[(slip.date_from, slip.date_to)].append(slip.employee_id.id)
        for (date_from, date_to), employees in periods.items():
            found |= Waiver.search([('employee_id', 'in', employees),
                                    ('date', '>=', date_from), ('date', '<=', date_to)])
        return found.sorted(lambda w: (w.employee_id.name or '', w.date, w.id))

    def _retail_manual_overtime(self):
        """The overtime days somebody changed: those inside these payslips' months, and those
        an earlier month left that these payslips paid."""
        Attendance = self.env['hr.attendance'].sudo()
        found = Attendance
        periods = defaultdict(list)
        for slip in self:
            if slip.employee_id and slip.date_from and slip.date_to:
                periods[(slip.date_from, slip.date_to)].append(slip.employee_id.id)
        for (date_from, date_to), employees in periods.items():
            found |= Attendance.search([
                ('employee_id', 'in', employees), ('retail_overtime_adjusted', '=', True),
                ('retail_shift_day', '>=', date_from),
                ('retail_shift_day', '<=', date_to)])
        if self.ids:
            found |= Attendance.search([('retail_overtime_adjusted', '=', True),
                                        ('retail_payslip_id', 'in', self.ids)])
        return found.sorted(lambda a: (a.employee_id.name or '', a.retail_shift_day, a.id))

    @api.depends('employee_id', 'date_from', 'date_to')
    def _compute_retail_manual_changes(self):
        for slip in self:
            waivers = slip._retail_manual_waivers()
            overtime = slip._retail_manual_overtime()
            slip.retail_manual_waiver_count = len(waivers.filtered(
                lambda w: w.state == 'confirmed'))
            slip.retail_manual_overtime_count = len(overtime)
            # One person's payslip: the person and the branch are the payslip's own.
            slip.retail_manual_changes_html = self._retail_manual_changes_table(
                waivers, overtime, people=False) if (waivers or overtime) else False

    # ------------------------------------------------------------------ the table

    def _retail_reads_pay(self):
        user = self.env.user
        return self.env.su or any(user.has_group(group) for group in PAY_READERS.split(','))

    @api.model
    def _retail_waiver_kind(self, waiver, kinds):
        """What the deduction taken off was: late, left early, both, or a forgotten punch."""
        day = waiver.day_id
        if waiver.kind == 'lateness':
            sides = day._retail_ladder_sides()
            if sides == 'both':
                return _("Late and left early")
            if sides == 'early':
                return _("Left early")
            return _("Late")
        return kinds.get(waiver.kind, '') or ''

    @api.model
    def _retail_money(self, value):
        return "{:,.2f}".format(value or 0.0)

    @api.model
    def _retail_hours(self, hours):
        minutes = round((hours or 0.0) * 60)
        return "%d:%02d" % (minutes // 60, minutes % 60)

    @api.model
    def _retail_manual_changes_table(self, waivers, overtime, people=True):
        """Two tables, the deductions taken off and the overtime changed, as HTML; with the
        person and the branch on each row when they cover more than one payslip."""
        money = self._retail_reads_pay()
        kinds = dict(self.env['retail.attendance.day']._fields['retail_kind']
                     ._description_selection(self.env))
        cell = lambda value, cls='text-nowrap': Markup('<td class="%s">%s</td>') % (cls, value)
        head = lambda labels: Markup('<thead><tr>%s</tr></thead>') % Markup('').join(
            Markup('<th>%s</th>') % label for label in labels)
        when = lambda moment: format_datetime(self.env, moment, dt_format='dd/MM HH:mm') \
            if moment else ''
        parts = []
        if waivers:
            standing = waivers.filtered(lambda w: w.state == 'confirmed')
            title = _("Deductions taken off: %(count)s", count=len(standing))
            if money:
                title += " · " + self._retail_money(sum(standing.mapped('amount')))
            labels = ([_("Employee"), _("Branch")] if people else []) \
                + [_("Day"), _("Deduction"), _("Days")]
            if money:
                labels.append(_("Value"))
            labels += [_("Taken off by"), _("On"), _("Reason"), _("On the payslip")]
            rows = []
            for waiver in waivers:
                if waiver.state == 'confirmed':
                    row_class, status = 'table-info', Markup(
                        '<span class="fw-bold text-info text-nowrap">%s</span>') % _("Off the payslip")
                elif waiver.state == 'refused':
                    row_class = ''
                    status = Markup('<span class="fw-bold text-danger text-nowrap">%s</span>'
                                    '<div class="small text-danger">%s</div>') % (
                        _("Back on the payslip"),
                        _("%(who)s, %(when)s: %(note)s", who=waiver.decided_by_id.name or '',
                          when=when(waiver.decided_on), note=waiver.gm_note or ''))
                else:
                    row_class, status = 'table-warning', Markup(
                        '<span class="fw-bold text-warning text-nowrap">%s</span>') % _("Waiting")
                values = ([escape(waiver.employee_id.name or ''),
                           escape(waiver.department_id.name or '')] if people else []) + [
                          escape(format_date(self.env, waiver.date)),
                          escape(self._retail_waiver_kind(waiver, kinds)),
                          escape("%g" % (waiver.days_waived or 0.0))]
                if money:
                    values.append(escape(self._retail_money(waiver.amount)))
                values += [escape(waiver.waived_by.name or ''), escape(when(waiver.waived_on))]
                rows.append(Markup('<tr class="%s">%s%s%s</tr>') % (
                    row_class, Markup('').join(cell(value) for value in values),
                    cell(escape(waiver.reason or ''), ''), cell(status, '')))
            parts.append(Markup(
                '<h5 class="mt-2 text-info"><i class="fa fa-eraser me-1" title="%s"></i>%s</h5>'
                '<table class="table table-sm table-bordered o_rc_manual_waivers">%s<tbody>%s'
                '</tbody></table>') % (title, title, head(labels), Markup('').join(rows)))
        if overtime:
            title = _("Overtime changed: %(count)s day(s)", count=len(overtime))
            if money:
                title += " · " + self._retail_money(
                    sum(overtime.mapped('retail_overtime_cut_amount')))
            labels = ([_("Employee"), _("Branch")] if people else []) \
                + [_("Day"), _("Was"), _("Now")]
            if money:
                labels.append(_("Value taken off"))
            labels += [_("Changed by"), _("On"), _("Reason")]
            rows = []
            for attendance in overtime:
                branch = attendance.retail_day_id.department_id \
                    or attendance.employee_id.department_id
                values = ([escape(attendance.employee_id.name or ''), escape(branch.name or '')]
                          if people else []) + [
                          escape(format_date(self.env, attendance.retail_shift_day)),
                          escape(self._retail_hours(
                              attendance.retail_overtime_calculated_hours)),
                          Markup('<b>%s</b>') % self._retail_hours(
                              attendance.retail_overtime_hours)]
                if money:
                    values.append(escape(self._retail_money(
                        attendance.retail_overtime_cut_amount)))
                values += [escape(attendance.retail_overtime_adjusted_by.name or ''),
                           escape(when(attendance.retail_overtime_adjusted_on))]
                rows.append(Markup('<tr class="table-warning">%s%s</tr>') % (
                    Markup('').join(cell(value) for value in values),
                    cell(escape(attendance.retail_overtime_adjustment_reason or ''), '')))
            parts.append(Markup(
                '<h5 class="mt-3 text-warning"><i class="fa fa-pencil me-1" title="%s"></i>%s</h5>'
                '<table class="table table-sm table-bordered o_rc_manual_overtime">%s<tbody>%s'
                '</tbody></table>') % (title, title, head(labels), Markup('').join(rows)))
        return Markup('').join(parts)


class HrPayslipRunManualChanges(models.Model):
    _inherit = 'hr.payslip.run'

    retail_manual_summary = fields.Char(
        compute='_compute_retail_manual_changes', string="Changed by Hand This Month")
    retail_manual_changes_html = fields.Html(
        compute='_compute_retail_manual_changes', sanitize=False,
        string="Changed by Hand")

    @api.depends('slip_ids')
    def _compute_retail_manual_changes(self):
        Payslip = self.env['hr.payslip']
        for run in self:
            slips = run.slip_ids.sudo()
            waivers = slips._retail_manual_waivers()
            overtime = slips._retail_manual_overtime()
            standing = waivers.filtered(lambda w: w.state == 'confirmed')
            back = waivers.filtered(lambda w: w.state == 'refused')
            summary = []
            if standing:
                text = _("%(count)s deduction(s) taken off", count=len(standing))
                if Payslip._retail_reads_pay():
                    text += " (%s)" % Payslip._retail_money(sum(standing.mapped('amount')))
                summary.append(text)
            if back:
                summary.append(_("%(count)s put back on the payslip", count=len(back)))
            if overtime:
                summary.append(_("%(count)s overtime day(s) changed", count=len(overtime)))
            run.retail_manual_summary = " · ".join(summary) or False
            run.retail_manual_changes_html = Payslip._retail_manual_changes_table(
                waivers, overtime) if (waivers or overtime) else False
