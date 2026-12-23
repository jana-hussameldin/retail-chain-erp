from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .clock import format_hour_float
from .day_memo import day_memo


class RetailShiftType(models.Model):
    """One named shift pattern: when it starts, when it ends, and from when it applies.

    Data records, not code. HR adds a shift by creating a row, and Ramadan hours arrive the same
    way -- a second row for the same code carrying a later `effective_date`. Nothing about a shift
    is written in Python, so no shift change ever needs a deploy.

    WHY effective_date RATHER THAN EDITING THE ROW
    ----------------------------------------------
    Editing 09:00-17:00 into 09:00-15:00 for Ramadan would rewrite history: every lateness figure
    already calculated against the old hours would silently start disagreeing with the record that
    produced it. Superseding instead keeps last month's answers reproducible, which matters because
    these numbers end up in a deduction.
    """
    _name = 'retail.shift.type'
    _description = 'Shift Type'
    _order = 'code, effective_date desc, id desc'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(
        required=True, index=True,
        help="Stable identifier for this shift across revisions. Two rows sharing a code are the "
             "same shift at different points in time -- the one with the latest effective_date "
             "that has already started is the one in force.",
    )
    shift_family = fields.Selection(
        [('morning', 'Morning'), ('evening', 'Evening'), ('split', 'Split'),
         ('night', 'Night'), ('fixed', 'Fixed (office)')],
        required=True, default='morning',
        help="Grouping only -- for filtering and reporting. The times below are what the engine "
             "actually uses.",
    )

    hour_from = fields.Float(
        'Start', required=True, default=9.0,
        help="Local wall-clock hour the shift begins, as a decimal: 16.5 is 16:30.")
    hour_to = fields.Float(
        'End', required=True, default=17.0,
        help="Local wall-clock hour the shift ends. A value less than or equal to the start means "
             "the shift runs past midnight -- 16:00 to 01:00 is entered as 16.0 and 1.0.")

    crosses_midnight = fields.Boolean(compute='_compute_span', store=True)
    duration_hours = fields.Float(compute='_compute_span', store=True)

    effective_date = fields.Date(
        required=True, default=fields.Date.context_today, index=True,
        help="The first day this version of the shift applies. Leave a shift alone and add a new "
             "row with a later date to change hours from that date forward -- Ramadan, for "
             "instance -- without disturbing anything already calculated.",
    )
    active = fields.Boolean(default=True)
    note = fields.Text()

    # What a day is measured against. Changing one of these on a shift already rostered or judged
    # rewrites every one of those days, back to the first: three shifts were edited to fit one
    # person's day each, and 882 rostered days of 30 people moved with them.
    _RETAIL_LOCKED_FIELDS = ('hour_from', 'hour_to', 'code', 'effective_date')

    _code_date_unique = models.Constraint(
        'unique (code, effective_date)',
        "This shift already has a version starting on that date.",
    )

    def write(self, vals):
        locked = [name for name in self._RETAIL_LOCKED_FIELDS if name in vals]
        if locked:
            for shift in self:
                changed = [name for name in locked
                           if shift._fields[name].convert_to_cache(vals[name], shift) != shift[name]]
                if changed:
                    shift._retail_check_not_in_use()
        return super().write(vals)

    def _retail_check_not_in_use(self):
        """Refuse a change of hours to a shift that days are already measured against."""
        self.ensure_one()
        rostered = self.env['retail.shift.roster'].sudo().search_count(
            [('shift_type_id', '=', self.id)])
        judged = self.env['retail.attendance.day'].sudo().search_count(
            [('shift_type_id', '=', self.id)])
        fixed = self.env['retail.branch.policy'].sudo().with_context(
            active_test=False).search_count([('fixed_shift_type_id', '=', self.id)])
        if rostered or judged or fixed:
            raise UserError(_(
                "%(shift)s is already used: %(rostered)s rostered days, %(judged)s calculated "
                "days, %(fixed)s branches. Changing its hours would change all of those days "
                "too, back to the first. Create a new shift with the new hours instead and put "
                "it on the days it is for -- past days as well, if it applies to them. For a "
                "branch's fixed shift, add a new version with the same code and the date the new "
                "hours start.",
                shift=self.display_name, rostered=rostered, judged=judged, fixed=fixed))

    @api.depends('hour_from', 'hour_to')
    def _compute_span(self):
        for shift in self:
            crosses = shift.hour_to <= shift.hour_from
            shift.crosses_midnight = crosses
            shift.duration_hours = (shift.hour_to + 24.0 - shift.hour_from) if crosses \
                else (shift.hour_to - shift.hour_from)

    @api.constrains('hour_from', 'hour_to')
    def _check_hours(self):
        for shift in self:
            for value in (shift.hour_from, shift.hour_to):
                if not 0.0 <= value < 24.0:
                    raise ValidationError(_(
                        "Shift hours are a 24 hour clock: 0 up to but not including 24. "
                        "Midnight at the end of a shift is 0, not 24."))
            if shift.duration_hours <= 0.0 or shift.duration_hours > 16.0:
                raise ValidationError(_(
                    "A shift of %(hours).1f hours does not look right. Check the start and end -- "
                    "a shift that runs past midnight is entered as, for example, 16:00 to 01:00.",
                    hours=shift.duration_hours))

    @api.depends('name', 'effective_date')
    def _compute_display_name(self):
        # retail_shift_short: the name alone where it already says the hours ("الإدارة
        # 09:00-17:00"), for a narrow field like the roster's day cards, which cut the name with the
        # hours in it twice to "الإدارة 09:00-…".
        short = self.env.context.get('retail_shift_short')
        for shift in self:
            if short and shift.name and any(ch.isdigit() for ch in shift.name):
                shift.display_name = shift.name
                continue
            shift.display_name = "%s (%s-%s)" % (
                shift.name or '',
                format_hour_float(shift.env, shift.hour_from),
                format_hour_float(shift.env, shift.hour_to))

    @api.model
    def _in_force(self, code, on_date):
        """The version of `code` that applies on `on_date`.

        Latest effective_date that has already started. A future-dated Ramadan row sits in the
        table harmlessly until its date arrives, which is the whole point of entering it early.
        """
        memo = day_memo(self.env)
        key = ('in_force', code, on_date, self.env.su)
        if memo is not None and key in memo:
            return memo[key]
        shift = self.search([
            ('code', '=', code), ('effective_date', '<=', on_date),
        ], order='effective_date desc', limit=1)
        if memo is not None:
            memo[key] = shift
        return shift
