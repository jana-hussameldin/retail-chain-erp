"""Unused leave paid in cash waits for the General Manager. Carrying the days
into the next year stays HR's own decision: it pays nobody anything."""
from odoo import _, models
from odoo.exceptions import UserError


class RetailLeaveCarryoverGm(models.Model):
    _name = 'retail.leave.carryover'
    _inherit = ['retail.leave.carryover', 'retail.gm.approval.mixin']
    # The approval itself as well: an HR officer writing gm_state='approved' would otherwise
    # stand in for the GM's signature.
    _retail_guarded_fields = ('state', 'decided_by', 'decided_on', 'paid', 'gm_state',
                                  'gm_approver', 'gm_requested_by_id', 'gm_note')

    def _retail_decision_locked(self):
        return super()._retail_decision_locked() or self.gm_state == 'pending'

    def _retail_gm_summary(self):
        return _("paying %(name)s %(days)s unused leave day(s) in cash",
                 name=self.employee_id.sudo().name, days="%g" % self.days)

    def action_decide(self):
        cash = self.filtered(lambda r: r.decision == 'cash' and r.state == 'pending')
        if not cash or self._retail_gm_decides_now():
            return super().action_decide()
        rest = self - cash
        if rest:
            super(RetailLeaveCarryoverGm, rest).action_decide()
        # Never one's own, and the General Manager is asked about today's figure, not the one the
        # leave year closed with.
        cash._retail_check_not_own()
        cash._retail_refresh_days()
        return cash._retail_gm_request(key='gm_leave_cash')

    def _retail_gm_apply(self):
        # He approved the days he was shown. Had the old year moved since, paying them would pay
        # a figure nobody approved: HR asks again with the new one.
        for record in self.filtered(lambda r: r.state == 'pending'):
            if record._retail_days_drift():
                raise UserError(_(
                    "%(employee)s's unused leave changed by %(drift)s day(s) since the approval "
                    "was asked for. Refuse it, and HR asks again with the new figure.",
                    employee=record.employee_id.sudo().name,
                    drift="%+g" % record._retail_days_drift()))
        self.action_decide()
