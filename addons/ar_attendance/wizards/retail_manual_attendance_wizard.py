from datetime import timedelta
from zoneinfo import ZoneInfo

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class RetailManualAttendanceWizard(models.TransientModel):
    """A human deciding that a reviewed scan was an ordinary working day, on the record.

    HOW THIS DIFFERS FROM "PAIR AGAIN", WHICH IT DOES NOT REPLACE
    -------------------------------------------------------------
    "Pair Again" re-runs the automatic rule and hopes the answer changed -- because a roster entry
    was filled in, or a shift was corrected. It is the system trying once more.

    This is the opposite: the rule has been tried, it could not make sense of the scans, and a
    person has looked at them and decided anyway. Nothing is re-derived. The times are whatever
    the human types, and the resulting attendance is stamped as theirs.

    The two are deliberately separate buttons rather than one clever one, because the answer to
    "where did this attendance come from" has to stay answerable. An override that looked like a
    successful pairing would make every record equally trustworthy, which is the same as making
    none of them trustworthy.

    WHY THE NOTE IS MANDATORY
    -----------------------
    A single scan with no partner has more than one innocent explanation -- they forgot to scan
    out, the terminal missed it, they left early and nobody logged it -- and the person clicking
    this knows which. Six months later, in a dispute, the note is the only thing that says so. A
    blank reason turns a considered decision into an unexplained edit.
    """
    _name = 'retail.manual.attendance.wizard'
    _description = 'Confirm Attendance by Hand'

    # The relation table is named explicitly: left to Odoo it becomes
    # retail_attendance_punch_retail_manual_attendance_wizard_rel, which is 66 characters
    # and Postgres refuses anything over 63.
    punch_ids = fields.Many2many(
        'retail.attendance.punch',
        'retail_manual_wizard_punch_rel', 'wizard_id', 'punch_id',
        required=True)
    employee_id = fields.Many2one('hr.employee', readonly=True)
    shift_day = fields.Date(readonly=True)

    check_in = fields.Datetime(required=True)
    check_out = fields.Datetime(required=True)
    note = fields.Text(
        required=True,
        help="Why this is being confirmed by hand rather than paired. The employee's own account, "
             "if that is what it rests on.")

    counts_as_forgotten = fields.Boolean(
        string="Count as a Forgotten Punch",
        help="Ticked: the missing scan is entered so the hours are right, and the day is still a "
             "forgotten punch on the month's ladder -- a warning the first time, then a deduction. "
             "Unticked: the day is an ordinary one and nothing is deducted for the missing scan. "
             "Ticked by itself when a single scan is being completed.")

    summary = fields.Char(compute='_compute_summary')

    @api.depends('punch_ids')
    def _compute_summary(self):
        for wizard in self:
            wizard.summary = _(
                "%(count)s scan(s) selected for %(employee)s.",
                count=len(wizard.punch_ids),
                employee=wizard.employee_id.name or _("an unnamed employee"))

    # ------------------------------------------------------------------ defaults

    @api.model
    def default_get(self, fields_list):
        """Pre-fill from the scans, so the common case is one sentence and a click.

        The times default to the first and last scan of the selection. Where there is only one
        scan -- which is the usual reason a day lands in review at all -- both ends start from it
        and the person has to say what the other end was. That is the point: the missing half is
        exactly what they are being asked to supply.
        """
        values = super().default_get(fields_list)
        punch_ids = self.env.context.get('active_ids') or []
        if not punch_ids:
            return values
        # Who may confirm, and whether these scans are theirs to see, before anything about them
        # is returned: the ids come from the caller's context, and read in sudo straight away they
        # gave any account the names and scan times of every branch.
        Punch = self.env['retail.attendance.punch']
        Punch._retail_check_manual_approver()
        punches = Punch.browse(punch_ids).exists()
        punches.check_access('read')
        # sudo for the reads after that: resolving the employee's department and shift goes
        # through hr.version, which is not every reader's to browse.
        punches = punches.sudo()
        if not punches:
            return values

        employees = punches.mapped('employee_id')
        if len(employees) != 1:
            raise UserError(_(
                "These scans belong to %(count)s different employees. Confirm one employee's day "
                "at a time, so the record says whose day was decided and why.",
                count=len(employees) or 0))

        ordered = punches.sorted('punch_time')
        values.update({
            'punch_ids': [(6, 0, punches.ids)],
            'employee_id': employees.id,
            'check_in': ordered[0].punch_time,
            'check_out': ordered[-1].punch_time,
            # One scan is what a forgotten punch is: completing it keeps it one unless HR says
            # the employee was not at fault.
            'counts_as_forgotten': len(ordered) == 1,
        })

        settings = self.env['retail.attendance.punch']._pairing_settings()
        local = ordered[0].punch_time.replace(tzinfo=ZoneInfo('UTC')).astimezone(settings['tz'])
        day, _shift, _reason = employees._retail_shift_day_for(local)
        values['shift_day'] = day
        return values

    # ------------------------------------------------------------------ the decision

    def action_confirm(self):
        self.ensure_one()
        self.punch_ids._retail_check_manual_approver()

        if self.check_out <= self.check_in:
            raise UserError(_(
                "The check-out has to be after the check-in. If the employee worked past midnight, "
                "the check-out is on the following date."))

        # Refused here as well as when the request is confirmed: a request for a closed month
        # could only ever be refused, after reaching the approver's queue.
        self.punch_ids._retail_check_month_open(self.shift_day)

        # HR's word changes what the rules decided. From it waited for the General Manager; it is
        # applied at once, and only somebody who does not decide HR's work still asks -- HR. The
        # system itself -- an import, a test fixture -- applies it at once as always.
        if not self.env.su:
            if not (self.note or '').strip():
                raise UserError(_(
                    "Write why this is being confirmed by hand. A blank reason turns a considered "
                    "decision into an unexplained edit."))
            if self.punch_ids.filtered('attendance_id'):
                raise UserError(_(
                    "%(count)s of these scans already belong to an attendance record. Use Pair "
                    "Again if that record is wrong, so the old one is removed rather than "
                    "duplicated.", count=len(self.punch_ids.filtered('attendance_id'))))
            # A day of one's own takes away one's own forgotten-punch deduction: another officer
            # decides it, as a waiver of one's own deduction (refuse_own_pay in ar_payroll).
            self.punch_ids._retail_check_not_own_day()
            # A second request over the same scans -- or a confirmation beside one -- could only
            # fail once the first was confirmed.
            if self.env['retail.manual.attendance.request'].sudo().search_count(
                    [('state', '=', 'pending'), ('punch_ids', 'in', self.punch_ids.ids)],
                    limit=1):
                raise UserError(_(
                    "This day is already waiting for approval. It changes once that request is "
                    "confirmed or refused."))
        if not (self.env.su or self.env.user._retail_decides_hr_work()):
            self.env['retail.manual.attendance.request'].sudo().create({
                'employee_id': self.employee_id.id or self.punch_ids.employee_id[:1].id,
                'punch_ids': [(6, 0, self.punch_ids.ids)],
                'shift_day': self.shift_day, 'check_in': self.check_in,
                'check_out': self.check_out, 'note': self.note.strip(),
                'counts_as_forgotten': self.counts_as_forgotten,
                'requested_by_id': self.env.uid,
            })
            return {
                'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {
                    'title': _("Sent for approval"),
                    'message': _("The day changes once HR confirms it."),
                    'type': 'success',
                    'next': {'type': 'ir.actions.act_window_close'},
                },
            }

        attendance = self.punch_ids._retail_confirm_manually(
            self.check_in, self.check_out, self.note, self.shift_day,
            counts_as_forgotten=self.counts_as_forgotten)

        # Re-judge the day straight away rather than waiting for the hourly cron. The day this
        # was confirmed from is sitting on somebody's screen saying "forgotten punch, a quarter
        # day deducted", and leaving that there for up to an hour after it has been answered is
        # how a queue gets worked twice. sudo because rebuilding reads the roster and the policy
        # through hr.version, which the person who just decided this may not read.
        if self.shift_day and self.employee_id:
            self.env['retail.attendance.day'].sudo()._cron_build_days(
                employee_ids=self.employee_id.ids,
                date_from=self.shift_day - timedelta(days=1),
                date_to=self.shift_day + timedelta(days=1))

        # Opened with the person's branch among the ticked companies, when the user is allowed it:
        # HR reads every branch it is allowed whatever is ticked, but Odoo's own rule on
        # hr.attendance reads the ticked ones only, so a day confirmed on a branch not ticked
        # saved, then failed to open, and pressed again said the scans were already taken.
        companies = self.env.companies.ids
        company = attendance.sudo().employee_id.company_id
        if company and company.id not in companies and company in self.env.user.company_ids:
            companies = companies + [company.id]
        return {
            'type': 'ir.actions.act_window',
            'name': _('Confirmed Attendance'),
            'res_model': 'hr.attendance',
            'res_id': attendance.id,
            'view_mode': 'form',
            'context': {'allowed_company_ids': companies},
        }
