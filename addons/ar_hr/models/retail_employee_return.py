"""Who left, and how somebody who left comes back (HR's change list, items 9 and 10).

Leaving still archives the person: attendance, payroll, the terminals and the reports all read
"archived" as "gone", so that stays as it is. What HR asked for on top of it:

  * the leaver keeps a status of their own -- resigned, or stopped coming -- instead of vanishing
    into the archive (rc_status, and the "Former employees" list);
  * coming back is HR's "Return to work", never "Unarchive". It brings the person back under the same code, on a new contract
    from the return date. The request behind it keeps how and when they left: Odoo's own unarchive
    wipes the departure reason and date from the file, so it is the one record of it left.
"""
from datetime import timedelta

from markupsafe import Markup

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import UserError

# Not decided yet. Nothing sets 'hr_approved' any more: it is a request HR approved while the
# General Manager still had the last word, and it waits for HR like a draft.
OPEN_STATES = ('draft', 'hr_approved')
STATUS = [('working', "Working"), ('resigned', "Resigned"), ('absconded', "Stopped coming")]


class HrEmployeeStatus(models.Model):
    _inherit = 'hr.employee'

    # Copies of what the file says, stored so the Former employees list reads them in one query
    # and the General Manager, who may not read the departure fields themselves, sees them too.
    rc_status = fields.Selection(
        STATUS, string="Status", compute='_compute_rc_status', store=True, index=True,
        groups="hr.group_hr_user,ar_hr.group_ceo")
    rc_status_date = fields.Date(
        string="Left on", compute='_compute_rc_status', store=True,
        groups="hr.group_hr_user,ar_hr.group_ceo")
    rc_status_reason_id = fields.Many2one(
        'hr.departure.reason', string="Reason for leaving", compute='_compute_rc_status',
        store=True, groups="hr.group_hr_user,ar_hr.group_ceo")

    @api.depends('active', 'departure_reason_id', 'departure_date')
    def _compute_rc_status(self):
        # By xml id, not by name: HR renames the reasons.
        absconded = self.env.ref('ar_hr.departure_reason_absconded', raise_if_not_found=False)
        for employee in self:
            reason = employee.departure_reason_id
            if employee.active:
                employee.rc_status = 'working'
            else:
                employee.rc_status = 'absconded' if absconded and reason == absconded \
                    else 'resigned'
            # A departure date written ahead, at a resignation's acceptance, is not "left" yet.
            employee.rc_status_date = employee.departure_date if not employee.active else False
            employee.rc_status_reason_id = reason

    def write(self, vals):
        # The only door back is "Return to work". Unarchiving a leaver from the list or over RPC
        # would leave no return date, no new contract and no record of how they left; the return
        # itself runs as the system (env.su). A context key would not do: a client sets any
        # context it likes.
        if not self.env.su and {'active', 'departure_reason_id', 'departure_date'} & vals.keys():
            archived = self.sudo().filtered(lambda e: not e.active)
            if vals.get('active'):
                gone = archived.filtered('departure_reason_id')
                if gone:
                    raise UserError(_(
                        "%(name)s left the company. HR brings them back with the “Return to "
                        "work” button on their file or on the Former Employees list.",
                        name=gone[0].name))
            # Nor around it: the reason edited away first, then the unarchive. A departure not
            # recorded yet is still filled in: Odoo's departure wizard archives first and writes
            # the reason and the date just after.
            recorded = archived.filtered('departure_reason_id')
            for name in ('departure_reason_id', 'departure_date'):
                if name not in vals or not recorded:
                    continue
                new = self._fields[name].convert_to_cache(vals[name], self) or False
                if name == 'departure_reason_id':
                    changed = recorded.filtered(lambda e: e.departure_reason_id.id != new)
                else:
                    changed = recorded.filtered(lambda e: e.departure_date != new)
                if changed:
                    raise UserError(_(
                        "%(name)s left the company: how and when they left stays as recorded.",
                        name=changed[0].name))
        return super().write(vals)

    def action_open_correct_leaving_date(self):
        """HR's door to the last working day the lock above closes to everybody else."""
        self.ensure_one()
        self.env['retail.leaving.date.correct']._retail_check_hr()
        return {
            'type': 'ir.actions.act_window', 'res_model': 'retail.leaving.date.correct',
            'view_mode': 'form', 'target': 'new', 'name': _("Correct leaving date"),
            'context': {'default_employee_id': self.id},
        }

    def action_open_return_to_work(self):
        self.ensure_one()
        self.env['retail.employee.return']._retail_check_hr()
        return {
            'type': 'ir.actions.act_window', 'res_model': 'retail.return.to.work',
            'view_mode': 'form', 'target': 'new', 'name': _("Return to work"),
            'context': {'default_employee_id': self.id},
        }

    def _retail_check_leaving_date_correctable(self):
        """Raise while something already rests on the leaving date; ar_payroll adds the
        settlement."""
        waiting = self.env['retail.employee.return'].sudo().search(
            [('employee_id', 'in', self.ids), ('state', 'in', OPEN_STATES)],
            limit=1)
        if waiting:
            raise UserError(_(
                "%(name)s has a return request waiting, made on the leaving date as it is. "
                "Refuse or finish it first.", name=waiting.employee_id.name))


    def _retail_leaving_date_corrected(self, old, new):
        """What else follows a corrected leaving date; ar_payroll moves the draft settlements.
        Returns a sentence for the note, or an empty string."""
        return ''


