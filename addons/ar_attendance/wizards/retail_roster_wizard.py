from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

DAY_NAMES = {
    'sat': 'Saturday', 'sun': 'Sunday', 'mon': 'Monday', 'tue': 'Tuesday',
    'wed': 'Wednesday', 'thu': 'Thursday', 'fri': 'Friday',
}


class RetailRosterWizard(models.TransientModel):
    """Enter a branch's week in one screen.

    The weekly conversation with a branch manager produces one sentence -- 'these people, this
    shift, this week, Friday off'. Entering that as forty-two individual roster rows is the kind of
    task that quietly stops being done, and a roster nobody fills in is worse than no roster at
    all: the engine then refuses to judge any of it and every scan lands in review.

    So the wizard takes the sentence. Seven day fields, each either a shift or a rest day, applied
    to whichever employees were selected. Rows that already exist are updated rather than
    duplicated, so running it twice after a correction is safe and expected.

    That sentence has a longer form too -- 'these people, this shift, every week until then' --
    which is what a branch on fixed shift assignment actually says, and what a newly connected
    terminal needs before the history it brought with it means anything. `repeat_until` is that
    form, and it is the same sentence rather than a second screen for a second concept.
    """
    _name = 'retail.roster.wizard'
    _inherit = ['retail.roster.entry.mixin']
    _description = 'Weekly Roster Entry'

    employee_ids = fields.Many2many('hr.employee', string='Employees', required=True)
    all_days_shift_id = fields.Many2one(
        'retail.shift.type', string='Same shift every working day',
        help="Fills every day not marked as rest with this shift, in one pick.")
    supervisor_ids = fields.Many2many(
        'hr.employee', 'retail_roster_wiz_supervisor_rel', 'wizard_id', 'employee_id',
        string='Shift Supervisors',
        help="Who is in charge of the branch on their shifts this week: the branch manager by "
             "day, the night manager by night. A violation on 'the shift supervisor' goes to the "
             "one marked for that moment. Empty leaves the marks already entered as they are.")

    sat_shift_id = fields.Many2one('retail.shift.type', string='Saturday')
    sun_shift_id = fields.Many2one('retail.shift.type', string='Sunday')
    mon_shift_id = fields.Many2one('retail.shift.type', string='Monday')
    tue_shift_id = fields.Many2one('retail.shift.type', string='Tuesday')
    wed_shift_id = fields.Many2one('retail.shift.type', string='Wednesday')
    thu_shift_id = fields.Many2one('retail.shift.type', string='Thursday')
    fri_shift_id = fields.Many2one('retail.shift.type', string='Friday')

    sat_rest = fields.Boolean(string='Saturday rest')
    sun_rest = fields.Boolean(string='Sunday rest')
    mon_rest = fields.Boolean(string='Monday rest')
    tue_rest = fields.Boolean(string='Tuesday rest')
    wed_rest = fields.Boolean(string='Wednesday rest')
    thu_rest = fields.Boolean(string='Thursday rest')
    fri_rest = fields.Boolean(string='Friday rest', default=True)

    # Saturday first, matching the working week rather than the ISO one.
    _ORDER = ['sat', 'sun', 'mon', 'tue', 'wed', 'thu', 'fri']
    _WEEKDAY = {'sat': 5, 'sun': 6, 'mon': 0, 'tue': 1, 'wed': 2, 'thu': 3, 'fri': 4}

    @api.model
    def _snap_to_saturday(self, day):
        return self.env['retail.shift.roster']._snap_to_saturday(day)

    @api.onchange('department_id')
    def _onchange_department(self):
        if self.department_id:
            self.employee_ids = self.branch_employee_ids._origin

    @api.onchange('all_days_shift_id')
    def _onchange_all_days_shift(self):
        if self.all_days_shift_id:
            for key in self._ORDER:
                if not self[f'{key}_rest']:
                    self[f'{key}_shift_id'] = self.all_days_shift_id

    @api.onchange('sat_rest', 'sun_rest', 'mon_rest', 'tue_rest', 'wed_rest', 'thu_rest',
                  'fri_rest')
    def _onchange_rest(self):
        # A day is a shift or a rest, never both: ticking rest takes the shift away here rather
        # than leaving it for the save to refuse.
        for key in self._ORDER:
            if self[f'{key}_rest']:
                self[f'{key}_shift_id'] = False

    def _week_starts(self, start):
        return self.env['retail.shift.roster']._week_starts(start, self.repeat_until)

    def action_apply(self):
        self.ensure_one()
        Roster = self.env['retail.shift.roster']
        department = self.department_id
        self._check_may_enter()
        outside = self.employee_ids.sudo() - self.branch_employee_ids.sudo()
        if outside:
            raise UserError(_(
                "%(names)s do not work in %(branch)s, so they cannot be given a shift here.",
                names=', '.join(outside.mapped('name')), branch=department.name))
        ordered_by = self._my_order()
        start = self._snap_to_saturday(self.week_start)

        pattern = []
        for key in self._ORDER:
            shift = self[f'{key}_shift_id']
            rest = self[f'{key}_rest']
            if rest and shift:
                raise UserError(_(
                    "%(day)s is marked as a rest day and also given a shift. Pick one.",
                    day=DAY_NAMES.get(key, key)))
            if not rest and not shift:
                # Left blank deliberately: this day is not part of what HR is entering right now,
                # so it is skipped rather than being written as an empty answer.
                continue
            pattern.append(((self._WEEKDAY[key] - start.weekday()) % 7, shift, rest))

        if not pattern:
            raise UserError(_(
                "No day has a shift or a rest mark, so there is nothing to save."))

        weeks = self._week_starts(start)
        days = []
        for week_start in weeks:
            for offset, shift, rest in pattern:
                day = week_start + timedelta(days=offset)
                # The last week is trimmed to the end date rather than written whole: the range
                # asked for stops there, and rostering past it would be this screen deciding
                # something nobody said.
                if self.repeat_until and day > self.repeat_until:
                    continue
                days.append((day, shift, rest))

        if not days:
            raise UserError(_(
                "Every day the pattern would write falls after the end date, so there is nothing "
                "to save."))

        result = Roster._write_days(
            self.employee_ids, days, overwrite=self.overwrite, ordered_by=ordered_by,
            defer_pairing=len(weeks) > 1,
            enforce_week_lock=True, override_reason=self.lock_override_reason,
            supervisors=self.supervisor_ids or None)
        created, updated, skipped = result['created'], result['updated'], result['skipped']

        if len(weeks) > 1:
            message = _(
                "%(weeks)s weeks written: %(created)s days added, %(updated)s updated, "
                "%(skipped)s left untouched. Scans that were waiting on a shift have been "
                "released, and the next scheduled run turns them into attendance.",
                weeks=len(weeks), created=created, updated=updated, skipped=skipped)
        else:
            message = _(
                "%(created)s days added, %(updated)s updated, %(skipped)s left untouched.",
                created=created, updated=updated, skipped=skipped)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _("Roster saved"),
                'message': message,
                'type': 'success',
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }
