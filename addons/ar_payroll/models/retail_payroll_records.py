"""The three small records the payslip keeps beside its lines.

Each exists so that a figure somebody changed by hand, or a sum taken in parts, has an author, a
date and a reason behind it -- the question an employee asks first is "who did this, and why".
"""
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError


def refuse_own_pay(env, employees, message):
    """Nobody changes their own pay, whatever role they hold: the rule salary charges, leave,
    overtime, permissions and absence reviews already keep. An adjustment, a
    waiver or an excluded line on your own payslip raised your own net with nobody else's eyes on
    it, the General Manager seeing only a total afterwards. The superuser is a
    server-side caller acting for nobody."""
    if not env.su and env.user in employees.sudo().user_id:
        raise UserError(message)


class RetailAdvanceRepayment(models.Model):
    """One instalment of an advance, taken by one confirmed payslip.

    A record per instalment rather than a running total on the advance: a payslip can be cancelled
    after it was confirmed, and its instalment has to come back off with it. A total that was only
    ever added to cannot say which payslip put which part of it there.
    """
    _name = 'retail.advance.repayment'
    _description = "Advance Instalment Repaid"
    _order = 'date desc, id desc'

    advance_id = fields.Many2one(
        'retail.salary.charge', required=True, ondelete='cascade', index=True,
        domain=[('charge_type', '=', 'advance')])
    payslip_id = fields.Many2one('hr.payslip', ondelete='set null', index=True, readonly=True)
    # Restrict rather than cascade: a cascade in the database would drop the repayment without
    # the advance hearing of it, and the advance would go on reading as repaid. The settlement
    # removes its own repayments, through the ORM, whenever it stops being settled.
    settlement_id = fields.Many2one(
        'retail.final.settlement', ondelete='restrict', index='btree_not_null', readonly=True,
        help="The end-of-service settlement that recovered what was left of the advance.")
    employee_id = fields.Many2one(related='advance_id.employee_id', store=True)
    date = fields.Date(required=True)
    amount = fields.Monetary(required=True)
    currency_id = fields.Many2one(related='advance_id.currency_id')

    # One instalment per advance per payslip. A confirm that is retried -- a serialization
    # failure, or Confirm All racing a single confirm -- booked the instalment twice, and the
    # advance read as repaid faster than anybody was paid less.
    _one_instalment_per_payslip = models.UniqueIndex(
        "(advance_id, payslip_id) WHERE payslip_id IS NOT NULL",
        "This payslip has already taken its instalment of this advance.",
    )


