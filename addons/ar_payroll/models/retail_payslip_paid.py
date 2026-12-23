"""The month's payslips, paid by the General Manager's final approval.

HR confirms the month's payslips. The General Manager, who reads all of it, presses «Final
Approval» on the run, and every confirmed payslip of the branches chosen is stamped paid
(models/retail_payable.py: the stamp, the screen, the way back). A held payment waits; a paid
payslip is not cancelled, taken back to draft nor held until the payment is taken back.
"""
from odoo import _, api, fields, models


class HrPayslipPaid(models.Model):
    _name = 'hr.payslip'
    _inherit = ['hr.payslip', 'retail.payable.mixin']

    def _retail_pay_state_depends(self):
        return ['state', 'retail_payment_hold']

    def _retail_payable_ready(self):
        return self.state == 'done'

    def _retail_payable_held(self):
        return self.retail_payment_hold

    def _retail_payable_amount(self):
        return self.retail_net_amount

    def _retail_payable_version(self):
        return self.contract_id

    def _retail_payable_branch(self):
        return self.retail_department_id

    def write(self, vals):
        if vals.get('retail_payment_hold'):
            self._retail_check_not_paid(_("held"))
        return super().write(vals)

    def action_payslip_cancel(self):
        self._retail_check_not_paid(_("cancelled"))
        return super().action_payslip_cancel()

    def action_payslip_draft(self):
        self._retail_check_not_paid(_("set back to draft"))
        return super().action_payslip_draft()


class HrPayslipRunPaid(models.Model):
    _inherit = 'hr.payslip.run'

    retail_unpaid_count = fields.Integer(
        string="Waiting for the Final Approval", compute='_compute_retail_paid_counts')
    retail_paid_count = fields.Integer(
        string="Paid", compute='_compute_retail_paid_counts')

    @api.depends('slip_ids.retail_pay_state')
    def _compute_retail_paid_counts(self):
        for run in self:
            states = run.slip_ids.mapped('retail_pay_state')
            run.retail_unpaid_count = states.count('waiting')
            run.retail_paid_count = states.count('paid')

    def action_retail_final_approval(self):
        self.ensure_one()
        if not self.retail_unpaid_count:
            return self._retail_notice(_(
                "Nothing waits for the final approval: the payslips have to be confirmed first, "
                "and the ones confirmed are paid or held."))
        return self.env['retail.final.approval.wizard']._retail_open(
            self.slip_ids.filtered(lambda slip: slip.state != 'cancel'), run=self)

    def _retail_cockpit_values(self):
        values = super()._retail_cockpit_values()
        slips = self.slip_ids.filtered(lambda slip: slip.state != 'cancel')
        names = [name for _number, name in values['steps']]
        # Paid, between confirmed and closed.
        names.insert(4, _("Paid"))
        values['steps'] = list(enumerate(names, start=1))
        confirmed = slips and all(slip.state == 'done' for slip in slips)
        if self.state == 'close':
            values['step'] = 6
        elif confirmed and all(slip.retail_pay_state in ('paid', 'held') for slip in slips):
            values['step'] = 5
        waiting = len(slips.filtered(lambda slip: slip.retail_pay_state == 'waiting'))
        if waiting:
            values['checks'] = [check for check in values['checks'] if check[0] != 'good'] + [
                ('info', _("%s payslips wait for the General Manager's final approval", waiting))]
        return values
