"""The month's overtime, one row a person.

: the days are still what the scans
give, one record a day, and the payslip still pays the approved ones. This is the month they add
up to -- the hours, what HR took off and the money -- and the one place the General Manager
approves the month, once (a month at a time instead of a day at a time). HR takes hours off any day of it, with the reason, until the payslip is confirmed.

A view over the days and never a record of its own: a day recalculated, approved or cut shows
here at once, with nothing to keep in step.
"""
from datetime import timedelta

from odoo import _, api, fields, models, tools
from odoo.exceptions import UserError

from .retail_overtime import OVERTIME_MONEY_READERS

# The days that carry overtime somebody decides on. 'none' and 'not_eligible' carry none.
MONTH_DAY_STATES = ('draft', 'proposed', 'approved', 'refused')


class RetailOvertimeMonth(models.Model):
    _name = 'retail.overtime.month'
    # Its «الفروع» side panel lists every branch (ar_hr, retail_branch_panel).
    _retail_branch_panel_fields = ('department_id',)
    _description = "Monthly Overtime"
    _auto = False
    _order = 'date_to desc, department_id, employee_id'
    _rec_name = 'employee_id'
    # Read from the tables: these tell the ORM to write pending changes first.
    _depends = {
        'hr.attendance': ['employee_id', 'retail_shift_day', 'retail_day_id',
                          'retail_overtime_state', 'retail_overtime_hours',
                          'retail_overtime_calculated_hours', 'retail_overtime_amount',
                          'retail_overtime_adjusted'],
        'retail.attendance.day': ['department_id'],
        'hr.employee': ['current_version_id'],
        'hr.version': ['department_id'],
    }

    employee_id = fields.Many2one('hr.employee', string="Employee", readonly=True)
    department_id = fields.Many2one(
        'hr.department', string="Branch", readonly=True,
        help="The branch on the month's last day with overtime: the past stays with the branch it "
             "happened in.")
    date_from = fields.Date(string="From", readonly=True)
    date_to = fields.Date(string="To", readonly=True)
    day_count = fields.Integer(string="Days With Overtime", readonly=True)
    calculated_hours = fields.Float(
        string="Calculated Hours", readonly=True,
        help="What the scans give for the month, before anybody changed a day.")
    reduced_hours = fields.Float(
        string="Taken Off", readonly=True,
        help="The hours taken off the month: lowered or removed on a day, with the reason, or "
             "refused.")
    hours = fields.Float(string="Final Hours", readonly=True)
    amount = fields.Monetary(string="Value", readonly=True, currency_field='currency_id',
                             groups=OVERTIME_MONEY_READERS)
    currency_id = fields.Many2one('res.currency', related='employee_id.company_id.currency_id')
    state = fields.Selection(
        [('draft', 'Waiting for the General Manager'),
         ('proposed', 'Put forward, with the General Manager'),
         ('approved', 'Approved'),
         ('refused', 'Refused')],
        string="Status", readonly=True,
        help="Where the month stands: its earliest step still waiting on any of its days.")
    has_reduction = fields.Boolean(string="Hours Taken Off", readonly=True)
    is_current = fields.Boolean(compute='_compute_is_current', search='_search_is_current',
                                string="This Month")
    is_previous = fields.Boolean(compute='_compute_is_current', search='_search_is_previous',
                                 string="Last Month")
    attendance_ids = fields.Many2many('hr.attendance', compute='_compute_attendance_ids',
                                      string="Days")

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        # The financial month runs from the 21st to the 20th (_retail_financial_month): a day
        # after the 20th ends on the 20th of the month after. min(id) of the month's days is a
        # stable, unique row id: every day belongs to exactly one row.
        self.env.cr.execute("""
            CREATE VIEW %s AS
            WITH days AS (
                SELECT a.id, a.employee_id, a.retail_shift_day AS day,
                       a.retail_overtime_state AS state,
                       coalesce(a.retail_overtime_hours, 0) AS hours,
                       coalesce(nullif(a.retail_overtime_calculated_hours, 0),
                                a.retail_overtime_hours, 0) AS calculated,
                       coalesce(a.retail_overtime_amount, 0) AS amount,
                       coalesce(d.department_id, v.department_id) AS department_id,
                       (CASE WHEN extract(day FROM a.retail_shift_day) > 20
                             THEN date_trunc('month', a.retail_shift_day)
                                  + interval '1 month' + interval '19 days'
                             ELSE date_trunc('month', a.retail_shift_day)
                                  + interval '19 days' END)::date AS date_to
                  FROM hr_attendance a
                  JOIN hr_employee e ON e.id = a.employee_id
             LEFT JOIN hr_version v ON v.id = e.current_version_id
             LEFT JOIN retail_attendance_day d ON d.id = a.retail_day_id
                 WHERE a.retail_shift_day IS NOT NULL
                   AND a.retail_overtime_state IN %%s
            )
            SELECT min(id) AS id, employee_id,
                   (array_agg(department_id ORDER BY day DESC)
                        FILTER (WHERE department_id IS NOT NULL))[1] AS department_id,
                   (date_to - interval '1 month' + interval '1 day')::date AS date_from,
                   date_to,
                   count(*) AS day_count,
                   sum(calculated) AS calculated_hours,
                   sum(CASE WHEN state = 'refused' THEN 0 ELSE hours END) AS hours,
                   sum(calculated) - sum(CASE WHEN state = 'refused' THEN 0 ELSE hours END)
                       AS reduced_hours,
                   sum(CASE WHEN state = 'refused' THEN 0 ELSE amount END) AS amount,
                   CASE WHEN bool_or(state = 'draft') THEN 'draft'
                        WHEN bool_or(state = 'proposed') THEN 'proposed'
                        WHEN bool_or(state = 'approved') THEN 'approved'
                        ELSE 'refused' END AS state,
                   sum(calculated) - sum(CASE WHEN state = 'refused' THEN 0 ELSE hours END)
                       > 0.001 AS has_reduction
              FROM days
          GROUP BY employee_id, date_to
        """ % self._table, (MONTH_DAY_STATES,))  # nosec B608 # the model's own _table, never input

    # ------------------------------------------------------------------ the month asked for

    @api.model
    def _retail_month_bounds(self, previous=False):
        Company = self.env['res.company']
        date_from, date_to = Company._retail_financial_month()
        if previous:
            date_from, date_to = Company._retail_financial_month(date_from - timedelta(days=1))
        return date_from, date_to

    def _compute_is_current(self):
        current = self._retail_month_bounds()[1]
        previous = self._retail_month_bounds(previous=True)[1]
        for month in self:
            month.is_current = month.date_to == current
            month.is_previous = month.date_to == previous

    def _retail_search_month(self, operator, value, previous):
        if operator not in ('=', '!=', 'in', 'not in'):
            raise UserError(_("This filter can only be searched for equality."))
        # Odoo 19 hands ('f', '=', True) over as ('f', 'in', {True}).
        values = {value} if isinstance(value, (str, bool, int)) or not hasattr(value, '__iter__') \
            else set(value)
        positive = bool(values) and all(bool(v) for v in values)
        if operator in ('!=', 'not in'):
            positive = not positive
        date_to = self._retail_month_bounds(previous=previous)[1]
        return [('date_to', '=' if positive else '!=', date_to)]

    def _search_is_current(self, operator, value):
        return self._retail_search_month(operator, value, previous=False)

    def _search_is_previous(self, operator, value):
        return self._retail_search_month(operator, value, previous=True)

    # ------------------------------------------------------------------ its days

    def _retail_month_days(self, states=MONTH_DAY_STATES):
        """The month's days with overtime, oldest first, read as the person asking."""
        self.ensure_one()
        return self.env['hr.attendance'].search([
            ('employee_id', '=', self.employee_id.id),
            ('retail_shift_day', '>=', self.date_from),
            ('retail_shift_day', '<=', self.date_to),
            ('retail_overtime_state', 'in', list(states)),
        ], order='retail_shift_day, check_in')

    @api.depends('employee_id', 'date_from', 'date_to')
    def _compute_attendance_ids(self):
        for month in self:
            month.attendance_ids = month._retail_month_days() if month.employee_id \
                else self.env['hr.attendance']

    def _retail_month_open_days(self, states):
        """The month's days in these states that a closed month does not hold."""
        days = self._retail_month_days(states)
        return days.filtered(lambda a: not a.sudo().retail_overtime_month_closed)

    # ------------------------------------------------------------------ the month's steps

    def action_month_approve(self):
        """The General Manager: the month's hours are paid. Every day still
        waiting, at once, straight from the calculation."""
        self.ensure_one()
        days = self._retail_month_open_days(('draft', 'proposed'))
        if not days:
            raise UserError(_("No day of this month waits for a decision."))
        days.action_overtime_approve()
        # The view reads the days again, not what this transaction already read of it.
        self.invalidate_model()
        return True

    def action_month_refuse(self):
        """The General Manager refuses the month's waiting days, with the one reason."""
        self.ensure_one()
        days = self._retail_month_open_days(('draft', 'proposed'))
        if not days:
            raise UserError(_("No day of this month waits for a decision."))
        return days.action_overtime_refuse()

    def action_month_set_hours(self):
        """«رقم واحد للشهر»: the General Manager writes the month's final
        hours, with the reason, rather than going through it a day at a time."""
        self.ensure_one()
        self.env['hr.attendance']._retail_overtime_check_decider()
        if not self._retail_month_open_days(('draft', 'proposed')):
            raise UserError(_("No day of this month waits for a decision."))
        return {
            'type': 'ir.actions.act_window',
            'name': _("Set the Month's Hours"),
            'res_model': 'retail.overtime.month.hours.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_employee_id': self.employee_id.id,
                        'default_date_from': self.date_from, 'default_date_to': self.date_to,
                        'default_hours': self.hours},
        }

    def _retail_month_set_hours(self, hours, reason):
        """Lower the month's waiting days to `hours` in all, latest day first: a day keeps its
        hours until the cut reaches it. Each day lowered carries the reason, as a day lowered by
        hand does. The month only goes down: the scans set the most it can be."""
        self.ensure_one()
        if not (reason or '').strip():
            raise UserError(_("Write why the month's hours were changed."))
        days = self._retail_month_open_days(('draft', 'proposed'))
        if not days:
            raise UserError(_("No day of this month waits for a decision."))
        decided = sum(day.sudo().retail_overtime_hours for day in
                      self._retail_month_days(('approved',)))
        waiting = sum(day.sudo().retail_overtime_hours for day in days)
        if hours < 0 or hours > decided + waiting + 0.001:
            raise UserError(_(
                "The month's hours can be lowered, from %(most)s at most, not raised.",
                most="%g" % round(decided + waiting, 2)))
        if hours < decided - 0.001:
            raise UserError(_(
                "%(decided)s hour(s) of this month are approved already, so it cannot be set "
                "below them. Reopen an approved day to lower it.",
                decided="%g" % round(decided, 2)))
        cut = round(decided + waiting - hours, 4)
        for day in days.sorted(lambda a: (a.retail_shift_day, a.check_in), reverse=True):
            if cut <= 0.0001:
                break
            current = day.sudo().retail_overtime_hours
            lowered = max(current - cut, 0.0)
            if lowered < current:
                day._retail_overtime_adjust(
                    round(lowered, 4), _("The month set to %(hours)s hour(s): %(reason)s",
                                         hours="%g" % hours, reason=reason))
                cut -= current - lowered
        self.invalidate_model()
        return True

    def action_open_month(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.display_name,
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'current',
        }

    @api.depends('employee_id', 'date_to')
    def _compute_display_name(self):
        for month in self:
            month.display_name = _(
                "%(employee)s · overtime to %(date)s", employee=month.employee_id.name or '',
                date=tools.format_date(self.env, month.date_to) if month.date_to else '')


class RetailOvertimeMonthHoursWizard(models.TransientModel):
    _name = 'retail.overtime.month.hours.wizard'
    _description = "Set a Month's Overtime Hours"

    employee_id = fields.Many2one('hr.employee', readonly=True)
    date_from = fields.Date(readonly=True)
    date_to = fields.Date(readonly=True)
    hours = fields.Float(string="Final Hours for the Month", required=True)
    reason = fields.Text(required=True)

    def action_confirm(self):
        self.ensure_one()
        month = self.env['retail.overtime.month'].search([
            ('employee_id', '=', self.employee_id.id), ('date_to', '=', self.date_to)], limit=1)
        if not month:
            raise UserError(_("This month has no overtime left to decide."))
        month._retail_month_set_hours(self.hours, self.reason)
        return {'type': 'ir.actions.act_window_close'}
