import logging
from datetime import timedelta
from zoneinfo import ZoneInfo

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class HrAttendanceManual(models.Model):
    """A mark saying this attendance came from a person's judgement, not from the terminals.

    Everything else in this module exists to make attendance derivable from evidence: the raw
    scans are never edited, pairing is reversible, and every figure can be traced back to a finger
    on a reader. A hand-confirmed record breaks that chain on purpose, and the break has to be
    visible -- otherwise the whole table is only as trustworthy as its least traceable row, and
    nobody can tell which row that is.
    """
    _inherit = 'hr.attendance'

    retail_manually_confirmed = fields.Boolean(
        string="Confirmed by Hand", readonly=True, copy=False, index=True,
        help="This record was not produced by pairing scans. Somebody looked at a day the rules "
             "could not resolve and decided it was an ordinary day.")
    retail_manual_by = fields.Many2one(
        'res.users', string="Confirmed By", readonly=True, copy=False)
    retail_manual_on = fields.Datetime(
        string="Confirmed On", readonly=True, copy=False)
    retail_manual_note = fields.Text(
        string="Reason", readonly=True, copy=False,
        help="Why it was confirmed by hand. In a dispute this is the only thing that explains "
             "where the record came from.")
    retail_counts_as_forgotten = fields.Boolean(
        string="Still a Forgotten Punch", readonly=True, copy=False,
        help="HR entered the scan that was missing so the hours are right, and kept the day a "
             "forgotten punch: it stays on the month's forgotten-punch ladder.")
    retail_new_hire_training = fields.Boolean(
        string="New Employee in Training", readonly=True, copy=False, index=True,
        help="Entered by hand for a new employee in training, before their fingerprint was on "
             "the terminal: the one case HR records attendance by hand directly.")

    # ------------------------------------------------------------------ a new employee's days

    # Recorded at once, without the General Manager. Everybody else's day still comes from the
    # terminals; HR's confirmation by hand of a lost scan waited for the General Manager, and is
    # HR's own decision since (RetailManualAttendanceRequest).
    NEW_HIRE_DAYS = 3

    @api.model
    def _retail_new_hire_since(self):
        """The earliest hire date that still counts as new: three days back, on the branches'
        clock."""
        return self.env['res.company']._retail_today() - timedelta(days=self.NEW_HIRE_DAYS)

    @api.model
    def _retail_new_hire_domain(self):
        """The employees a new hire's attendance may be entered for: hired in the last three
        days. Without a hire date nobody can say they are new, so they are never offered."""
        today = self.env['res.company']._retail_today()
        return [('hire_date', '>=', fields.Date.to_string(self._retail_new_hire_since())),
                ('hire_date', '<=', fields.Date.to_string(today))]

    @api.model
    def _retail_record_new_hire(self, employee, check_in, check_out, reason, in_training):
        """Enter a new employee's day by hand, stamped as such, and judge the day again.

        Every rule is checked here and not only on the dialog: the employee list offers new hires
        alone, but a call made around it must meet the same rules."""
        self.env['retail.attendance.punch']._retail_check_manual_approver()
        if not in_training:
            raise UserError(_(
                "Attendance is entered by hand only for a new employee in training. Tick the box "
                "to say this is one; anybody else's day comes from the terminals."))
        reason = (reason or '').strip()
        if not reason:
            raise UserError(_("Write why this attendance is entered by hand."))
        if not (check_in and check_out):
            raise UserError(_("Enter both when they came and when they left."))
        if check_out <= check_in:
            raise UserError(_("They cannot leave before they came."))
        if check_out > fields.Datetime.now():
            raise UserError(_("Attendance cannot be entered for a time that has not come yet."))

        employee = employee.sudo()
        hired = employee.hire_date
        if not hired or hired < self._retail_new_hire_since() \
                or hired > self.env['res.company']._retail_today():
            raise UserError(_(
                "%(name)s is not a new employee: attendance is entered by hand only for somebody "
                "hired in the last %(days)s days, by the hire date on their file.",
                name=employee.name, days=self.NEW_HIRE_DAYS))

        tz = self.env['retail.attendance.punch']._pairing_settings()['tz']
        local = check_in.replace(tzinfo=ZoneInfo('UTC')).astimezone(tz)
        day = employee._retail_shift_day_for(local)[0]
        if day < hired:
            raise UserError(_(
                "%(name)s was hired on %(hired)s, so %(day)s is before they joined.",
                name=employee.name, hired=hired, day=day))
        self.env['retail.attendance.month.close']._retail_assert_open(employee, [day])
        if self.sudo().search_count([
                ('employee_id', '=', employee.id), ('check_in', '<', check_out),
                '|', ('check_out', '=', False), ('check_out', '>', check_in)], limit=1):
            raise UserError(_(
                "%(name)s already has attendance at that time. Open the day to see it.",
                name=employee.name))

        attendance = self.sudo().create({
            'employee_id': employee.id,
            'check_in': check_in,
            'check_out': check_out,
            'retail_shift_day': day,
            'retail_manually_confirmed': True,
            'retail_new_hire_training': True,
            'retail_manual_by': self.env.uid,
            'retail_manual_on': fields.Datetime.now(),
            'retail_manual_note': reason,
        })
        attendance.message_post(body=Markup('%s<br/>%s') % (
            _("Entered by hand by %(who)s for a new employee in training.",
              who=self.env.user.name),
            _("Reason: %(note)s", note=reason)))
        # Judged now, not at the next hourly run: HR looks for the day straight after saving.
        self.env['retail.attendance.day'].sudo()._cron_build_days(
            employee_ids=employee.ids, date_from=day - timedelta(days=1),
            date_to=day + timedelta(days=1))
        _logger.info("retail attendance: %s entered %s by hand for new employee %s",
                     self.env.user.login, attendance.id, employee.id)
        return attendance


