"""Assign a branch's people to shifts, group by group.

The sentence a branch manager actually says is not "these people, this shift" but two or three of
them at once: "Ahmed, Mona and Sara work the early shift, the others work the late one." The weekly
roster screen takes one group at a time, which is fine for HR entering a correction and wrong for
the person who is deciding the whole branch's week. This takes the whole sentence: a list of
groups, each a shift, a weekly day off and the people on it, over one period.

It writes through the same roster rows and the same code as the weekly screen, so the scans that were
parked for want of a shift are released and built into attendance exactly as they are there.

WHO MAY USE IT, AND ON WHAT
An HR officer or the operations manager, for any branch, and nobody else. Each row records whose
order it is, by the rule in retail_roster_entry_mixin.

WHAT IT DOES NOT DECIDE
It offers the shifts that exist and invents none. A branch's real hours have not all been given, so a
group may be left without a shift: it is set aside and named in the result, and its people stay
exactly as unscheduled as they were. Adding a shift that is missing is an HR step on the shift
screen, not something this screen does on the side.
"""
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .retail_roster_wizard import RetailRosterWizard


class RetailShiftAssignmentLine(models.TransientModel):
    _name = 'retail.shift.assignment.line'
    _description = "Shift Assignment Group"
    _order = 'sequence, id'

    wizard_id = fields.Many2one(
        'retail.shift.assignment.wizard', required=True, ondelete='cascade')
    sequence = fields.Integer(default=10)
    shift_type_id = fields.Many2one(
        'retail.shift.type', string="Shift", domain=[('active', '=', True)],
        help="The shift this group works. Left empty, the group is set aside and its people are "
             "not scheduled yet.")
    rest_day = fields.Selection(
        [('sat', 'Saturday'), ('sun', 'Sunday'), ('mon', 'Monday'), ('tue', 'Tuesday'),
         ('wed', 'Wednesday'), ('thu', 'Thursday'), ('fri', 'Friday')],
        string="Weekly day off", default='fri',
        help="The one day of the week this group does not work. Two groups on the same shift with "
             "different days off are two rows. Left empty, the group works all seven days.")
    employee_ids = fields.Many2many('hr.employee', string="Employees")
    employee_count = fields.Integer(string="Count", compute='_compute_employee_count')

    @api.depends('employee_ids')
    def _compute_employee_count(self):
        for line in self:
            line.employee_count = len(line.employee_ids)


