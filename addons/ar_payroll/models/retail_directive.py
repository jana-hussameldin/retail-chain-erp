"""Directives: work the management sends a branch, with a deadline.

The owner and the general management, the operations manager and HR send them -- the same people
who may book a violation to a branch's shift supervisor -- and senior management that otherwise
only watches. A
branch has no login, so HR is told at once and passes it on. Done in time, nothing more happens.
Not done by the deadline, it becomes the regulation's violation "not carrying out a task from the
direct manager" (clause 31) on whoever was running the branch at that moment -- the branch manager
by day, the night manager or supervisor marked in the roster by night -- and goes to HR like any
other violation.

Through the violation and not a deduction of its own, on purpose: the penalty is the regulation's,
counted with the employee's other violations of the month, and the five-day cap and the written
investigation of Labour Law 14/2025 apply unchanged.
"""
import logging

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .retail_shift_violation import RECORDER_GROUPS, may_record

_logger = logging.getLogger(__name__)

# The CCO sends directives without the rest of a recorder's powers: a missed one still becomes a
# violation, but the system books that one, so he books none himself.
SENDER_GROUPS = RECORDER_GROUPS + ('ar_hr.group_executive_viewer',)


class RetailDirective(models.Model):
    _name = 'retail.directive'
    _description = "Directive to a Branch"
    _inherit = ['mail.thread']
    _order = 'deadline desc, id desc'

    name = fields.Char(string="What is required", required=True, tracking=True)
    description = fields.Text(string="Details")
    sender_id = fields.Many2one('res.users', string="Sent by", required=True, readonly=True,
                                index=True, default=lambda self: self.env.user)
    department_id = fields.Many2one(
        'hr.department', string="Branch", required=True, index=True, tracking=True,
        domain=lambda self: self.env['hr.department']._retail_branches_domain())
    deadline = fields.Datetime(string="Deadline", required=True, tracking=True)
    penalize = fields.Boolean(
        string="A violation if missed", default=True, tracking=True,
        help="Not done by the deadline, it is recorded on whoever was running the branch as the "
             "regulation's violation of not carrying out a task (clause 31), for HR to decide.")
    state = fields.Selection(
        [('open', "Open"), ('done', "Done"), ('missed', "Missed"), ('cancelled', "Withdrawn")],
        default='open', required=True, readonly=True, tracking=True, index=True)
    done_by = fields.Many2one('res.users', readonly=True)
    done_on = fields.Datetime(readonly=True)
    done_note = fields.Text(string="What was done")
    violation_id = fields.Many2one('retail.violation', string="Violation", readonly=True,
                                   copy=False)
    responsible_id = fields.Many2one(related='violation_id.employee_id', string="Charged to")

    # ------------------------------------------------------------------ who may do what

    def _is_sender(self):
        # may_record keeps the watch-only owner out; the CCO is in by his own group, which the owner
        # added for directives alone.
        return self.env.su or may_record(self.env.user) \
            or self.env.user.has_group('ar_hr.group_executive_viewer')

    @api.model_create_multi
    def create(self, vals_list):
        if not self._is_sender():
            raise UserError(_("Directives are sent by the management, operations and HR."))
        for values in vals_list:
            # Stamped, not defaulted: who sent it is what HR tells the branch first.
            values['sender_id'] = self.env.uid
        directives = super().create(vals_list)
        directives._retail_tell_hr()
        return directives

    def write(self, vals):
        if not self._is_sender():
            raise UserError(_("A directive is changed by the management that sent it."))
        return super().write(vals)

    # ------------------------------------------------------------------ HR passes it on

    def _retail_local(self, moment):
        tz = self.env['hr.department']._retail_roster_timezone()
        return fields.Datetime.context_timestamp(self.with_context(tz=str(tz)), moment)

    def _retail_tell_hr(self):
        Board = self.env['retail.task.board'].sudo()
        readers = Board._retail_hr_deciders() - self.env.user
        for directive in self:
            when = directive._retail_local(directive.deadline).strftime('%Y-%m-%d %H:%M')
            line = _("%(who)s sent %(branch)s: %(what)s", who=directive.sender_id.name,
                     branch=directive.department_id.name, what=directive.name)
            body = Markup("<p><b>%s</b></p><p>%s</p><p>%s</p>") % (
                line, directive.description or '',
                _("Tell the branch: before %(when)s.", when=when) if not directive.penalize else
                _("Tell the branch: before %(when)s. Not done by then, it is a violation on "
                  "whoever is running it.", when=when))
            for user in readers:
                Board._retail_chat(user, body, push={
                    'title': _("Retail Chain · a directive"), 'body': line,
                    'action': 'ar_payroll.action_retail_directive'})
                Board._retail_task_told(user, 'directives_open')

    def action_done(self):
        for directive in self:
            if directive.state != 'open':
                raise UserError(_("Only an open directive can be marked done."))
        if not self._is_sender():
            raise UserError(_("A directive is marked done by the management, operations or HR."))
        self.sudo().write({'state': 'done', 'done_by': self.env.uid,
                           'done_on': fields.Datetime.now()})
        for directive in self:
            directive.sudo().message_post(
                body=_("Done by %(who)s. %(note)s", who=self.env.user.name,
                       note=directive.done_note or ''),
                partner_ids=directive.sender_id.partner_id.ids,
                message_type='comment', subtype_xmlid='mail.mt_comment')
        return True

    def action_cancel(self):
        if not self._is_sender():
            raise UserError(_("A directive is withdrawn by the management that sent it."))
        self.filtered(lambda d: d.state == 'open').write({'state': 'cancelled'})
        return True

    # ------------------------------------------------------------------ the deadline

    @api.model
    def _cron_directive_deadlines(self):
        for directive in self.sudo().search([('state', '=', 'open'),
                                             ('deadline', '<=', fields.Datetime.now())]):
            try:
                with self.env.cr.savepoint():
                    directive._retail_miss()
            except Exception:  # noqa: BLE001 -- one directive must not stop the others
                _logger.exception("retail: directive %s could not be closed", directive.id)

    def _retail_miss(self):
        self.ensure_one()
        values = {'state': 'missed'}
        note = _("Not done by the deadline.")
        if self.penalize:
            description = _("Directive from %(who)s not done by %(when)s: %(what)s",
                            who=self.sender_id.name, what=self.name,
                            when=self._retail_local(self.deadline).strftime('%Y-%m-%d %H:%M'))
            if self.description:
                description += "\n" + self.description
            try:
                # As the sender, so the violation says who sent the directive, the way one booked
                # by hand on the shift supervisor says who booked it.
                violation = self.env['retail.violation'].with_user(
                    self.sender_id).sudo()._retail_record_on_shift_supervisor(
                    self.department_id, self.deadline, 'task', description, system=True)
            except UserError as error:
                note = _("Not done by the deadline, and no violation could be recorded: "
                         "%(why)s", why=error.args[0])
            else:
                values['violation_id'] = violation.id
                note = _("Not done by the deadline: a violation on %(who)s went to HR.",
                         who=violation.employee_id.name)
        self.write(values)
        self.message_post(body=note, partner_ids=self.sender_id.partner_id.ids,
                          message_type='comment', subtype_xmlid='mail.mt_comment')


class RetailViolationDirective(models.Model):
    _inherit = 'retail.violation'

    directive_ids = fields.One2many('retail.directive', 'violation_id', string="Directive",
                                    readonly=True)