class RetailPayslipAdjustment(models.Model):
    """A figure HR adds to or takes off one payslip by hand, with the reason written down.

    The computed lines are never edited in place: an edited line is overwritten the next time the
    payslip is recomputed, and a number changed without a trace is the one nobody can explain to the
    employee later. An addition counts toward the gross and is taxed like pay; a deduction is taken
    after the gross.
    """
    _name = 'retail.payslip.adjustment'
    _description = "Manual Payslip Adjustment"
    _order = 'id'

    payslip_id = fields.Many2one('hr.payslip', required=True, ondelete='cascade', index=True)
    kind = fields.Selection(
        [('addition', "Addition"), ('deduction', "Deduction")],
        required=True, default='addition')
    # The payroll sheet has a column for each, so an addition says which it is.
    addition_type = fields.Selection(
        [('bonus', "Bonus"), ('incentive', "Incentives"),
         ('settlement', "Settlement for an earlier month"), ('other', "Other")],
        string="Type", default='other',
        help="A bonus and incentives each have their own line on the payslip; a settlement "
             "corrects an earlier month and says which one.")
    for_month = fields.Date(
        string="For the Month Of",
        help="A settlement: any day in the financial month it corrects.")
    amount = fields.Monetary(required=True)
    reason = fields.Char(required=True)
    currency_id = fields.Many2one(related='payslip_id.retail_currency_id')

    @api.constrains('kind', 'addition_type', 'for_month')
    def _check_settlement_month(self):
        for adjustment in self:
            if adjustment.kind == 'addition' and adjustment.addition_type == 'settlement' \
                    and not adjustment.for_month:
                raise UserError(_("A settlement says which month it corrects."))

    @api.constrains('amount')
    def _check_amount(self):
        for adjustment in self:
            if adjustment.amount <= 0:
                raise UserError(_(
                    "An adjustment is a positive amount; choose Addition or Deduction for which "
                    "way it goes."))

    @api.model_create_multi
    def create(self, vals_list):
        adjustments = super().create(vals_list)
        adjustments._retail_touch_payslips()
        return adjustments

    def write(self, values):
        # The payslip it leaves as well as the one it moves to: either way an own net changes.
        self._retail_check_not_own()
        left = self.env['hr.payslip']
        if 'payslip_id' in values:
            leaving = self.filtered(lambda a: a.payslip_id.id != values['payslip_id'])
            # The check after the write sees only the payslip it moves to. Moved off a confirmed
            # one, the record behind a paid line would vanish while the line stayed paid.
            for adjustment in leaving:
                if adjustment.payslip_id.state not in ('draft', 'verify'):
                    raise UserError(_(
                        "This adjustment is part of %(payslip)s, which is already confirmed, so "
                        "it stays there. Enter the correction as a new adjustment on the open "
                        "payslip instead.", payslip=adjustment.payslip_id.display_name))
            leaving._retail_check_open()
            left = leaving.payslip_id
        result = super().write(values)
        self._retail_touch_payslips()
        # The payslip it left stops counting it too.
        (left - self.payslip_id)._retail_recompute_lines()
        return result

    def unlink(self):
        payslips = self.payslip_id
        self._retail_check_open()
        result = super().unlink()
        payslips._retail_recompute_lines()
        return result

    def _retail_check_not_own(self):
        refuse_own_pay(self.env, self.payslip_id.employee_id, _(
            "This is your own payslip; another HR officer enters adjustments on it."))

    def _retail_check_open(self):
        if any(p.state not in ('draft', 'verify') for p in self.payslip_id):
            raise UserError(_("A confirmed or cancelled payslip can no longer be adjusted."))
        self._retail_check_not_own()
        # The approver was sent this payslip's net; an adjustment made while it waits would be
        # confirmed without anybody having seen it.
        if not self.env.su and any(p.retail_gm_state == 'pending' for p in self.payslip_id):
            raise UserError(_("This payslip is waiting for approval. Have it refused, adjust it, "
                              "then send it again."))
        if not self.env.su and self.env['retail.final.settlement'].sudo().search_count([
                ('final_payslip_id', 'in', self.payslip_id.ids), ('gm_state', '=', 'pending')]):
            raise UserError(_("This payslip is the final month of a settlement waiting for "
                              "approval. Have it refused, adjust it, then send it again."))

    def _retail_touch_payslips(self):
        self._retail_check_open()
        for adjustment in self:
            adjustment.payslip_id.message_post(body=_(
                "%(kind)s of %(amount).2f entered by %(who)s: %(reason)s",
                kind=dict(self._fields['kind']._description_selection(self.env))[adjustment.kind],
                amount=adjustment.amount, who=self.env.user.name, reason=adjustment.reason))
        self.payslip_id._retail_recompute_lines()


