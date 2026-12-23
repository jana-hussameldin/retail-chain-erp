from odoo import _, api, fields, models
from odoo.exceptions import UserError


class RetailOvertimeRefusalWizard(models.TransientModel):
    """Refusing overtime, with the reason attached to the record it refused.

    A refusal is the one outcome the employee is most likely to ask about, and 'the manager said
    no' is not an answer anybody can act on. Making the reason mandatory here costs the manager one
    sentence and gives HR something to read out six weeks later when the payslip is queried.
    """
    _name = 'retail.overtime.refusal.wizard'
    _description = 'Refuse Overtime'

    attendance_ids = fields.Many2many('hr.attendance', required=True)
    reason = fields.Text(
        required=True,
        help="Why these hours are not being paid. The employee may well be shown this.")
    summary = fields.Char(compute='_compute_summary')

    @api.depends('attendance_ids')
    def _compute_summary(self):
        for wizard in self:
            hours = sum(wizard.attendance_ids.mapped('retail_overtime_hours'))
            people = len(set(wizard.attendance_ids.mapped('employee_id').ids))
            wizard.summary = _(
                "%(records)s record(s), %(people)s employee(s), %(hours).2f hours.",
                records=len(wizard.attendance_ids), people=people, hours=hours)

    def action_refuse(self):
        self.ensure_one()
        attendances = self.attendance_ids
        attendances._retail_overtime_check_decider()
        attendances._retail_overtime_check_open()

        # Straight from the calculation too, as with approving.
        wrong_state = attendances.filtered(
            lambda a: a.retail_overtime_state not in ('draft', 'proposed'))
        if wrong_state:
            raise UserError(_(
                "Only overtime still waiting for a decision can be refused. %(count)s of these "
                "are already decided.", count=len(wrong_state)))

        attendances.sudo().write({
            'retail_overtime_state': 'refused',
            'retail_overtime_refusal_reason': self.reason,
            'retail_overtime_decided_by': self.env.uid,
            'retail_overtime_decided_on': fields.Datetime.now(),
        })
        # The hours themselves are deliberately left on the record. A refused figure that has been
        # zeroed cannot be argued with, and the whole point of storing a reason is that somebody
        # may want to.
        return {'type': 'ir.actions.act_window_close'}


class RetailOvertimeAdjustWizard(models.TransientModel):
    """The overtime hours changed before they are approved, with the reason: by the branch
    while they wait on it, or by the operations manager while they wait on him."""
    _name = 'retail.overtime.adjust.wizard'
    _description = 'Adjust Overtime Hours'

    attendance_id = fields.Many2one('hr.attendance', required=True, readonly=True)
    # Read as the user: a related field reads in sudo, and the wizard can be made with any
    # attendance id, so a branch account read the hours of every other branch through it.
    calculated_hours = fields.Float(
        related='attendance_id.retail_overtime_calculated_hours', related_sudo=False,
        string="Hours from the fingerprint")
    hours = fields.Float(string="Approved hours", required=True)
    reason = fields.Text(required=True)

    def action_apply(self):
        self.ensure_one()
        self.attendance_id._retail_overtime_adjust(self.hours, self.reason)
        return {'type': 'ir.actions.act_window_close'}


class RetailOvertimeRestDayWizard(models.TransientModel):
    """HR naming a day as the weekly rest worked, with the reason. The hours are not asked: they come from the day's scans."""
    _name = 'retail.overtime.rest.day.wizard'
    _description = 'Weekly Rest Worked'

    attendance_id = fields.Many2one('hr.attendance', required=True, readonly=True)
    reason = fields.Text(required=True)

    def action_apply(self):
        self.ensure_one()
        self.attendance_id._retail_overtime_rest_day_request(self.reason)
        return {'type': 'ir.actions.act_window_close'}
