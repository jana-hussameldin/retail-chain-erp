from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .retail_payroll_run import DEFER_EXPENSE_REFRESH


class RetailAttendanceMonthClose(models.Model):
    """The bridge from a closed month to a request for Finance.

    This module is the only one that can see both the attendance close and the payslips, so the
    bridge lives here. What crosses it is a total and a handful of branch rows; what stays behind
    it is the detail, reachable from the request through _retail_expense_detail_action.

    WHY THE DETAIL IS REACHED AND NOT SENT
    --------------------------------------
    The expense module holds a label and an amount per row and knows nothing about branches,
    payslips or employees. Sending it the detail would mean teaching it all three, and the next
    kind of expense would then have to fit a shape that was cut for payroll. Reaching for it
    instead keeps the arrow pointing one way: payroll depends on the expense module and hands it
    figures; the expense module calls back by name, having taken no dependency at all.
    """
    _inherit = 'retail.attendance.month.close'

    retail_currency_id = fields.Many2one(
        'res.currency', compute='_compute_retail_currency_id', readonly=True,
        help="The close itself carries no company of its own to relate through; Monetary needs "
             "a currency field regardless, and Retail Chain trades in one currency company-wide.")
    retail_charges_total = fields.Monetary(
        string="Deductions and Advances Total", currency_field='retail_currency_id',
        compute='_compute_retail_charges_total',
        help="Every approved or already-posted deduction and advance inside this close's period "
             "and scope, added together -- the same figure the monthly deductions and advances "
             "report gives as its grand total. Read at the moment the month is closed, not "
             "moved here.")

    def _compute_retail_currency_id(self):
        for record in self:
            record.retail_currency_id = self.env.company.currency_id

    def _retail_charges_domain(self):
        self.ensure_one()
        domain = [
            ('date', '>=', self.date_from), ('date', '<=', self.date_to),
            ('state', 'in', ('approved', 'posted')),
        ]
        if self.department_id:
            domain.append(('department_id', 'child_of', self.department_id.id))
        return domain

    @api.depends('date_from', 'date_to', 'department_id')
    def _compute_retail_charges_total(self):
        Charge = self.env['retail.salary.charge'].sudo()
        for record in self:
            if not (record.date_from and record.date_to):
                record.retail_charges_total = 0.0
                continue
            charges = Charge.search(record._retail_charges_domain())
            record.retail_charges_total = sum(charges.mapped('amount'))

    def action_view_charges(self):
        """The deductions and advances the figure adds up, each one open to correct. It opened the monthly report's dialog, one step short of the rows."""
        return self._retail_step_action(
            _("Deductions and Advances"), 'retail.salary.charge',
            self._retail_charges_domain(), 'ar_payroll.view_salary_charge_list')

    expense_approval_id = fields.Many2one(
        'retail.expense.approval', readonly=True, copy=False,
        string="Expense Request",
        help="The request this close raised for Finance.")
    expense_approval_state = fields.Selection(
        related='expense_approval_id.state', readonly=True, store=True,
        string="Finance Decision",
        help="Stored so HR can filter on it: a month Finance refused is work waiting, and a flag "
             "nobody can list is not a reminder.")
    payroll_summary_id = fields.Many2one(
        'retail.payroll.summary', readonly=True, copy=False,
        string="Payroll Detail",
        help="The branch-by-branch report behind the request. Finance opens it from the request "
             "rather than from payroll.")

    # ------------------------------------------------------------------ the figures

    def _retail_payroll_summary(self):
        """The detail report for this close, built the first time it is needed."""
        self.ensure_one()
        if not self.payroll_summary_id:
            summary = self.env['retail.payroll.summary']._for_close(self)
            self.sudo().payroll_summary_id = summary
        return self.payroll_summary_id

    def _retail_expense_description(self):
        self.ensure_one()
        scope = self.department_id.name
        if scope:
            return _("Payroll %(from)s to %(to)s - %(scope)s",
                     **{'from': self.date_from, 'to': self.date_to, 'scope': scope})
        return _("Payroll %(from)s to %(to)s",
                 **{'from': self.date_from, 'to': self.date_to})

    # ------------------------------------------------------------------ what the request calls

    def _retail_expense_detail_action(self):
        """Full Detail, from the expense request.

        The expense module looks for this method by name and calls it on whatever raised the
        request. Any future source of spending offers the same method and gets the same button;
        one that has no detail to show simply does not define it, and the button stays hidden.
        """
        self.ensure_one()
        summary = self.sudo()._retail_payroll_summary()
        # Asked from an earlier request of a month closed again: that request's own rows.
        asking = self.env.context.get('retail_expense_request_id')
        if asking and asking != self.expense_approval_id.id:
            summary = self.env['retail.payroll.summary'].sudo().search([
                ('close_id', '=', self.id), ('expense_approval_id', '=', asking)],
                limit=1) or summary
        # Rebuilt only while Finance has not decided: the rows are deleted and made again from
        # today's payslips, and a decided request has to keep showing what it was decided on.
        if summary == self.payroll_summary_id \
                and self.expense_approval_id.sudo().state == 'to_approve':
            summary.sudo()._refresh_breakdown()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Payroll Detail'),
            'res_model': 'retail.payroll.summary',
            'res_id': summary.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def _retail_expense_refresh(self):
        """Recalculate, for a request Finance has not decided yet.

        The request is raised the moment HR closes the month, which is normally before the
        payslips for it have been computed -- so without this it would show zero and keep showing
        it. Rebuilding from the payslips is also what makes a late correction visible: the report
        and the request move together because they are the same read.
        """
        self.ensure_one()
        summary = self.sudo()._retail_payroll_summary().sudo()
        # Rebuild first, then read: the rows and the total have to be the same look at the
        # payslips, or the request shows a figure its own breakdown does not add up to.
        summary._refresh_breakdown()
        return {'total': summary.total_amount, 'rows': summary.headline_rows()}

    # ------------------------------------------------------------------ closing raises it

    def action_close(self):
        """Close the month, then send Finance the figure it has to agree."""
        result = super().action_close()
        for record in self:
            if record.state != 'closed':
                continue
            previous = record.expense_approval_id
            if previous and previous.sudo().state != 'to_approve' and record.payroll_summary_id:
                # Finance decided on these rows: they stay with that request, and the new
                # request gets a detail of its own rather than rebuilding them.
                old = record.payroll_summary_id.sudo()
                if not old.expense_approval_id:
                    old.expense_approval_id = previous
                record.sudo().payroll_summary_id = False
            summary = record.sudo()._retail_payroll_summary().sudo()
            summary._refresh_breakdown()
            request = self.env['retail.expense.approval'].sudo()._retail_raise_request(
                expense_type='payroll',
                description=record._retail_expense_description(),
                period_from=record.date_from,
                period_to=record.date_to,
                total_amount=summary.total_amount,
                source_model=record._name,
                source_id=record.id,
                requested_by=record.closed_by or self.env.user,
            )
            if request == previous:
                # Closed again before Finance decided: the same request, on today's figures, its
                # signatures taken off if the total moved.
                request.sudo()._retail_refresh_figures()
            else:
                request.sudo()._retail_set_headline_rows(summary.headline_rows())
                if previous:
                    # Reopened after Finance decided: what was signed stays as it was, and the new
                    # figure is a new request.
                    request.sudo().message_post(body=_(
                        "The month was reopened and closed again. The earlier request for it "
                        "(%(total)s) stays as Finance decided it; this one is the new figure.",
                        total="{:,.2f}".format(previous.total_amount)))
            record.sudo().expense_approval_id = request
            if not summary.expense_approval_id:
                summary.expense_approval_id = request
        return result