class RetailDeductionWaiver(models.Model):
    """HR taking one day's attendance deduction off a payslip, with the reason on record.

    Never deleted and never edited: the waiver is the record that the rule produced a deduction
    and a named person decided it should not be taken. The day itself keeps the rule's verdict,
    and only the payslip stops counting it.

    It takes effect at once: waiting on a confirmation held HR's correction
    back for a figure the General Manager had not disputed. He is TOLD instead -- every waiver
    reaches him the moment it is made, naming who waived what and why -- so nothing is hidden and
    nothing waits. He can still refuse one, which puts the deduction back.
    """
    _name = 'retail.deduction.waiver'
    _description = "Attendance Deduction Waived"
    _order = 'id desc'

    day_id = fields.Many2one(
        'retail.attendance.day', required=True, ondelete='cascade', index=True,
        readonly=True)
    employee_id = fields.Many2one(related='day_id.employee_id', store=True)
    date = fields.Date(related='day_id.date', store=True)
    days_waived = fields.Float(digits=(16, 4), readonly=True)
    reason = fields.Text(required=True, readonly=True)
    waived_by = fields.Many2one('res.users', readonly=True, default=lambda self: self.env.user)
    waived_on = fields.Datetime(readonly=True, default=fields.Datetime.now)
    # 'confirmed' from the start: the correction lands on the payslip at once and the General
    # Manager is told. 'pending' stays as a state because waivers made while he was asked first may
    # still be waiting for him.
    state = fields.Selection([('pending', "Waiting for approval"), ('confirmed', "Confirmed"),
                              ('refused', "Refused")], default='confirmed', required=True,
                             readonly=True, index=True)
    decided_by_id = fields.Many2one('res.users', string="Decided by", readonly=True)
    decided_on = fields.Datetime(string="Decided on", readonly=True)
    gm_note = fields.Text(string="GM's note", readonly=True)

    _one_waiver_per_day = models.Constraint(
        'unique (day_id)', "This day's deduction has already been waived.")

    @api.model_create_multi
    def create(self, vals_list):
        # Whoever decides HR's work, as for every act of HR's own: not somebody who holds HR's
        # group only to watch.
        if not (self.env.su or self.env.user._retail_decides_hr_work()):
            raise UserError(_("Only HR can waive an attendance deduction."))
        Day = self.env['retail.attendance.day'].sudo()
        refuse_own_pay(self.env, Day.browse([v.get('day_id') for v in vals_list]).employee_id,
                       _("Your own deduction is waived by another HR officer."))
        if not self.env.su:
            # Lateness, leaving early and a forgotten punch only.
            Day.browse([v.get('day_id') for v in vals_list])._retail_check_waivable_kind()
        for values in vals_list:
            if not (values.get('reason') or '').strip():
                raise UserError(_("Write the reason for waiving this deduction first."))
            values['waived_by'] = self.env.uid
            values['waived_on'] = fields.Datetime.now()
            values['days_waived'] = Day.browse(values.get('day_id')).deduction_days
            values['state'] = 'confirmed'
        waivers = super().create(vals_list)
        for waiver in waivers:
            waiver._retail_check_payslip_open()
        waivers._retail_apply()
        if len(waivers) > 1:
            # Many at once from the table of deductions that may go: one message naming them all,
            # rather than one a day on the General Manager's phone.
            self.env['res.users']._retail_tell_general_manager(
                _("Retail Chain · deductions were waived"),
                _("%(hr)s waived %(count)s deductions (%(days)s days in all), each for a full "
                  "shift worked: %(who)s. They are off the payslips already; refuse any of them "
                  "here to put it back.",
                  hr=self.env.user.name, count=len(waivers),
                  days=round(sum(waivers.mapped('days_waived')), 2),
                  who=", ".join("%s %s" % (w.employee_id.sudo().name, w.date) for w in waivers)),
                action='ar_payroll.action_deduction_waiver_pending')
            return waivers
        for waiver in waivers:
            # Told, not asked: the payslip has already stopped counting the day when this
            # arrives, and the message says so rather than asking for a decision.
            self.env['res.users']._retail_tell_general_manager(
                _("Retail Chain · a deduction was waived"),
                _("%(hr)s waived %(name)s's %(days)s-day deduction of %(date)s: %(reason)s. It "
                  "is off the payslip already; refuse it here to put it back.",
                  hr=self.env.user.name, name=waiver.employee_id.sudo().name,
                  days=waiver.days_waived, date=waiver.date, reason=waiver.reason),
                action='ar_payroll.action_deduction_waiver_pending')
        return waivers

    def _retail_covering_payslips(self):
        day = self.day_id
        return self.env['hr.payslip'].sudo().search([
            ('employee_id', '=', day.employee_id.id),
            ('date_from', '<=', day.date), ('date_to', '>=', day.date),
            ('state', 'not in', ('cancel',)),
        ])

    def _retail_check_payslip_open(self):
        if self._retail_covering_payslips().filtered(lambda p: p.state == 'done'):
            raise UserError(_(
                "The payslip covering %(date)s is already confirmed, so its deduction can no "
                "longer be waived there. Record the correction on next month's payslip "
                "instead.", date=self.day_id.date))

    def _retail_apply(self):
        Day = self.env['retail.attendance.day']
        for waiver in self:
            day = waiver.day_id
            if day.missing_punch:
                # A waived forgotten punch leaves the month's ladder, and one put back joins it
                # again: the forgotten punches after it are judged again, from the next day on
                # (the rejudge starts the day before the one it is given).
                Day._retail_rejudge_from(day.employee_id, day.date + timedelta(days=2))
            covering = waiver._retail_covering_payslips()
            for payslip in covering:
                payslip.message_post(body=_(
                    "%(who)s waived the %(days)s-day deduction of %(date)s: %(reason)s",
                    who=waiver.waived_by.name, days=day.deduction_days, date=day.date,
                    reason=waiver.reason))
            covering._retail_recompute_lines()

    def _check_approver(self):
        """A waiver still waiting, and the refusal of one, are HR's to decide
, as they were
        the General Manager's before: whoever decides HR's work, never on their own deduction."""
        if not (self.env.su or self.env.user._retail_decides_hr_work()):
            raise UserError(_("Only HR confirms or refuses a waived deduction."))
        refuse_own_pay(self.env, self.employee_id,
                       _("Your own deduction is waived or refused by another HR officer."))

    def action_confirm(self):
        self._check_approver()
        pending = self.filtered(lambda w: w.state == 'pending')
        for waiver in pending:
            waiver._retail_check_payslip_open()
        pending.sudo().with_context(retail_waiver_decision=True).write({
            'state': 'confirmed', 'decided_by_id': self.env.uid,
            'decided_on': fields.Datetime.now()})
        pending._retail_apply()
        return True

    def action_refuse(self):
        self._check_approver()
        # A waiver is in effect from the moment it is made, so refusing one is what puts the
        # deduction back -- on anything not already refused.
        return self.env['retail.gm.refuse.wizard']._open_for_approver(
            self.filtered(lambda w: w.state != 'refused'))

    def _retail_gm_refuse(self, note):
        self._check_approver()
        standing = self.filtered(lambda w: w.state != 'refused')
        for waiver in standing:
            waiver._retail_check_payslip_open()
        standing.sudo().with_context(retail_waiver_decision=True).write({
            'state': 'refused', 'decided_by_id': self.env.uid,
            'decided_on': fields.Datetime.now(), 'gm_note': note or False})
        # The payslip counted the day again the moment the waiver stopped applying.
        standing._retail_apply()
        Wizard = self.env['retail.gm.refuse.wizard']
        for waiver in standing:
            Wizard._tell_requester(waiver.waived_by, _(
                "waiving %(name)s's deduction of %(date)s", name=waiver.employee_id.sudo().name,
                date=waiver.date), note)

    def write(self, values):
        if not self.env.context.get('retail_waiver_decision'):
            raise UserError(_("A waiver is a record of what was decided and cannot be changed."))
        return super().write(values)

    def unlink(self):
        if not self.env.su:
            raise UserError(_("A waiver is a record of what was decided and cannot be deleted."))
        return super().unlink()


