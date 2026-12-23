from odoo import api, fields, models
from odoo.exceptions import UserError

from ..models.retail_attendance_day_decision import DEDUCTION_PRESETS, HR_DECISIONS
from ..models.retail_attendance_day_escalation import SPLIT_BALANCE_FROM


class RetailAttendanceDayDecisionWizard(models.TransientModel):
    """«قرار الـ HR (يدوي)»: the dialog behind the box on the day form. The
    rules are the day's own (_retail_set_hr_decision); this is the choice, the days for a
    manual deduction, and the reason, which is always asked."""
    _name = 'retail.attendance.day.decision'
    _description = 'HR Decision on an Attendance Day'

    day_id = fields.Many2one('retail.attendance.day', required=True, readonly=True,
                             ondelete='cascade')
    employee_id = fields.Many2one(related='day_id.employee_id')
    date = fields.Date(related='day_id.date')
    system_result = fields.Char(related='day_id.hr_system_result')
    choice = fields.Selection(HR_DECISIONS, string="The day was", required=True)
    deduction_preset = fields.Selection(DEDUCTION_PRESETS, string="Deduct", default='0.5')
    deduction_other = fields.Float(string="Days to deduct", digits=(16, 2))
    balance_covered = fields.Boolean(compute='_compute_balance_covered')
    not_for_lateness = fields.Boolean(string="The reason is not lateness")
    choice_note = fields.Char(compute='_compute_choice_note', string="What it does")
    reason = fields.Text(string="Reason", required=True)

    def _retail_days(self):
        self.ensure_one()
        if self.choice != 'deduction':
            return 0.0
        if self.deduction_preset == 'other':
            return self.deduction_other
        return float(self.deduction_preset or 0)

    @api.depends('day_id')
    def _compute_balance_covered(self):
        for wizard in self:
            day = wizard.day_id
            wizard.balance_covered = bool(day.date) and day.date >= SPLIT_BALANCE_FROM and \
                (day.auto_state if day.hr_decision else day.state) == 'permission'

    @api.depends('choice', 'deduction_preset', 'deduction_other', 'day_id')
    @api.depends_context('lang')
    def _compute_choice_note(self):
        for wizard in self:
            wizard.choice_note = wizard.day_id._retail_hr_decision_note(
                wizard.choice, wizard._retail_days()) \
                if wizard.day_id and wizard.choice else False

    def action_save(self):
        self.ensure_one()
        # Whoever has balance left loses no pay for lateness.
        if self.choice == 'deduction' and self.balance_covered and not self.not_for_lateness:
            raise UserError(self.env._(
                "The lateness of this day was taken from the balance, so no pay is deducted for "
                "it. If the deduction is for something else, tick “The reason is not lateness” "
                "and write the reason."))
        self.day_id._retail_set_hr_decision(self.choice, self.reason, self._retail_days())
        return {'type': 'ir.actions.act_window_close'}