class HrPayslipExpenseFigures(models.Model):
    """The month's request follows its payslips while Finance has not decided it.

    The request is raised when the month is closed, and the payroll run makes no payslip before
    that, so it is always born at zero: what Finance and the General Manager sign has to come
    from the payslips as they are confirmed -- or cancelled -- afterwards.
    """
    _inherit = 'hr.payslip'

    def action_payslip_done(self):
        self._retail_check_month_undecided()
        result = super().action_payslip_done()
        if not self.env.cr.cache.get(DEFER_EXPENSE_REFRESH):
            self._retail_refresh_expense_requests()
        return result

    def _retail_check_month_undecided(self):
        """Refuse a payslip confirmed into a month whose request Finance has already decided.

        Only an undecided request follows its payslips, so one confirmed afterwards was paid with
        no request covering it: Finance signed the month at zero and 900,000 followed. Reopening and closing the month raises the new request (owner: refuse).
        Sudo included: the General Manager's approval confirms payslips under sudo.
        """
        starts = [day for day in self.mapped('date_from') if day]
        if not starts:
            return
        closes = self.env['retail.attendance.month.close'].sudo().search([
            ('state', '=', 'closed'),
            ('expense_approval_id.state', 'in', ('approved', 'refused')),
            ('date_from', '<=', max(starts)),
            ('date_to', '>=', min(starts)),
        ])
        for payslip in self.sudo():
            for close in closes:
                if not close.date_from <= payslip.date_from <= close.date_to:
                    continue
                if close.department_id and not close._retail_covers(
                        payslip.employee_id, payslip.employee_id.department_id):
                    continue
                raise UserError(_(
                    "Finance has already decided the payroll of %(period)s, so %(employee)s's "
                    "payslip cannot be added to it. Reopen the month and close it again: that "
                    "sends Finance a new request with this payslip in it.",
                    period=close._retail_expense_description(),
                    employee=payslip.employee_id.name))

    def action_payslip_cancel(self):
        result = super().action_payslip_cancel()
        self._retail_refresh_expense_requests()
        return result

    def _retail_refresh_expense_requests(self):
        starts = [day for day in self.mapped('date_from') if day]
        if not starts:
            return
        closes = self.env['retail.attendance.month.close'].sudo().search([
            ('state', '=', 'closed'),
            ('expense_approval_id.state', '=', 'to_approve'),
            ('date_from', '<=', max(starts)),
            ('date_to', '>=', min(starts)),
        ])
        # The same window the payroll summary counts a payslip in.
        closes = closes.filtered(lambda close: any(
            close.date_from <= day <= close.date_to for day in starts))
        closes.expense_approval_id._retail_refresh_figures()


class RetailExpenseApprovalWatchOnly(models.Model):
    _inherit = 'retail.expense.approval'

    def action_view_detail(self):
        # Says which request asks: a month closed again after Finance decided has one detail
        # per request, and the source alone cannot tell them apart.
        return super(RetailExpenseApprovalWatchOnly, self.with_context(
            retail_expense_request_id=self.id)).action_view_detail()

    def _signing_steps(self):
        # The owner holds the CEO group, which implies the General Manager's signature, to read what
        # the GM reads; a watch-only user signs nothing.
        user = self.env.user
        if not user._is_system() and user._retail_is_watch_only():
            return []
        return super()._signing_steps()
