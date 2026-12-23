"""HR's change to a leave balance: the opening balance from the paper records, or a correction
.

WHY A RECORD AND NOT AN EDITABLE NUMBER
---------------------------------------
Both balances are worked out from facts -- the regulation's entitlement, the carry-over, the
leave taken, the holidays worked -- and recomputed every time they are read. A balance HR could
type over would either be overwritten by the next computation or, stored, drift away from the
leave behind it. So HR's change is a fact of its own: so many days, on this date, for this reason,
entered by this person. It is how the established systems do it -- an adjustment line with a note
(BambooHR), a manual quota adjustment (SAP), an opening-balance import (Zoho People) -- and how
Odoo's own allocations work: the balance is always the sum of its parts.

TWO WAYS TO ENTER ONE
---------------------
  * set the balance: HR types what the balance should be on a date -- the opening balance from
    the paper file. The system stores the difference from what it computes on that date, so the
    leave taken and the holidays worked after it keep moving the balance as usual.
  * add or remove days: a signed number of days.

Nothing is edited or deleted afterwards: a mistake is put right by another adjustment, so the
history explains every figure. Each one is importable from a spreadsheet with Odoo's own import,
one line per person, which is how the opening balances of the whole chain go in at once.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

BALANCE_TYPES = [('annual', "Annual leave"), ('holiday', "Official holiday balance")]


class RetailLeaveAdjustment(models.Model):
    _name = 'retail.leave.adjustment'
    _description = "Leave balance adjustment"
    _order = 'date desc, id desc'

    employee_id = fields.Many2one('hr.employee', string="Employee", required=True, index=True,
                                  ondelete='restrict')
    balance_type = fields.Selection(BALANCE_TYPES, string="Balance", required=True,
                                    default='annual')
    method = fields.Selection([('set', "Set the balance to"), ('add', "Add or remove days")],
                              string="Adjustment", required=True, default='set')
    date = fields.Date(string="As of", required=True, default=fields.Date.context_today,
                       help="Annual leave: the leave year containing this date is the one "
                            "adjusted. Official holidays: the calendar year of this date.")
    target = fields.Float(string="New balance", digits=(16, 2),
                          help="What the balance should be on this date. The system records the "
                               "difference from what it works out itself.")
    days = fields.Float(string="Days", digits=(16, 2),
                        help="Added to the balance; a negative number removes days. With 'Set "
                             "the balance to', the system works it out.")
    balance_before = fields.Float(string="Balance before", digits=(16, 2), readonly=True)
    balance_after = fields.Float(string="Balance after", digits=(16, 2), readonly=True)
    period = fields.Char(string="Leave year", readonly=True)
    reason = fields.Text(string="Reason", required=True,
                         help="Where the figure comes from: the paper file, a decision, a "
                              "correction of an earlier adjustment.")
    current_balance = fields.Float(
        string="Balance now", digits=(16, 2), compute='_compute_current_balance',
        help="What the system works out for this balance on the date above, before this "
             "adjustment.")

    @api.depends('employee_id', 'balance_type', 'date')
    def _compute_current_balance(self):
        for adjustment in self:
            balance = 0.0
            if adjustment.employee_id and adjustment.date and adjustment.balance_type:
                balance, _period = adjustment.employee_id.sudo()._retail_adjustable_balance(
                    adjustment.balance_type, adjustment.date)
            adjustment.current_balance = balance or 0.0

    @api.depends('employee_id', 'balance_type', 'days')
    def _compute_display_name(self):
        labels = dict(self._fields['balance_type']._description_selection(self.env))
        for adjustment in self:
            adjustment.display_name = "%s: %s %+g" % (
                adjustment.employee_id.name or '', labels.get(adjustment.balance_type, ''),
                adjustment.days or 0.0)

    @api.model_create_multi
    def create(self, vals_list):
        """One at a time, so in an import of several lines for one person each line starts from
        the balance the lines before it left."""
        defaults = self.default_get(['balance_type', 'method', 'date'])
        records = self.browse()
        for vals in vals_list:
            vals = {**defaults, **vals}
            vals.update(self._retail_posting(vals))
            records |= super().create([vals])
        return records

    @api.model
    def _retail_posting(self, vals):
        if not vals.get('employee_id'):
            return {}
        # Never one's own balance: an HR officer raised their own annual or holiday balance, which
        # pays leave and the final settlement, with nobody to approve it. The rule hr.leave and the
        # absence review keep. env.user's own employees, not the sudo'd record's.
        if not self.env.su and self.env['hr.employee'].browse(vals['employee_id']) \
                & self.env.user.employee_ids:
            raise UserError(_("Your own leave balance is adjusted by another member of HR."))
        employee = self.env['hr.employee'].browse(vals['employee_id']).sudo()
        on = fields.Date.to_date(vals['date'])
        before, period = employee._retail_adjustable_balance(vals['balance_type'], on)
        if before is None:
            raise ValidationError(_(
                "%(employee)s has no hire date on file, or was not employed on %(date)s, so "
                "there is no leave year to adjust. HR records the hire date first.",
                employee=employee.name, date=on))
        if vals['method'] == 'set':
            days = (vals.get('target') or 0.0) - before
        else:
            days = vals.get('days') or 0.0
        days = round(days, 2)
        if not days:
            raise ValidationError(_(
                "%(employee)s's balance is already %(balance)s day(s): there is nothing to "
                "adjust.", employee=employee.name, balance="%g" % round(before, 2)))
        after = round(before + days, 2)
        if after < 0:
            raise ValidationError(_(
                "%(employee)s's balance is %(balance)s day(s), so %(days)s cannot be removed: a "
                "balance does not go below zero.", employee=employee.name,
                balance="%g" % round(before, 2), days="%g" % abs(days)))
        return {'days': days, 'balance_before': round(before, 2), 'balance_after': after,
                'period': period}


class HrEmployeeLeaveAdjustment(models.Model):
    _inherit = 'hr.employee'

    retail_leave_adjustment_count = fields.Integer(
        compute='_compute_retail_leave_adjustment_count', groups='hr.group_hr_user')

    def _compute_retail_leave_adjustment_count(self):
        counts = dict(self.env['retail.leave.adjustment'].sudo()._read_group(
            [('employee_id', 'in', self.ids)], ['employee_id'], ['__count']))
        for employee in self:
            employee.retail_leave_adjustment_count = counts.get(employee._origin, 0)

    def _retail_adjustments_between(self, kind, start, end):
        self.ensure_one()
        return sum(self.env['retail.leave.adjustment'].sudo().search([
            ('employee_id', '=', self.id), ('balance_type', '=', kind),
            ('date', '>=', start), ('date', '<=', end)]).mapped('days'))

    def _retail_annual_adjusted_in(self, start, end):
        return self._retail_adjustments_between('annual', start, end)

    def _retail_holiday_adjusted(self, year):
        return self._retail_adjustments_between('holiday', '%s-01-01' % year,
                                                    '%s-12-31' % year)

    def _retail_adjustable_balance(self, kind, on):
        """(balance, period label) an adjustment of `kind` dated `on` starts from; balance is None
        when there is no leave year to speak of."""
        self.ensure_one()
        if kind == 'holiday':
            return self._retail_holiday_available(on.year), str(on.year)
        start, end = self._retail_leave_year_of(on)
        if not start:
            return None, False
        return self._retail_annual_balance_on(on), "%s - %s" % (start, end)

    def action_retail_adjust_leave_balance(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Adjust a leave balance"),
            'res_model': 'retail.leave.adjustment',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_employee_id': self.id,
                        'default_balance_type': self.env.context.get('balance_type', 'annual')},
        }

    def action_retail_leave_adjustments(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'ar_leave.action_leave_adjustment')
        action['domain'] = [('employee_id', '=', self.id)]
        action['context'] = {'default_employee_id': self.id}
        return action