class RetailShiftAssignmentWizard(models.TransientModel):
    _name = 'retail.shift.assignment.wizard'
    _inherit = ['retail.roster.entry.mixin']
    _description = "Assign Shifts by Group"

    line_ids = fields.One2many(
        'retail.shift.assignment.line', 'wizard_id', string="Groups")
    supervisor_ids = fields.Many2many(
        'hr.employee', 'retail_shift_assign_wiz_supervisor_rel', 'wizard_id', 'employee_id',
        string="Shift Supervisors",
        help="Who is in charge of the branch on their shifts this week: the branch manager by "
             "day, the night manager by night. A violation on 'the shift supervisor' goes to the "
             "one marked for that moment. Empty leaves the marks already entered as they are.")
    pending_note = fields.Text(
        compute='_compute_pending_note',
        help="Who in the branch is in no group and has no shift that week yet.")

    # ------------------------------------------------------------------ the period

    @api.depends('department_id', 'branch_employee_ids', 'week_start', 'line_ids.employee_ids')
    def _compute_pending_note(self):
        Roster = self.env['retail.shift.roster']
        for wizard in self:
            wizard.pending_note = False
            if not wizard.department_id or not wizard.week_start:
                continue
            everyone = wizard.branch_employee_ids
            start = Roster._snap_to_saturday(wizard.week_start)
            scheduled = Roster.search([
                ('employee_id', 'in', everyone.ids),
                ('date', '>=', start), ('date', '<=', start + timedelta(days=6)),
            ]).mapped('employee_id')
            left = everyone - wizard.line_ids.employee_ids - scheduled
            if left:
                names = left.sudo().mapped('name')
                shown = ', '.join(names[:10]) + (
                    _(" and %(more)s more", more=len(names) - 10) if len(names) > 10 else '')
                wizard.pending_note = _(
                    "%(count)s in this branch are in no group and have no shift that week: %(names)s",
                    count=len(names), names=shown)

    # ------------------------------------------------------------------ the branch, laid out

    @api.onchange('department_id')
    def _onchange_department_lay_out(self):
        self._lay_out_the_branch()

    @api.onchange('week_start')
    def _onchange_week_lay_out(self):
        if not self.line_ids.filtered('shift_type_id'):
            self._lay_out_the_branch()

    def _lay_out_the_branch(self):
        """Choosing the branch lays its people out, instead of leaving an empty table and a list
        of names to hunt for one row at a time.

        Every employee of the branch lands in exactly one row: grouped by the shift and the day off
        they already have that week -- or, for a week not entered yet, the week before, which is
        what a branch on a steady pattern repeats -- and everybody with neither in one last row with
        no shift, for the manager to split up. The rows are a starting point: any of them can be
        changed, moved between or deleted before saving.

        A change of week keeps rows the manager has already given a shift, so picking the date
        after arranging the groups does not throw the arrangement away. A change of branch always
        starts again: the people are different.
        """
        if not self.department_id or not self.week_start:
            return
        Roster = self.env['retail.shift.roster'].sudo()
        # _origin: inside an onchange the employees of a new record carry temporary ids, and a
        # search on those finds nothing -- which put the whole branch in the no-shift row.
        everyone = self.branch_employee_ids._origin
        if not everyone:
            self.line_ids = [(5, 0, 0)]
            return
        start = Roster._snap_to_saturday(self.week_start)
        rows = Roster.browse()
        for week in (start, start - timedelta(days=7)):
            rows = Roster.search([
                ('employee_id', 'in', everyone.ids),
                ('date', '>=', week), ('date', '<=', week + timedelta(days=6)),
            ])
            if rows:
                break

        key_of = {weekday: key for key, weekday in RetailRosterWizard._WEEKDAY.items()}
        groups = {}
        for employee in everyone:
            own = rows.filtered(lambda r: r.employee_id == employee)
            shifts = own.filtered(lambda r: not r.is_rest and r.shift_type_id).shift_type_id
            if not shifts:
                continue
            # The shift worked most days, when a week mixes two.
            shift = max(shifts, key=lambda s: len(own.filtered(lambda r: r.shift_type_id == s)))
            rest = own.filtered('is_rest')[:1]
            rest_day = key_of.get(rest.date.weekday()) if rest else False
            groups.setdefault((shift.id, rest_day), self.env['hr.employee'])
            groups[(shift.id, rest_day)] |= employee

        # Nobody without a roster is given a shift from their scans: the manager chooses. The guess
        # picked the office shift for 08-17 and the wrong evening shift for 17-02, and a guess
        # accepted unread is an hour late every day.
        placed = self.env['hr.employee'].browse(
            [e.id for people in groups.values() for e in people])
        Shift = self.env['retail.shift.type']

        def ordered(by_key):
            return sorted(by_key.items(), key=lambda item: (
                Shift.browse(item[0][0]).sudo().name or '', item[0][1] or ''))

        commands = [(5, 0, 0)]
        rows_out = ordered(groups)
        for sequence, ((shift_id, rest_day), people) in enumerate(rows_out, start=1):
            commands.append((0, 0, {
                'sequence': sequence, 'shift_type_id': shift_id, 'rest_day': rest_day,
                'employee_ids': [(6, 0, people.ids)]}))
        unplaced = everyone - placed
        if unplaced:
            commands.append((0, 0, {
                'sequence': len(rows_out) + 1, 'shift_type_id': False, 'rest_day': False,
                'employee_ids': [(6, 0, unplaced.ids)]}))
        self.line_ids = commands

    # ------------------------------------------------------------------ checks

    def _groups_to_write(self, department):
        # The screen lays the whole branch out, so moving somebody into a group with a shift
        # usually leaves them behind in the no-shift row too. The shift wins: they come out of
        # the no-shift row rather than the save being refused for a duplicate nobody meant.
        with_shift = self.line_ids.filtered('shift_type_id')
        for line in self.line_ids - with_shift:
            leftover = line.employee_ids - with_shift.employee_ids
            if leftover != line.employee_ids:
                line.employee_ids = leftover
        groups = self.line_ids.filtered(lambda line: line.employee_ids or line.shift_type_id)
        if not groups:
            raise UserError(_("Add at least one group: a shift and the people who work it."))
        for group in groups:
            if not group.employee_ids:
                raise UserError(_(
                    "A group has a shift but nobody in it. Add the employees, or remove the group."))
        seen = self.env['hr.employee']
        for group in groups:
            twice = seen & group.employee_ids
            if twice:
                raise UserError(_(
                    "%(names)s appear in more than one group. Somebody works one shift at a time.",
                    names=', '.join(twice.mapped('name'))))
            seen |= group.employee_ids
        outside = seen.sudo().filtered(
            lambda employee: employee not in self.branch_employee_ids.sudo())
        if outside:
            raise UserError(_(
                "%(names)s do not work in %(branch)s, so they cannot be given a shift here.",
                names=', '.join(outside.mapped('name')), branch=department.name))
        return groups

    # ------------------------------------------------------------------ the action

    def action_apply(self):
        self.ensure_one()
        Roster = self.env['retail.shift.roster']
        department = self.department_id
        self._check_may_enter()
        ordered_by = self._my_order()

        groups = self._groups_to_write(department)
        assigned = groups.filtered('shift_type_id')
        set_aside = groups - assigned
        if not assigned:
            raise UserError(_(
                "No group has a shift yet, so there is nothing to save. If the hours are not "
                "known, leave it for now: the people stay as unscheduled as they are."))

        order = RetailRosterWizard._ORDER
        weekday = RetailRosterWizard._WEEKDAY
        start = Roster._snap_to_saturday(self.week_start)
        weeks = Roster._week_starts(start, self.repeat_until)

        def days_of(group):
            days = []
            for week in weeks:
                for key in order:
                    day = week + timedelta(days=(weekday[key] - start.weekday()) % 7)
                    # The last week is trimmed to the end date rather than written whole.
                    if self.repeat_until and day > self.repeat_until:
                        continue
                    days.append((day, group.shift_type_id, key == group.rest_day))
            return days

        if not any(days_of(group) for group in assigned):
            raise UserError(_(
                "Every day this would write falls after the end date, so there is nothing to save."))

        created = updated = skipped = people = 0
        for group in assigned:
            # sudo: the checks above are what decide who may do this, and saving a
            # row releases the scans that were parked waiting for it -- which is a write on them.
            result = Roster.sudo()._write_days(
                group.employee_ids, days_of(group), overwrite=self.overwrite,
                ordered_by=ordered_by, defer_pairing=len(weeks) > 1,
                enforce_week_lock=True, override_reason=self.lock_override_reason,
                supervisors=self.supervisor_ids or None)
            created += result['created']
            updated += result['updated']
            skipped += result['skipped']
            people += len(group.employee_ids)

        message = _(
            "%(people)s people in %(groups)s group(s): %(created)s days added, %(updated)s "
            "updated, %(skipped)s left untouched.",
            people=people, groups=len(assigned), created=created, updated=updated,
            skipped=skipped)
        if len(weeks) > 1:
            message += " " + _(
                "Scans that were waiting on a shift have been released, and the next scheduled "
                "run turns them into attendance.")
        if set_aside:
            names = set_aside.employee_ids.mapped('name')
            message += " " + _(
                "Left without a shift for now: %(names)s.", names=', '.join(names))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _("Shifts assigned"),
                'message': message,
                'type': 'warning' if set_aside else 'success',
                'sticky': bool(set_aside),
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }

    # ------------------------------------------------------------------ one press

    def action_copy_previous_week(self):
        """Last week onto this one, day by day, for the whole branch.

        The rosters renew every Saturday and most weeks repeat the last. Copying keeps each
        person's own days exactly -- a mid-week swap, a second day off -- which the groups above,
        one shift and one day off per group, cannot express; the manager then changes only what is
        different this week. The same checks and the same writer as saving the groups."""
        self.ensure_one()
        department = self.department_id
        if not department:
            raise UserError(_("Choose the branch first."))
        self._check_may_enter()
        Roster = self.env['retail.shift.roster'].sudo()
        start = Roster._snap_to_saturday(self.week_start)
        previous = start - timedelta(days=7)
        rows = Roster.search([
            ('employee_id', 'in', self.branch_employee_ids.ids),
            ('date', '>=', previous), ('date', '<=', previous + timedelta(days=6))])
        if not rows:
            raise UserError(_("The week before has no roster for %(branch)s, so there is nothing "
                              "to copy. Assign the groups below instead.", branch=department.name))
        ordered_by = self._my_order()
        created = updated = skipped = 0
        for employee in rows.employee_id:
            days = [(row.date + timedelta(days=7), row.shift_type_id, row.is_rest)
                    for row in rows.filtered(lambda r, e=employee: r.employee_id == e)]
            result = Roster._write_days(
                employee, days, overwrite=self.overwrite, ordered_by=ordered_by,
                enforce_week_lock=True, override_reason=self.lock_override_reason)
            created += result['created']
            updated += result['updated']
            skipped += result['skipped']
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _("Last week copied"),
                'message': _("%(people)s people: %(created)s days added, %(updated)s updated, "
                             "%(skipped)s left untouched. Change only what is different this "
                             "week.", people=len(rows.employee_id), created=created,
                             updated=updated, skipped=skipped),
                'type': 'success',
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }

    def action_open_day_by_day(self):
        """HR's day-by-day entry, for a week the groups cannot say -- the same branch and week."""
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'ar_attendance.action_roster_wizard')
        action['context'] = {'default_department_id': self.department_id.id,
                             'default_week_start': fields.Date.to_string(self.week_start),
                             'dialog_size': 'extra-large'}
        return action
