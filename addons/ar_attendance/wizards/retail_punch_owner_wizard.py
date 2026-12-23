from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date

from ..models.retail_owner_correction import PREVIEW_DAYS, _local_day


class RetailPunchOwnerWizard(models.TransientModel):
    """«تصحيح صاحب البصمة».

    HR names a terminal, a number, whose its scans really are, and from when; the scans of that
    number sitting on anybody else in those days move to them, and everything made from them is
    made again (retail.device.enrolment._retail_correct_owner). Opened from the
    enrolment, from a scan, and from the list of numbers whose scans are on more than one person.

    It shows what it would do before HR presses anything -- how many scans, whose they are now,
    which days, how many attendances are paired again, which of the other person's days are left
    with no scan -- or why it cannot, in the words the correction itself refuses with: both read
    _retail_owner_plan.

    When the number is enrolled to somebody else now, the enrolment is pointed at the right
    person first, by default -- a plain write, which by itself moves no scan already on somebody
    (a number passed to a new hire leaves the old owner's scans where they are) -- and then the
    correction runs. Not by default when an until date is given: a stretch in the past is being
    corrected, and the number may have passed on, rightly, since.
    """
    _name = 'retail.punch.owner.wizard'
    _description = "Correct Who These Scans Belong To"

    device_id = fields.Many2one('retail.biometric.device', string="Terminal", required=True)
    device_user_id = fields.Char(string="Number", required=True)
    employee_id = fields.Many2one(
        'hr.employee', string="The Right Employee", required=True,
        help="Whose scans these really are. They move to this person.")
    date_from = fields.Date(
        string="From", required=True, compute='_compute_date_from', store=True, readonly=False,
        help="The first day whose scans move. Filled in with the day of the first scan of the "
             "latest stretch this number spent on somebody else; nothing before it moves.")
    date_to = fields.Date(
        string="Until",
        help="The last day whose scans move. Left empty, everything from the first day on.")
    enrolled_employee_id = fields.Many2one(
        'hr.employee', string="Enrolled to Now", compute='_compute_enrolled')
    enrolment_elsewhere = fields.Boolean(compute='_compute_enrolled')
    enrolment_note = fields.Char(compute='_compute_enrolled')
    repoint_enrolment = fields.Boolean(
        string="Enrol the number to them from now on",
        compute='_compute_repoint_enrolment', store=True, readonly=False,
        help="The number is enrolled to somebody else now. Ticked, it is enrolled to the right "
             "employee first, so its next scans go to them too. Leave it unticked when the "
             "number has passed to somebody else since the until date.")

    preview_scan_count = fields.Integer(string="Scans to Move", compute='_compute_preview')
    preview_from = fields.Char(
        string="On Now", compute='_compute_preview',
        help="Whose these scans are now, and how many of each.")
    preview_days = fields.Char(string="Days", compute='_compute_preview')
    preview_attendance_count = fields.Integer(
        string="Attendances Paired Again", compute='_compute_preview',
        help="Attendances made from these scans. They are taken apart and paired again, the "
             "right person's from these scans and the other person's from what is left.")
    preview_emptied = fields.Char(
        string="Days Left With No Scan", compute='_compute_preview',
        help="Days of the person the scans leave on which no scan of theirs is left. They are "
             "judged again from what is left: a day they were rostered on is an absence.")
    preview_refusal = fields.Text(string="Cannot Be Done", compute='_compute_preview')

    # ------------------------------------------------------------------ opening

    @api.model
    def _retail_open(self, device, code, employee):
        return {
            'type': 'ir.actions.act_window',
            'name': _("Correct Who These Scans Belong To"),
            'res_model': self._name,
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_device_id': device.id,
                        'default_device_user_id': (code or '').strip(),
                        'default_employee_id': employee.id or False},
        }

    # ------------------------------------------------------------------ what it shows

    def _retail_enrolment(self):
        """The enrolment row of this number on this terminal, archived or not."""
        self.ensure_one()
        code = (self.device_user_id or '').strip()
        if not (self.device_id and code):
            return self.env['retail.device.enrolment']
        return self.env['retail.device.enrolment'].sudo().with_context(
            active_test=False).search([('device_id', '=', self.device_id.id),
                                       ('device_user_id', '=', code)], limit=1)

    @api.depends('device_id', 'device_user_id', 'employee_id')
    def _compute_enrolled(self):
        for wizard in self:
            enrolment = wizard._retail_enrolment()
            holder = enrolment.employee_id if enrolment.active else self.env['hr.employee']
            wizard.enrolled_employee_id = holder
            wizard.enrolment_elsewhere = bool(
                wizard.device_id and (wizard.device_user_id or '').strip()
                and wizard.employee_id and holder != wizard.employee_id)
            if not wizard.enrolment_elsewhere:
                wizard.enrolment_note = False
            elif holder:
                wizard.enrolment_note = _(
                    "Number %(number)s on this terminal is enrolled to %(name)s now, so the "
                    "scans it sends from now on go to them.",
                    number=wizard.device_user_id.strip(), name=holder.name)
            else:
                wizard.enrolment_note = _(
                    "Number %(number)s on this terminal is enrolled to nobody now.",
                    number=wizard.device_user_id.strip())

    @api.depends('device_id', 'device_user_id', 'employee_id', 'date_to')
    def _compute_repoint_enrolment(self):
        for wizard in self:
            enrolment = wizard._retail_enrolment()
            holder = enrolment.employee_id if enrolment.active else self.env['hr.employee']
            wizard.repoint_enrolment = bool(
                wizard.employee_id and holder != wizard.employee_id and not wizard.date_to)

    @api.depends('device_id', 'device_user_id', 'employee_id')
    def _compute_date_from(self):
        Enrolment = self.env['retail.device.enrolment']
        tz = self.env['retail.attendance.punch']._pairing_settings()['tz']
        for wizard in self:
            first = Enrolment._retail_first_wrong_scan(
                wizard.device_id, wizard.device_user_id, wizard.employee_id)
            wizard.date_from = _local_day(first.punch_time, tz) if first else wizard.date_from

    @api.depends('device_id', 'device_user_id', 'employee_id', 'date_from', 'date_to')
    def _compute_preview(self):
        Enrolment = self.env['retail.device.enrolment']
        tz = self.env['retail.attendance.punch']._pairing_settings()['tz']
        comma = "، " if (self.env.lang or '').startswith('ar') else ", "

        def listed(days):
            """The first days by date, and how many more: a month of them is a wall nobody
            reads."""
            shown = comma.join(format_date(self.env, day, date_format='dd/MM/yyyy')
                               for day in days[:PREVIEW_DAYS])
            if len(days) > PREVIEW_DAYS:
                shown += _(" and %(more)s more", more=len(days) - PREVIEW_DAYS)
            return shown

        for wizard in self:
            plan = Enrolment._retail_owner_plan(
                wizard.device_id, wizard.device_user_id, wizard.employee_id, wizard.date_from,
                wizard.date_to)
            plan['refusal'] = wizard._retail_own_refusal(plan) or plan['refusal']
            scans = plan['scans']
            wizard.update({
                'preview_scan_count': len(scans),
                'preview_from': comma.join(
                    "%s (%s)" % (owner.sudo().name, len(scans.filtered(
                        lambda scan, o=owner: scan.employee_id == o)))
                    for owner in scans.employee_id) or False,
                'preview_days': listed(sorted(
                    {_local_day(scan.punch_time, tz) for scan in scans})) or False,
                'preview_attendance_count': len(plan['attendances']),
                'preview_emptied': "; ".join(
                    "%s (%s)" % (owner.name, listed(left))
                    for owner, left in plan['emptied'].items()) or False,
                'preview_refusal': plan['refusal'] or False,
            })

    def _retail_own_refusal(self, plan):
        """Nobody moves scans onto their own file or off it: the move decides those days, and
        nobody decides their own (the HR decision on a day and a confirmation by hand refuse
        one's own the same way). Another HR officer corrects them."""
        self.ensure_one()
        own = self.env.user.employee_ids
        if own and own & (self.employee_id | plan['scans'].employee_id):
            return _("These scans are on your own attendance or would move onto it, so another "
                     "HR officer corrects them.")
        return False

    # ------------------------------------------------------------------ doing it

    def action_confirm(self):
        self.ensure_one()
        # Whoever decides HR's work, as for every other act of HR's own (res.users.
        # _retail_decides_hr_work): somebody who holds HR's group only to watch does not.
        if not self.env.user._retail_decides_hr_work():
            raise UserError(_("Only HR corrects who a number's scans belong to."))
        Enrolment = self.env['retail.device.enrolment']
        code = (self.device_user_id or '').strip()
        own = self._retail_own_refusal(Enrolment._retail_owner_plan(
            self.device_id, code, self.employee_id, self.date_from, self.date_to))
        if own:
            raise UserError(own)
        enrolment = self._retail_enrolment()
        holds = enrolment.active and enrolment.employee_id == self.employee_id
        if self.repoint_enrolment and not holds:
            if enrolment.active:
                # A plain write, as anybody re-pointing the number makes it: it attaches what
                # waited on nobody and moves nothing already on somebody. The correction below
                # is what moves those, within the dates HR gave.
                enrolment.with_env(self.env).write({'employee_id': self.employee_id.id})
            else:
                enrolment = Enrolment._retail_enrol(self.device_id, code, self.employee_id)
            holds = True
        if holds:
            result = enrolment.sudo()._retail_correct_owner(self.date_from, self.date_to)
        else:
            result = Enrolment._retail_move_scans(
                self.device_id, code, self.employee_id, self.date_from, self.date_to)
        if not result['scans']:
            raise UserError(_(
                "No scan of number %(number)s in those days sits on anybody but %(name)s, so "
                "there is nothing to move.", number=code, name=self.employee_id.name))
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {
                'title': _("Scans moved"),
                'message': _(
                    "%(count)s scans of number %(number)s are %(name)s's now. %(attendances)s "
                    "attendances were taken apart and paired again, and %(days)s days judged "
                    "again.", count=result['scans'], number=code, name=self.employee_id.name,
                    attendances=result['attendances_unwound'], days=result['days_rebuilt']),
                'type': 'success',
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }
