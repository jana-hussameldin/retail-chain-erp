"""Closing the month's payroll after its corrections and final settlements.

The run's close is the month's financial close. The attendance close comes before payroll, so it
cannot wait for corrections and settlements; the run's close comes after the month is paid, so it
can. Closing it is refused while:

  * a payroll correction recorded inside the month is still a draft, or
  * somebody who left inside the month has no final settlement decided: settled, or cancelled
    by HR for somebody owed nothing.

The check sits on the run's state itself, so no path to a closed run goes round it.

The run shows what the month cost: the payroll as paid (corrections carried by its payslips, and
corrections paid with the payslip they correct, included), the final settlements of the people who left inside it (the corrections they took
included), and the two together. A settlement whose final payslip is one of this run's, and
which pays that month itself, is counted once: the payslip is already in the payroll.

Scope: the run's branches and everything under them, or every branch when it names none, in the
run's company and the companies under it.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class RetailPayrollRunMonthCost(models.Model):
    _inherit = 'hr.payslip.run'

    retail_cost_payroll = fields.Monetary(
        string="Payroll", compute='_compute_retail_month_cost',
        currency_field='retail_currency_id',
        help="What the confirmed payslips pay: their net, and the corrections paid with them.")
    retail_cost_corrections = fields.Monetary(
        string="Corrections", compute='_compute_retail_month_cost',
        currency_field='retail_currency_id',
        help="Corrections of earlier months paid this month: on this run's payslips or in this "
             "month's final settlements. Already included in those two figures.")
    retail_cost_settlements = fields.Monetary(
        string="Final Settlements", compute='_compute_retail_month_cost',
        currency_field='retail_currency_id',
        help="What the settled final settlements of the people who left inside the month pay, "
             "less a final payslip already counted in the payroll.")
    retail_cost_total = fields.Monetary(
        string="Month's Total Cost", compute='_compute_retail_month_cost',
        currency_field='retail_currency_id',
        help="The payroll and the final settlements together.")
    retail_close_blockers = fields.Text(
        string="Before Closing", compute='_compute_retail_month_cost',
        help="What still has to be done before the month can be closed.")

    # ------------------------------------------------------------------ scope

    def _retail_cost_scope(self):
        """The domain shared by corrections, settlements and leavers: company and branches."""
        self.ensure_one()
        domain = [('company_id', 'child_of', self.company_id.id)] if self.company_id else []
        if self.retail_department_ids:
            under = self.retail_department_ids.sudo()._retail_subtree()
            domain.append(('department_id', 'in', under.ids))
        return domain

    def _retail_month_settlements(self, states=('done',)):
        self.ensure_one()
        return self.env['retail.final.settlement'].sudo().search(
            self._retail_cost_scope() + [
                ('last_working_day', '>=', self.date_start),
                ('last_working_day', '<=', self.date_end),
                ('state', 'in', list(states))])

    # ------------------------------------------------------------------ what still blocks

    def _retail_draft_corrections(self):
        """Corrections recorded inside the month that nobody has decided yet. One forgotten
        from an earlier month holds that month, not every month after it."""
        self.ensure_one()
        return self.env['retail.payroll.correction'].sudo().search(
            self._retail_cost_scope() + [
                ('state', '=', 'draft'), ('date', '>=', self.date_start),
                ('date', '<=', self.date_end)])

    def _retail_unsettled_leavers(self):
        """People who left inside the month without a final settlement decided: settled, or
        cancelled by HR (somebody owed nothing).

        Who left is read from both sides: the departure on the file, and a draft settlement
        whose last working day falls in the month (settling is what writes it on the file)."""
        self.ensure_one()
        Employee = self.env['hr.employee'].sudo().with_context(active_test=False)
        leavers = Employee.search(self._retail_cost_scope() + [
            ('departure_date', '>=', self.date_start),
            ('departure_date', '<=', self.date_end)])
        # Somebody back at work since left all the same, and that month is still owed.
        Return = self.env['retail.employee.return'].sudo()
        leavers |= Employee.search(self._retail_cost_scope() + [('id', 'in', Return.search([
            ('state', '=', 'approved'), ('left_date', '>=', self.date_start),
            ('left_date', '<=', self.date_end)]).employee_id.ids)])
        drafts = self._retail_month_settlements(states=('draft',)).employee_id
        leavers |= drafts
        # The settlement of this departure, not one of an employment before a return.
        settled = self.env['retail.final.settlement'].sudo().search([
            ('employee_id', 'in', leavers.ids), ('state', 'in', ('done', 'cancel')),
            ('last_working_day', '>=', self.date_start),
            ('last_working_day', '<=', self.date_end)]).employee_id
        # A draft settlement still open holds the month, even beside a cancelled one.
        return leavers - (settled - drafts)

    def _retail_close_blocker_lines(self):
        self.ensure_one()
        lines = []
        drafts = self._retail_draft_corrections()
        if drafts:
            lines.append(_("%(count)s payroll correction(s) still in draft: %(names)s",
                           count=len(drafts),
                           names="، ".join(sorted(set(drafts.mapped('employee_id.name'))))))
        leavers = self._retail_unsettled_leavers()
        if leavers:
            lines.append(_("%(count)s employee(s) left this month without a settled final "
                           "settlement: %(names)s",
                           count=len(leavers), names="، ".join(sorted(leavers.mapped('name')))))
        return lines

    # ------------------------------------------------------------------ what the month cost

    @api.depends('state', 'date_start', 'date_end', 'retail_department_ids',
                 'slip_ids.state', 'slip_ids.line_ids.total')
    def _compute_retail_month_cost(self):
        Correction = self.env['retail.payroll.correction'].sudo()
        for run in self:
            if not (run.date_start and run.date_end):
                run.retail_cost_payroll = run.retail_cost_corrections = 0.0
                run.retail_cost_settlements = run.retail_cost_total = 0.0
                run.retail_close_blockers = False
                continue
            confirmed = run.slip_ids.filtered(lambda slip: slip.state == 'done')
            on_payslips = Correction.search([
                ('state', '=', 'approved'), ('payslip_id', 'in', confirmed.ids)])
            # Corrections paid with the payslip they correct sit beside its net, not in it.
            paid_with = Correction.search([
                ('state', '=', 'approved'), ('corrected_payslip_id', 'in', confirmed.ids),
                ('adjustment_id', '=', False), ('final_settlement_id', '=', False)]).filtered(
                lambda c: c.paid_with_payslip_id or c._retail_rides_corrected())
            with_payslips = sum(paid_with.mapped('signed_amount'))
            payroll = round(run.retail_net_total + with_payslips, 2)
            settlements = run._retail_month_settlements()
            settled = 0.0
            for settlement in settlements:
                amount = settlement.total_amount
                if settlement.final_payslip_id in confirmed \
                        and settlement.final_month_paid != 'paid':
                    amount -= settlement.final_payslip_net
                settled += amount
            run.retail_cost_payroll = payroll
            run.retail_cost_corrections = round(
                sum(on_payslips.mapped('signed_amount')) + with_payslips
                + sum(settlements.mapped('payroll_correction_amount')), 2)
            run.retail_cost_settlements = round(settled, 2)
            run.retail_cost_total = round(payroll + settled, 2)
            run.retail_close_blockers = "\n".join(
                run._retail_close_blocker_lines()) or False

    # ------------------------------------------------------------------ the close

    def write(self, vals):
        if vals.get('state') == 'close':
            self.filtered(lambda run: run.state != 'close')._retail_check_closable()
        return super().write(vals)

    def _retail_check_closable(self):
        for run in self:
            lines = run._retail_close_blocker_lines()
            if lines:
                raise UserError(_(
                    "%(run)s cannot be closed yet: the month's cost is closed after its "
                    "corrections and final settlements.\n\n%(lines)s",
                    run=run.name, lines="\n".join("• " + line for line in lines)))