class RetailAttendancePunchManual(models.Model):
    """The manual-confirmation route, kept entirely separate from the pairing rule.

    Nothing here calls into _cron_build_attendances or _may_pair, and nothing there knows this
    exists. That separation is the feature: "the system worked it out" and "a person decided"
    must stay two different answers to the question of where an attendance came from.
    """
    _inherit = 'retail.attendance.punch'

    # HR only. The branch manager held this, when the owner took it away: a forgotten punch is not
    # something a branch confirms -- it climbs its ladder (a warning, then a quarter day, then half
    # a day), and the only way past it is HR deciding the scan was lost.
    MANUAL_APPROVAL_GROUPS = (
        'hr.group_hr_user',
    )

    def _retail_check_manual_approver(self):
        user = self.env.user
        if any(user.has_group(group) for group in self.MANUAL_APPROVAL_GROUPS):
            return
        raise UserError(_(
            "Confirming attendance by hand is limited to HR.\n\n"
            "It overrides what the terminals recorded, so it is deliberately not something any "
            "user can do."))

    def _retail_check_not_own_day(self):
        """A day of one's own confirmed by hand takes away one's own forgotten-punch deduction,
        so another HR officer decides it, as nobody waives their own deduction (refuse_own_pay in
        ar_payroll). Kept when HR's confirmation stopped waiting for the General Manager."""
        if not self.env.su and self.env.user in self.sudo().employee_id.user_id:
            raise UserError(_("This is your own day; another HR officer confirms it by hand."))

    def _retail_manual_days(self, shift_day=None):
        """The shift days these scans belong to, with `shift_day` if given -- read from the scans
        themselves, so a day typed into the dialog cannot steer the closed-month check."""
        settings = self._pairing_settings()
        days = {shift_day} if shift_day else set()
        for punch in self.sudo():
            local = punch.punch_time.replace(tzinfo=ZoneInfo('UTC')).astimezone(settings['tz'])
            days.add(punch.employee_id._retail_shift_day_for(local)[0])
        return days

    def _retail_check_month_open(self, shift_day=None):
        for employee in self.sudo().employee_id:
            self.env['retail.attendance.month.close']._retail_assert_open(
                employee, self.filtered(lambda p, e=employee: p.sudo().employee_id == e)
                ._retail_manual_days(shift_day))

    def action_open_manual_wizard(self):
        """Open the override dialog for the selected scans."""
        self._retail_check_manual_approver()
        if not self:
            raise UserError(_("Select the scans for the day you want to confirm."))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Confirm Attendance by Hand'),
            'res_model': 'retail.manual.attendance.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'active_ids': self.ids},
        }

    def _retail_confirm_manually(self, check_in, check_out, note, shift_day=None,
                                     counts_as_forgotten=False):
        """Create the attendance a person decided on, and stamp everything about that decision.

        `counts_as_forgotten`: the missing scan is entered and the day is still a forgotten
        punch -- the hours come right, the deduction stays."""
        self._retail_check_manual_approver()
        # The DECISION is the user's and was just checked. The READS are the system's: almost
        # everything on hr.employee is delegated from hr.version, and resolving any of it needs
        # version_id, which not every approver may read: an AccessError about a field they never
        # asked for, the trap already recorded against the wage fields. Authority and data access
        # are separate questions.
        records = self.sudo()
        employees = records.mapped('employee_id')
        if len(employees) != 1:
            raise UserError(_("Confirm one employee's day at a time."))
        if not (note or '').strip():
            raise UserError(_(
                "Write why this is being confirmed by hand. A blank reason turns a considered "
                "decision into an unexplained edit."))

        already = records.filtered('attendance_id')
        if already:
            raise UserError(_(
                "%(count)s of these scans already belong to an attendance record. Use Pair Again "
                "if that record is wrong, so the old one is removed rather than duplicated.",
                count=len(already)))
        self._retail_check_month_open(shift_day)

        attendance = self.env['hr.attendance'].sudo().create({
            'employee_id': employees.id,
            'check_in': check_in,
            'check_out': check_out,
            'retail_shift_day': shift_day or False,
            'retail_manually_confirmed': True,
            'retail_counts_as_forgotten': bool(counts_as_forgotten),
            'retail_manual_by': self.env.uid,
            'retail_manual_on': fields.Datetime.now(),
            'retail_manual_note': note.strip(),
        })

        # The scans keep their evidence and gain the link, exactly as pairing would leave them --
        # so the trail from a calculated hour back to a raw scan is unbroken either way.
        records.write({
            'state': 'processed',
            'attendance_id': attendance.id,
            'error_message': False,
            'pairing_warning': _(
                "Confirmed by hand by %(who)s on %(when)s. %(note)s",
                who=self.env.user.name,
                when=fields.Date.context_today(self),
                note=note.strip()),
        })

        # Markup, or message_post escapes the line break; the % escapes the translated parts, and
        # with them the note HR typed.
        attendance.message_post(body=Markup('%s<br/>%s') % (
            _("Confirmed by hand by %(who)s, from %(count)s scan(s) that pairing could not "
              "resolve.", who=self.env.user.name, count=len(self)),
            _("Reason: %(note)s", note=note.strip())))

        _logger.info(
            "retail attendance: %s confirmed %s by hand for employee %s from %s punches",
            self.env.user.login, attendance.id, employees.id, len(self))
        return attendance