class RetailDeductionWaiveWizard(models.TransientModel):
    _name = 'retail.deduction.waive.wizard'
    _description = "Waive an Attendance Deduction"

    day_id = fields.Many2one('retail.attendance.day', required=True, readonly=True)
    reason = fields.Text(required=True)

    # The day as HR decides on it: who, which shift, when they came and went, what was deducted, and
    # how much of the shift's length they were there.
    employee_id = fields.Many2one(related='day_id.employee_id')
    date = fields.Date(related='day_id.date')
    shift_type_id = fields.Many2one(related='day_id.shift_type_id')
    expected_start = fields.Datetime(related='day_id.expected_start')
    expected_end = fields.Datetime(related='day_id.expected_end')
    actual_check_in = fields.Datetime(related='day_id.actual_check_in')
    actual_check_out = fields.Datetime(related='day_id.actual_check_out')
    late_minutes = fields.Integer(related='day_id.late_minutes')
    deduction_days = fields.Float(related='day_id.deduction_days')
    present_hours = fields.Float(related='day_id.present_hours')
    expected_hours = fields.Float(related='day_id.expected_hours')
    full_shift_worked = fields.Boolean(related='day_id.full_shift_worked')
    shift_covered = fields.Float(
        compute='_compute_shift_covered', string="Of the Shift's Length",
        help="The time present against the length of the shift, at most a hundred percent.")

    @api.depends('present_hours', 'expected_hours')
    def _compute_shift_covered(self):
        for wizard in self:
            wizard.shift_covered = min(100.0, 100.0 * wizard.present_hours / wizard.expected_hours) \
                if wizard.expected_hours else 0.0

    def action_waive(self):
        self.ensure_one()
        self.env['retail.deduction.waiver'].create({
            'day_id': self.day_id.id, 'reason': self.reason})
        return {'type': 'ir.actions.act_window_close'}