class RetailLeavingDateCorrect(models.TransientModel):
    _name = 'retail.leaving.date.correct'
    _description = "Correct Leaving Date"

    employee_id = fields.Many2one('hr.employee', string="Employee", required=True,
                                  readonly=True, context={'active_test': False})
    old_date = fields.Date(string="Left on", compute='_compute_old_date')
    new_date = fields.Date(string="Correct leaving date", required=True)
    reason = fields.Text(string="Reason", required=True)

    @api.depends('employee_id')
    def _compute_old_date(self):
        for wizard in self:
            wizard.old_date = wizard.employee_id.sudo().departure_date

    @api.model
    def _retail_check_hr(self):
        if not (self.env.su or self.env.user.has_group('hr.group_hr_user')):
            raise UserError(_("Only HR corrects a leaving date."))

    def action_apply(self):
        self.ensure_one()
        self._retail_check_hr()
        employee = self.employee_id.sudo().with_context(active_test=False)
        old, new = employee.departure_date, self.new_date
        if employee.active or not employee.departure_reason_id or not old:
            raise UserError(_("Only the leaving date of somebody who left is corrected here."))
        if not (self.reason or '').strip():
            raise UserError(_("Write why the leaving date is corrected."))
        if new == old:
            raise UserError(_("That is already the leaving date."))
        employee._retail_check_leaving_date_correctable()
        ended = employee.version_ids.filtered(lambda v: v.contract_date_end == old)
        if any(v.contract_date_start and v.contract_date_start > new for v in ended):
            raise UserError(_("The leaving date cannot come before the contract started."))
        # As the system: the lock refuses everybody else. The contract ended on the leaving day
        # follows it, and the attendance side re-judges the days in between (its write hook).
        ended.write({'contract_date_end': new})
        employee.write({'departure_date': new})
        followed = employee._retail_leaving_date_corrected(old, new)
        note = _("Leaving date corrected from %(old)s to %(new)s by %(who)s: %(reason)s",
                 old=old, new=new, who=self.env.user.name, reason=self.reason.strip())
        employee.message_post(body=Markup('<p>%s</p>') % (
            "%s %s" % (note, followed) if followed else note))
        return {'type': 'ir.actions.act_window_close'}


