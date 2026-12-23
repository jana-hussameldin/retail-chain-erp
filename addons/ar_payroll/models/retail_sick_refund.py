"""Full pay through sick leave for an insured employee, repaid from social insurance
.

A benefit the company can choose to give once it insures its people: an insured employee on sick
leave keeps their full wage, instead of the 75% / 85% / nothing the law pays, and when the leave
is over they claim the compensation from social insurance and hand it back to the company. Off
until switched on (Company > Payroll), because nobody is insured yet.

While it is on, the reduction the law would have taken is not deducted; it is written down as
owed by the employee when the payslip is confirmed, and HR marks it received when the money
comes back.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class ResCompanySickRefund(models.Model):
    _inherit = 'res.company'

    retail_sick_full_pay_insured = fields.Boolean(
        string="Full pay on sick leave for insured employees",
        help="An insured employee keeps their full wage through sick leave and repays the company "
             "the compensation social insurance pays them. Off: the law's 75% / 85% / unpaid.")


class HrPayslipSickRefund(models.Model):
    _inherit = 'hr.payslip'

    retail_sick_refund_due = fields.Monetary(
        string="Sick pay to be repaid from insurance", compute='_compute_retail_pay',
        currency_field='retail_currency_id',
        help="Paid in full by the company as a benefit; the employee repays it from the "
             "compensation social insurance pays them.")

    def _retail_pay(self):
        figures = super()._retail_pay()
        figures['retail_sick_refund_due'] = 0.0
        sick = figures.get('retail_sick_leave_amount') or 0.0
        if sick and self.retail_insured \
                and self._retail_settings().retail_sick_full_pay_insured:
            taxable = figures['retail_taxable_amount'] + sick
            figures.update({
                'retail_sick_refund_due': sick,
                'retail_sick_leave_amount': 0.0,
                'retail_taxable_amount': round(taxable, 2),
                'retail_income_tax': self._retail_tax_on(
                    taxable, lump=figures.get('retail_leave_cash_amount') or 0.0),
                'retail_net_amount': round(figures['retail_net_amount'] + sick, 2),
            })
        return figures

    def action_payslip_done(self):
        result = super().action_payslip_done()
        Refund = self.env['retail.sick.refund'].sudo()
        for payslip in self.filtered(lambda p: p.state == 'done' and p.retail_sick_refund_due):
            if not Refund.search_count([('payslip_id', '=', payslip.id)]):
                Refund.create({'payslip_id': payslip.id,
                               'employee_id': payslip.employee_id.id,
                               'amount': payslip.retail_sick_refund_due})
        return result

    def _retail_sick_refunds_to_release(self):
        """The refunds of these payslips, refused if one was already received: that is money
        that came back for a month that is being undone -- HR's to sort out first, not something
        to drop in silence."""
        refunds = self.env['retail.sick.refund'].sudo().search([('payslip_id', 'in', self.ids)])
        received = refunds.filtered(lambda r: r.state == 'received')
        if received:
            raise UserError(_(
                "%(employee)s already handed back the sick pay this payslip advanced. Settle that "
                "refund with them before cancelling the payslip.",
                employee=received[0].employee_id.name))
        return refunds

    def action_payslip_cancel(self):
        # Checked before the payslip moves, so the refusal names the payslip still as it was.
        self.filtered(lambda p: p.state == 'done')._retail_sick_refunds_to_release()
        return super().action_payslip_cancel()

    def _retail_release_settled(self):
        """A payslip no longer confirmed paid nothing, so nothing of it is owed back: its refund
        goes, on a cancel and on a settlement undone alike."""
        refunds = self._retail_sick_refunds_to_release()
        result = super()._retail_release_settled()
        refunds.unlink()
        return result


class RetailSickRefund(models.Model):
    _name = 'retail.sick.refund'
    _description = "Sick Pay to Be Repaid from Insurance"
    _inherit = ['mail.thread']
    _order = 'state, id desc'

    employee_id = fields.Many2one('hr.employee', required=True, readonly=True, index=True)
    payslip_id = fields.Many2one('hr.payslip', readonly=True, ondelete='set null')
    date_from = fields.Date(related='payslip_id.date_from', string="From")
    date_to = fields.Date(related='payslip_id.date_to', string="To")
    currency_id = fields.Many2one(related='payslip_id.retail_currency_id')
    amount = fields.Monetary(required=True, readonly=True, currency_field='currency_id')
    state = fields.Selection([('due', "Owed by the employee"), ('received', "Received")],
                             default='due', required=True, tracking=True, index=True)
    received_on = fields.Date(readonly=True)
    note = fields.Char()

    def action_received(self):
        self.write({'state': 'received', 'received_on': fields.Date.context_today(self)})
        return True


class RetailTaskBoardSickRefund(models.AbstractModel):
    _inherit = 'retail.task.board'

    @api.model
    def _retail_tasks(self):
        tasks = super()._retail_tasks()
        if self.env.user.has_group('hr.group_hr_user'):
            tasks.append(self._task(
                'sick_refunds', _("Sick pay to recover from insurance"), 'retail.sick.refund',
                [('state', '=', 'due')], 'fa-medkit', sequence=38, tone='neutral',
                action='ar_payroll.action_sick_refund'))
        return tasks

    @api.model
    def _retail_task_guides(self):
        guides = super()._retail_task_guides()
        guides['sick_refunds'] = self._guide(
            _("Sick pay the company paid in full: the employee claims it from social insurance "
              "and hands it back."),
            [_("Open the list: who owes how much, and since when."),
             _("Remind each one to claim it from social insurance."),
             _("When the money comes back, press “Received”.")],
            _("It leaves this list once it is marked received."))
        return guides