class RetailPayslipLineExclusion(models.Model):
    """HR excluding one figure on an open payslip -- the employee's insurance share, the one
    deduction with no record of its own to refuse or waive the way a recorded deduction or an
    attendance day already do.

    Tax was excludable here too, when it stopped being a deduction from net at
    all: it is the company's own liability now, shown for information beside SIER and never part
    of what the employee is paid, so there is nothing left on it to exclude.

    Never deleted and never edited, the same as a deduction waiver: the exclusion is the record
    that a named person decided this figure should not be taken this month, and why. The figure
    itself is still computed normally -- the insurance base -- only the amount actually charged
    on the net is held back, and it is added back onto the net exactly once.
    """
    _name = 'retail.payslip.line.exclusion'
    _description = 'Payslip Line Exclusion'
    _order = 'id desc'

    payslip_id = fields.Many2one('hr.payslip', required=True, ondelete='cascade', index=True)
    # Not a Selection: HrPayslip._RETAIL_EXCLUDABLE_FIGURES is what actually reads a code, and
    # the constraint below reads it too, so a typo -- or a figure that was never excludable, like
    # TAX now -- is refused, not silently ignored.
    code = fields.Char(required=True, string="Line")
    reason = fields.Text(required=True)
    excluded_by = fields.Many2one('res.users', readonly=True, default=lambda self: self.env.user)
    excluded_on = fields.Datetime(readonly=True, default=fields.Datetime.now)

    _one_exclusion_per_line = models.Constraint(
        'unique (payslip_id, code)', "This line is already excluded on this payslip.")

    @api.constrains('code')
    def _check_code(self):
        known = self.env['hr.payslip']._RETAIL_EXCLUDABLE_FIGURES
        for exclusion in self:
            if exclusion.code not in known:
                raise UserError(_(
                    "%(code)s cannot be excluded from a payslip.", code=exclusion.code))

    @api.model_create_multi
    def create(self, vals_list):
        if not (self.env.user.has_group('hr.group_hr_user') or self.env.su):
            raise UserError(_("Only HR can exclude a line from a payslip."))
        refuse_own_pay(
            self.env,
            self.env['hr.payslip'].sudo().browse([v.get('payslip_id') for v in vals_list]).employee_id,
            _("A line on your own payslip is excluded by another HR officer."))
        for values in vals_list:
            if not (values.get('reason') or '').strip():
                raise UserError(_("Write the reason for excluding this line first."))
            payslip = self.env['hr.payslip'].browse(values.get('payslip_id'))
            if payslip.state not in ('draft', 'verify'):
                raise UserError(_(
                    "%(payslip)s is already confirmed, so a line on it can no longer be "
                    "excluded.", payslip=payslip.display_name))
        exclusions = super().create(vals_list)
        for exclusion in exclusions:
            exclusion.payslip_id.message_post(body=_(
                "%(who)s excluded the %(code)s line: %(reason)s",
                who=self.env.user.name, code=exclusion.code, reason=exclusion.reason))
        exclusions.payslip_id._retail_recompute_lines()
        return exclusions

    def write(self, values):
        raise UserError(_("An exclusion is a record of what was decided and cannot be changed."))

    def unlink(self):
        if not self.env.su:
            raise UserError(_("An exclusion is a record of what was decided and cannot be deleted."))
        return super().unlink()


class RetailPayslipLineExclusionWizard(models.TransientModel):
    _name = 'retail.payslip.line.exclusion.wizard'
    _description = "Exclude a Payslip Line"

    payslip_id = fields.Many2one('hr.payslip', required=True, readonly=True)
    code = fields.Char(required=True, readonly=True)
    line_name = fields.Char(readonly=True)
    reason = fields.Text(required=True)

    def action_exclude(self):
        self.ensure_one()
        self.env['retail.payslip.line.exclusion'].create({
            'payslip_id': self.payslip_id.id, 'code': self.code, 'reason': self.reason})
        return {'type': 'ir.actions.act_window_close'}