class RetailManualAttendanceRequest(models.Model):
    """A confirmation by hand, waiting for approval.

    A forgotten punch and the days it deducts are the rules' answer, worked out automatically. HR
    may still say a scan was lost -- but that changes what the rules decided, so
    it was not applied until the General Manager confirmed it. Since an HR officer's
    own confirmation applies at once; a request is what somebody who does not decide HR's work makes, and HR
    confirms it, as it does those still waiting from before. Until then the day keeps the rules'
    verdict.
    """
    _name = 'retail.manual.attendance.request'
    _description = "Attendance Confirmed by Hand, Waiting for Approval"
    # The General Manager holds write on the requests (for his refusal reason); what was asked for
    # and what was decided are the buttons' alone, or a write over RPC confirmed a day by itself.
    _inherit = ['mail.thread', 'retail.guarded.state', 'retail.dated.branch.mixin']
    _order = 'state_rank, id desc'
    _retail_guarded_fields = ('state', 'decided_by_id', 'decided_on', 'attendance_id',
                                  'employee_id', 'punch_ids', 'shift_day', 'check_in',
                                  'check_out', 'note', 'requested_by_id')
    _retail_branch_date = 'shift_day'

    employee_id = fields.Many2one('hr.employee', string="Employee", required=True, readonly=True,
                                  index=True, ondelete='cascade')
    department_id = fields.Many2one(
        'hr.department', compute='_compute_retail_dated_branch', store=True, index=True,
        readonly=True, string='Department',
        help="The branch the employee belonged to on this record's own date, not the one they"
             " are in today: a transfer leaves the past where it happened.")
    punch_ids = fields.Many2many('retail.attendance.punch', 'retail_manual_request_punch_rel',
                                 'request_id', 'punch_id', string="Scans", readonly=True)
    shift_day = fields.Date(string="Day", readonly=True)
    check_in = fields.Datetime(string="Check In", required=True, readonly=True)
    check_out = fields.Datetime(string="Check Out", required=True, readonly=True)
    note = fields.Text(string="HR's reason", required=True, readonly=True)
    counts_as_forgotten = fields.Boolean(string="Count as a Forgotten Punch", readonly=True)
    state = fields.Selection([('pending', "Waiting for approval"), ('confirmed', "Confirmed"),
                              ('refused', "Refused")], default='pending', required=True,
                             readonly=True, tracking=True, index=True)
    state_rank = fields.Integer(compute='_compute_state_rank', store=True)
    requested_by_id = fields.Many2one('res.users', string="Changed by (HR)", readonly=True,
                                      default=lambda self: self.env.user)
    decided_by_id = fields.Many2one('res.users', string="Decided by", readonly=True)
    decided_on = fields.Datetime(string="Decided on", readonly=True)
    refusal_reason = fields.Char(string="Why refused")
    attendance_id = fields.Many2one('hr.attendance', string="Attendance", readonly=True)

    @api.depends('state')
    def _compute_state_rank(self):
        for request in self:
            request.state_rank = 0 if request.state == 'pending' else 1

    def _compute_display_name(self):
        for request in self:
            request.display_name = "%s - %s" % (request.employee_id.name or '',
                                                request.shift_day or '')

    @api.model_create_multi
    def create(self, vals_list):
        requests = super().create(vals_list)
        # HR confirms them now, so HR is told, the person asking aside.
        Board = self.env['retail.task.board']
        for request in requests:
            Board._retail_tell_hr(
                _("Retail Chain · HR changed attendance"),
                _("%(hr)s confirmed %(name)s's day of %(day)s by hand: %(note)s. It waits for "
                  "your confirmation.", hr=request.requested_by_id.name,
                  name=request.employee_id.sudo().name, day=request.shift_day or '',
                  note=request.note),
                'manual_attendance_requests',
                action='ar_attendance.action_manual_attendance_request',
                about=request.employee_id)
        return requests

    def _check_approver(self):
        """Whoever decides HR's work (res.users._retail_decides_hr_work), and never on a day
        of their own."""
        if not (self.env.su or self.env.user._retail_decides_hr_work()):
            raise UserError(_("Only HR confirms a day changed by hand."))
        if not self.env.su and self.env.user in self.sudo().employee_id.user_id:
            raise UserError(_("This is your own day; another HR officer confirms it by hand."))

    def action_confirm(self):
        self._check_approver()
        for request in self.filtered(lambda r: r.state == 'pending'):
            # As the officer who decided it: the attendance carries their name as the one who
            # confirmed it, and the approval is written beside it.
            attendance = request.punch_ids.with_user(request.requested_by_id) \
                ._retail_confirm_manually(request.check_in, request.check_out, request.note,
                                              request.shift_day,
                                              counts_as_forgotten=request.counts_as_forgotten)
            attendance.sudo().message_post(body=_(
                "Confirmed by %(name)s.", name=self.env.user.name))
            request.sudo().write({'state': 'confirmed', 'attendance_id': attendance.id,
                                  'decided_by_id': self.env.uid,
                                  'decided_on': fields.Datetime.now()})
            if request.shift_day:
                self.env['retail.attendance.day'].sudo()._cron_build_days(
                    employee_ids=request.employee_id.ids,
                    date_from=request.shift_day - timedelta(days=1),
                    date_to=request.shift_day + timedelta(days=1))
        return True

    def action_refuse(self):
        self._check_approver()
        return self.env['retail.gm.refuse.wizard']._open_for_approver(
            self.filtered(lambda r: r.state == 'pending'))

    def _retail_gm_refuse(self, note):
        self._check_approver()
        Wizard = self.env['retail.gm.refuse.wizard']
        for request in self.filtered(lambda r: r.state == 'pending'):
            request.sudo().write({'state': 'refused', 'decided_by_id': self.env.uid,
                                  'decided_on': fields.Datetime.now(),
                                  'refusal_reason': note or False})
            request.sudo().message_post(body=_("Refused by %(name)s.%(note)s",
                                               name=self.env.user.name,
                                               note=(" " + note) if note else ""))
            Wizard._tell_requester(request.requested_by_id, _(
                "confirming %(name)s's day of %(day)s by hand",
                name=request.employee_id.sudo().name, day=request.shift_day or ''), note)
