from datetime import timezone

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .retail_violation import VIOLATIONS

# Who may book a violation to a branch's shift supervisor: the owner and the general management --
# the CEO group -- the operations manager, and HR. HR still decides it, as for any other violation.
RECORDER_GROUPS = ('ar_hr.group_ceo', 'ar_hr.group_operations_manager', 'hr.group_hr_user')


def may_record(user):
    """One of RECORDER_GROUPS, and not somebody who only watches: the owner and
    the CCO hold the CEO group to read, and act on nothing."""
    return (any(user.has_group(group) for group in RECORDER_GROUPS)
            and (user._is_system() or not user._retail_is_watch_only()))


class RetailViolation(models.Model):
    _inherit = 'retail.violation'

    shift_branch_id = fields.Many2one(
        'hr.department', string="Branch (shift)", readonly=True,
        help="Recorded on whoever supervised this branch's shift at the time below.")
    incident_at = fields.Datetime(string="Time of the incident", readonly=True)
    shift_roster_id = fields.Many2one(
        'retail.shift.roster', string="Supervisor's roster row", readonly=True,
        ondelete='set null',
        help="The roster row that named the supervisor. Empty when nobody was marked and the "
             "branch's own manager took it.")

    @api.model
    def _retail_record_on_shift_supervisor(self, branch, moment, violation_type, description,
                                               system=False):
        """Book a violation to whoever supervised `branch` at `moment` (naive UTC) and send it
        to HR. The one entry point for the management screen and for any automatic check."""
        employee, row = self.env['retail.shift.roster']._retail_shift_supervisor(
            branch, moment)
        if not employee:
            raise UserError(_(
                "Nobody supervised %(branch)s at that time: no one is marked as shift supervisor "
                "in its roster, and the branch has no manager. Mark the supervisor in the roster "
                "or set the branch manager first.", branch=branch.display_name))
        tz = self.env['hr.department']._retail_roster_timezone()
        local = moment.replace(tzinfo=timezone.utc).astimezone(tz)
        violation = self.sudo().create({
            'employee_id': employee.id,
            'date': local.date(),
            'violation_type': violation_type,
            'description': description,
            'shift_branch_id': branch.id,
            'incident_at': moment,
            'shift_roster_id': row.id,
            'recorded_by': self.env.uid,
            'system_generated': system,
        })
        violation.action_submit()
        partners = employee.user_id.partner_id
        violation.message_post(
            body=_("%(who)s recorded this on %(employee)s as the shift supervisor of %(branch)s "
                   "at %(time)s (%(how)s). It is with HR to decide.",
                   who=self.env.user.name, employee=employee.name, branch=branch.display_name,
                   time=local.strftime('%Y-%m-%d %H:%M'),
                   how=_("marked in the roster") if row else _("the branch manager, as nobody "
                                                             "was marked")),
            author_id=self.env.user.partner_id.id,
            partner_ids=partners.ids,
            message_type='comment', subtype_xmlid='mail.mt_comment')
        if partners:
            violation.message_subscribe(partner_ids=partners.ids)
        return violation


class RetailShiftViolationWizard(models.TransientModel):
    _name = 'retail.shift.violation.wizard'
    _description = "Violation on the Shift Supervisor"

    branch_id = fields.Many2one(
        'hr.department', string="Branch", required=True,
        domain=lambda self: self.env['hr.department']._retail_branches_domain())
    incident_at = fields.Datetime(
        string="Time of the incident", required=True, default=fields.Datetime.now)
    violation_type = fields.Selection(
        [(key, label) for key, (label, _clause, _ladder) in VIOLATIONS.items()],
        string="Violation", required=True)
    description = fields.Text(required=True)
    supervisor_id = fields.Many2one(
        'hr.employee', string="Shift supervisor", compute='_compute_supervisor')
    supervisor_source = fields.Char(compute='_compute_supervisor', string="From")

    @api.depends('branch_id', 'incident_at')
    def _compute_supervisor(self):
        Roster = self.env['retail.shift.roster']
        for wizard in self:
            employee, row = (Roster._retail_shift_supervisor(
                wizard.branch_id, wizard.incident_at)
                if wizard.branch_id and wizard.incident_at else (False, False))
            wizard.supervisor_id = employee
            wizard.supervisor_source = (
                _("Marked in the roster") if row else
                _("The branch manager -- nobody is marked for that time") if employee else False)

    def action_record(self):
        self.ensure_one()
        if not may_record(self.env.user):
            raise UserError(_(
                "A violation on the shift supervisor is recorded by the owner, general "
                "management, the operations manager or HR."))
        violation = self.env['retail.violation']._retail_record_on_shift_supervisor(
            self.branch_id, self.incident_at, self.violation_type, self.description)
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'retail.violation',
            'res_id': violation.id,
            'view_mode': 'form',
            'target': 'current',
        }
