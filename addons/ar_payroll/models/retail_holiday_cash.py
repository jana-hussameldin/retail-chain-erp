"""The official holiday balance paid in cash.

The employee asks HR, HR sends the request, and the General Manager approves or refuses it. An
approved request is paid with the next payslip as a line of its own, at a day's basic wage for each
day, and the days come off the year's balance -- a request waiting for him holds them already, so
the same days cannot be taken off as leave meanwhile.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError

HOLDING_STATES = ('to_approve', 'approved', 'paid')


class RetailHolidayCashRequest(models.Model):
    _name = 'retail.holiday.cash.request'
    _description = "Official Holiday Balance Paid in Cash"
    _inherit = ['mail.thread', 'retail.guarded.state']
    _order = 'id desc'
    _rec_name = 'employee_id'

    employee_id = fields.Many2one('hr.employee', required=True, index=True, tracking=True)
    year = fields.Integer(required=True, default=lambda self: fields.Date.context_today(self).year)
    days = fields.Float(required=True, tracking=True)
    reason = fields.Char(tracking=True)
    state = fields.Selection(
        [('draft', "Draft"), ('to_approve', "Waiting for the General Manager"),
         ('approved', "Approved"), ('paid', "Paid"), ('refused', "Refused")],
        default='draft', required=True, readonly=True, tracking=True)
    gm_note = fields.Char(string="GM's Note", readonly=True)
    payslip_id = fields.Many2one('hr.payslip', readonly=True, copy=False)
    requested_by_id = fields.Many2one('res.users', readonly=True, copy=False)

    # Moved only by the actions below, which write as superuser: HR may edit a draft, but a request
    # it could mark approved or paid itself would skip the General Manager.
    # Created through the mixin's guard as well: a request made already approved would be paid.
    _GUARDED_FIELDS = ('state', 'gm_note', 'payslip_id', 'requested_by_id')
    _retail_guarded_fields = _GUARDED_FIELDS

    def write(self, vals):
        if not self.env.su and set(vals) & set(self._GUARDED_FIELDS):
            raise UserError(_("A request's state moves only by sending, approving or refusing it."))
        if not self.env.su and set(vals) & {'employee_id', 'year', 'days', 'reason'} \
                and self.filtered(lambda r: r.state not in ('draft', 'refused')):
            raise UserError(_("A request already sent to the General Manager cannot be edited."))
        return super().write(vals)

    def unlink(self):
        if self.filtered(lambda r: r.state in ('approved', 'paid')):
            raise UserError(_("An approved or paid request cannot be deleted."))
        return super().unlink()

    @api.constrains('days')
    def _check_days(self):
        for request in self:
            if request.days <= 0:
                raise UserError(_("Say how many days are to be paid."))

    def _check_balance(self):
        for request in self:
            employee = request.employee_id.sudo()
            left = employee._retail_holiday_available(request.year) \
                + request._retail_days_held()
            if request.days > left + 0.001:
                raise UserError(_(
                    "%(employee)s has %(left)s day(s) of official holiday balance in %(year)s.",
                    employee=employee.name, left="%g" % max(left, 0.0), year=request.year))

    def _retail_days_held(self):
        return sum(r.days for r in self if r.state in HOLDING_STATES)

    def action_submit(self):
        if not self.env.user.has_group('hr.group_hr_user'):
            raise UserError(_("HR sends a request to pay the official holiday balance."))
        for request in self.filtered(lambda r: r.state in ('draft', 'refused')):
            request._check_balance()
            request.sudo().write({'state': 'to_approve', 'requested_by_id': self.env.uid,
                                  'gm_note': False})
        self.env['res.users']._retail_tell_general_manager(
            _("Retail Chain · official holiday balance to pay"),
            _("%(hr)s asks to pay %(names)s for official holiday balance.", hr=self.env.user.name,
              names=", ".join(self.employee_id.sudo().mapped('name'))))
        return True

    def _check_gm(self):
        if not (self.env.su or self.env.user._retail_is_gm_approver()):
            raise UserError(_("Only the General Manager approves paying the official holiday "
                              "balance."))

    def action_approve(self):
        self._check_gm()
        for request in self.filtered(lambda r: r.state == 'to_approve'):
            request.sudo().write({'state': 'approved'})
        return True

    def action_refuse(self):
        self._check_gm()
        return self.env['retail.gm.refuse.wizard']._open_for(
            self.filtered(lambda r: r.state == 'to_approve'))

    def _retail_gm_refuse(self, note):
        self._check_gm()
        waiting = self.filtered(lambda r: r.state == 'to_approve')
        waiting.sudo().write({'state': 'refused', 'gm_note': note})
        Wizard = self.env['retail.gm.refuse.wizard']
        for request in waiting:
            Wizard._tell_requester(request.requested_by_id, _(
                "paying %(name)s's official holiday balance", name=request.employee_id.name), note)


class HrEmployeeHolidayCash(models.Model):
    _inherit = 'hr.employee'

    def _retail_holiday_cashed(self, year):
        return super()._retail_holiday_cashed(year) + sum(
            self.env['retail.holiday.cash.request'].sudo().search([
                ('employee_id', '=', self.id), ('year', '=', year),
                ('state', 'in', HOLDING_STATES)]).mapped('days'))


class HrPayslipHolidayCash(models.Model):
    _inherit = 'hr.payslip'

    retail_holiday_cash_days = fields.Float(
        string="Official Holiday Days Paid", digits=(16, 2), compute='_compute_retail_pay')
    retail_holiday_cash_amount = fields.Monetary(
        string="Official Holiday Balance Paid", compute='_compute_retail_pay',
        currency_field='retail_currency_id')

    def _retail_holiday_cash(self):
        return self.env['retail.holiday.cash.request'].sudo().search([
            ('employee_id', '=', self.employee_id.id), ('state', '=', 'approved'),
            '|', ('payslip_id', '=', False), ('payslip_id', '=', self._origin.id or 0)])

    def _retail_pay(self):
        figures = super()._retail_pay()
        rate = figures.get('retail_daily_rate') or 0.0
        days = sum(self._retail_holiday_cash().mapped('days')) \
            if self.employee_id and rate else 0.0
        cash = round(days * rate, 2)
        figures.update({'retail_holiday_cash_days': days,
                        'retail_holiday_cash_amount': cash})
        if cash:
            # Paid once, like leave cash, so both are taxed for what they add to the year.
            taxable = figures['retail_taxable_amount'] + cash
            lump = cash + (figures.get('retail_leave_cash_amount') or 0.0)
            figures.update({
                'retail_gross_amount': round(figures['retail_gross_amount'] + cash, 2),
                'retail_taxable_amount': round(taxable, 2),
                'retail_income_tax': self._retail_tax_on(taxable, lump=lump),
                'retail_net_amount': round(figures['retail_net_amount'] + cash, 2),
            })
        return figures

    def action_payslip_done(self):
        result = super().action_payslip_done()
        for payslip in self.filtered(lambda p: p.state == 'done'):
            payslip._retail_holiday_cash().write({'state': 'paid', 'payslip_id': payslip.id})
        return result

    def _retail_release_settled(self):
        result = super()._retail_release_settled()
        self.env['retail.holiday.cash.request'].sudo().search(
            [('payslip_id', 'in', self.ids)]).write({'state': 'approved', 'payslip_id': False})
        return result