class RetailPayslipLineDetail(models.TransientModel):
    """What opens behind one deduction line: every record behind it, and under them the rule.

    Every warning is listed as well as every deduction, because the question an employee asks --
    "why was this taken" -- starts at the first warning, not at the day money came off.
    """
    _name = 'retail.payslip.line.detail'
    _description = "Payslip Line Detail"

    line_id = fields.Many2one('hr.payslip.line', readonly=True)
    # The payslip and the line's code as well as the line: a waiver or an exclusion made from this
    # screen recomputes the payslip, which replaces its lines, and «On the Payslip» kept the figure
    # from before. It is read from what the payslip carries now.
    payslip_id = fields.Many2one('hr.payslip', readonly=True)
    code = fields.Char(readonly=True)
    name = fields.Char(readonly=True)
    employee_id = fields.Many2one('hr.employee', readonly=True)
    date_from = fields.Date(readonly=True)
    date_to = fields.Date(readonly=True)
    daily_rate = fields.Float(digits=(16, 4), readonly=True)
    total = fields.Float(readonly=True, compute='_compute_total')
    legal_reference = fields.Text(readonly=True)
    day_ids = fields.Many2many(
        'retail.attendance.day', readonly=True, string="Days",
        help="Deducted days only. Days the permission balance covered are shown separately, "
             "above, at owner's request (2026-09-26): the balance is read first, the cost second.")
    charge_ids = fields.Many2many('retail.salary.charge', readonly=True, string="Entries")
    show_days = fields.Boolean(readonly=True)
    # In place of the days, on a confirmed payslip whose days were judged again since: what the
    # salary statement prints of them.
    show_confirmed_details = fields.Boolean(readonly=True)
    confirmed_details = fields.Text(readonly=True, string="When the Payslip Was Confirmed")
    show_charges = fields.Boolean(readonly=True)

    # Owner's rule: the lateness detail reads permissions before deductions -- what was spent and
    # what is left of the monthly balance, then the days it covered at zero cost, then the days that
    # actually cost money, and the law last. Empty (and the whole block hidden) for every line
    # except LATE, which is the only one this balance ever touches.
    show_permission_summary = fields.Boolean(readonly=True)
    permission_balance_minutes = fields.Integer(readonly=True)
    permission_used_minutes = fields.Integer(readonly=True)
    permission_left_minutes = fields.Integer(readonly=True)
    split_balance = fields.Boolean(readonly=True)
    late_left_minutes = fields.Integer(readonly=True)
    requested_left_minutes = fields.Integer(readonly=True)
    permission_day_ids = fields.Many2many(
        'retail.attendance.day', 'retail_payslip_detail_permission_day_rel',
        readonly=True, string="Covered by the Permission Balance",
        help="Lateness or early departure that used the monthly balance instead of costing "
             "anything -- listed here, separately from the days below that actually deducted.")

    # Owner's rule: tax and the employee's insurance share can be excluded too, with a reason, the
    # same as a recorded deduction or an attendance day already can be -- they had no record of
    # their own to refuse until retail.payslip.line.exclusion.
    show_exclusion = fields.Boolean(readonly=True)
    excludable_code = fields.Char(readonly=True)
    exclusion_id = fields.Many2one(
        'retail.payslip.line.exclusion', readonly=True, string="Exclusion")

    def _compute_total(self):
        for detail in self:
            lines = detail.payslip_id.sudo().line_ids.filtered(
                lambda line, code=detail.code: line.code == code)
            detail.total = sum(lines.mapped('total'))

    def action_retail_exclude(self):
        self.ensure_one()
        payslip = self.payslip_id
        return {
            'type': 'ir.actions.act_window',
            'name': _("Exclude %(line)s", line=self.name),
            'res_model': 'retail.payslip.line.exclusion.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_payslip_id': payslip.id, 'default_code': self.excludable_code,
                        'default_line_name': self.name},
        }