class RetailEmployeeReturn(models.Model):
    _name = 'retail.employee.return'
    _description = "Employee Return"
    _inherit = ['mail.thread', 'mail.activity.mixin', 'retail.guarded.state']
    _order = 'id desc'
    _rec_name = 'employee_id'

    _retail_guarded_fields = (
        'state', 'hr_approved_by', 'hr_approved_on', 'gm_approved_by', 'gm_approved_on',
        'left_status', 'left_date', 'left_reason_id', 'branch_id', 'job_id')

    employee_id = fields.Many2one(
        'hr.employee', string="Employee", required=True, index=True, ondelete='restrict',
        tracking=True, domain=[('active', '=', False)], context={'active_test': False})
    company_id = fields.Many2one(related='employee_id.company_id', store=True, index=True)
    employee_code = fields.Char(related='employee_id.employee_code')
    employee_name = fields.Char(related='employee_id.name', string="Name")
    left_status = fields.Selection(
        STATUS, string="Left as", compute='_compute_left', store=True, readonly=True)
    left_date = fields.Date(string="Left on", compute='_compute_left', store=True,
                            readonly=True)
    left_reason_id = fields.Many2one('hr.departure.reason', string="Reason for leaving",
                                     compute='_compute_left', store=True, readonly=True)
    branch_id = fields.Many2one('hr.department', string="Branch", compute='_compute_left',
                                store=True, readonly=True)
    job_id = fields.Many2one('hr.job', string="Job", compute='_compute_left', store=True,
                             readonly=True)
    return_date = fields.Date(string="Back on", required=True, tracking=True)
    state = fields.Selection(
        [('draft', "Draft"), ('hr_approved', "Approved by HR"),
         ('approved', "Approved"), ('refused', "Refused")],
        default='draft', required=True, index=True, tracking=True, readonly=True)
    # gm_approved_by/on are what the General Manager's step recorded; nothing writes them now.
    hr_approved_by = fields.Many2one('res.users', string="HR approval by", readonly=True)
    hr_approved_on = fields.Datetime(string="HR approval on", readonly=True)
    gm_approved_by = fields.Many2one('res.users', string="Management approval by",
                                     readonly=True)
    gm_approved_on = fields.Datetime(string="Management approval on", readonly=True)
    refuse_reason = fields.Text(string="Reason for refusal", tracking=True)

    @api.depends('employee_id')
    def _compute_left(self):
        """Copied once, while the file still says it: approving the return clears it there."""
        for record in self:
            employee = record.employee_id.sudo()
            record.left_status = employee.rc_status if employee and not employee.active \
                else False
            record.left_date = employee.departure_date
            record.left_reason_id = employee.departure_reason_id
            record.branch_id = employee.department_id
            record.job_id = employee.job_id

    @api.constrains('employee_id', 'return_date', 'state')
    def _check_return(self):
        waiting = self.filtered(lambda r: r.state in OPEN_STATES)
        for record in waiting:
            employee = record.employee_id.sudo()
            if employee.active:
                raise UserError(_("%(name)s is still working here: only somebody who left "
                                  "comes back.", name=employee.name))
            record._check_return_date()
        if waiting:
            others = self.sudo().search([('employee_id', 'in', waiting.employee_id.ids),
                                         ('state', 'in', OPEN_STATES),
                                         ('id', 'not in', waiting.ids)])
            for record in waiting:
                twin = others.filtered(lambda r: r.employee_id == record.employee_id) or (
                    waiting - record).filtered(lambda r: r.employee_id == record.employee_id)
                if twin:
                    raise UserError(_(
                        "%(name)s already has a return request waiting. Decide that one first.",
                        name=record.employee_id.sudo().name))

    def _check_return_date(self):
        """After the day they left, and in a later pay cycle: the cycle they left in was settled
        and paid in full by their final settlement, and one settled payslip a cycle is the rule."""
        for record in self:
            left = record.left_date
            if not left:
                continue
            if record.return_date <= left:
                raise UserError(_("The return date comes after the day they left (%(day)s).",
                                  day=left))
            _start, cycle_end = self.env['res.company']._retail_financial_month(left)
            if record.return_date <= cycle_end:
                raise UserError(_(
                    "They left on %(left)s, in the pay cycle that ends on %(end)s, which their "
                    "final settlement pays. The return date falls in a later pay cycle: "
                    "%(first)s at the earliest.",
                    left=left, end=cycle_end, first=cycle_end + timedelta(days=1)))

    def _check_still_the_departure(self):
        """The person is still away, and away from the departure the request was made for: a
        draft from an earlier absence would bring them back into an employment they left since."""
        for record in self:
            employee = record.employee_id.sudo().with_context(active_test=False)
            if employee.active:
                raise UserError(_("%(name)s is already back.", name=employee.name))
            if (employee.departure_date, employee.departure_reason_id) != \
                    (record.left_date, record.left_reason_id):
                raise UserError(_(
                    "This request was made when %(name)s left on %(day)s. They have left again "
                    "since: refuse it and make a new one.", name=employee.name,
                    day=record.left_date))
            record._check_return_date()

    def write(self, vals):
        if not self.env.su and {'employee_id', 'return_date'} & vals.keys():
            if not self.env.user.has_group('hr.group_hr_user'):
                raise UserError(_("Only HR changes who comes back and when."))
            if any(r.state != 'draft' for r in self):
                raise UserError(_("The employee and the return date change only while the "
                                  "request is a draft."))
        return super().write(vals)

    def unlink(self):
        if any(r.state not in ('draft', 'refused') for r in self):
            raise UserError(_("Only a draft or a refused return request is deleted."))
        return super().unlink()

    # ------------------------------------------------------------------ the steps

    @api.model
    def _retail_check_hr(self):
        if not (self.env.su or self.env.user.has_group('hr.group_hr_user')):
            raise UserError(_("Only HR brings somebody back to work."))

    def action_hr_approve(self):
        """The person comes back: Odoo's own unarchive, and a new contract from the return date
        through Odoo's own create_contract (a new version). A contract still open from before
        is ended on the day they left first; one already ended is left as it is."""
        self.check_access('write')
        self._retail_check_hr()
        waiting = self.filtered(lambda r: r.state in OPEN_STATES)
        waiting._check_still_the_departure()
        for record in waiting:
            employee = record.employee_id.sudo().with_context(active_test=False)
            left = record.left_date
            employee.action_unarchive()
            if left:
                employee.version_ids.filtered(
                    lambda v: v.contract_date_start and v.contract_date_start <= left
                    and (not v.contract_date_end or v.contract_date_end > left)
                ).write({'contract_date_end': left})
            # Not sudo: Odoo's create_version drops it for the new version's own write, and an
            # HR officer may not write every contract field.
            employee.with_user(SUPERUSER_ID).create_contract(record.return_date)
            record.sudo().write({'state': 'approved', 'hr_approved_by': self.env.uid,
                                 'hr_approved_on': fields.Datetime.now()})
            employee._retail_return_attendance(left, self.env.user)
            record.sudo().activity_unlink(['mail.mail_activity_data_todo'])
            record.sudo().message_post(
                body=Markup('<p>%s</p>') % _(
                    "%(name)s is back at work from %(day)s, approved by %(who)s.",
                    name=employee.name, day=record.return_date, who=self.env.user.name),
                partner_ids=record.create_uid.partner_id.ids)
        return True

    def action_refuse(self):
        self.check_access('write')
        if not (self.env.su or self.env.user.has_group('hr.group_hr_user')):
            raise UserError(_("Only HR refuses a return."))
        waiting = self.filtered(lambda r: r.state in OPEN_STATES)
        if any(not (r.refuse_reason or '').strip() for r in waiting):
            raise UserError(_("Write why the return is refused first."))
        waiting.sudo().write({'state': 'refused'})
        waiting.sudo().activity_unlink(['mail.mail_activity_data_todo'])
        return True


class RetailReturnToWork(models.TransientModel):
    _name = 'retail.return.to.work'
    _description = "Return to Work"

    employee_id = fields.Many2one('hr.employee', string="Employee", required=True,
                                  readonly=True, context={'active_test': False})
    left_date = fields.Date(string="Left on", compute='_compute_left_date')
    return_date = fields.Date(string="Back on", required=True)
    note = fields.Text(string="Note")

    @api.depends('employee_id')
    def _compute_left_date(self):
        for wizard in self:
            wizard.left_date = wizard.employee_id.sudo().departure_date

    def action_apply(self):
        """The request and its approval in one step, as HR: the request's own rules decide."""
        self.ensure_one()
        request = self.env['retail.employee.return'].create({
            'employee_id': self.employee_id.id, 'return_date': self.return_date})
        if (self.note or '').strip():
            request.message_post(body=self.note.strip())
        request.action_hr_approve()
        return {'type': 'ir.actions.act_window_close'}


class RetailTaskBoardReturn(models.AbstractModel):
    _inherit = 'retail.task.board'

    @api.model
    def _retail_tasks(self):
        tasks = super()._retail_tasks()
        if self.env.user.has_group('hr.group_hr_user'):
            tasks.append(self._task(
                'returns_hr', _("Employee returns to approve"), 'retail.employee.return',
                [('state', 'in', OPEN_STATES)], 'fa-sign-in', sequence=35,
                action='ar_hr.action_employee_return'))
        return tasks

    @api.model
    def _retail_task_guides(self):
        guides = super()._retail_task_guides()
        guides['returns_hr'] = self._guide(
            _("Requests to bring back somebody who left, waiting for HR."),
            [_("Open each one and check the date they come back."),
             _("Press “Return to work”: they are back on a new contract from that date. To "
               "refuse, write why first.")],
            _("It leaves this list once HR approves or refuses it."))
        return guides
