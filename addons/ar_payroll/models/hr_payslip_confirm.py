"""Confirming and cancelling a payslip: what confirming settles (deductions, advance
instalments, journeys, overtime) and what cancelling gives back. Split from hr_payslip.py, which
works the figures out."""
import contextvars
from contextlib import contextmanager

from odoo import _, api, fields, models
from odoo.exceptions import RedirectWarning, UserError

# The final payslips a settlement is confirming right now. Only its own Settle may confirm one with
# a negative net: a draft or cancelled settlement merely linked to it absorbs nothing, and a context
# key would be anybody's to set over RPC.
SETTLING_FINAL = contextvars.ContextVar('retail_settling_final', default=frozenset())


@contextmanager
def settling_final(payslips):
    """While a settlement works on its own final payslip: attaching it, sending it, settling."""
    token = SETTLING_FINAL.set(SETTLING_FINAL.get() | frozenset(payslips.ids))
    try:
        yield
    finally:
        SETTLING_FINAL.reset(token)


class HrPayslipConfirm(models.Model):
    _inherit = 'hr.payslip'

    retail_net_refused = fields.Boolean(
        string="Net below zero, refused", compute='_compute_retail_net_refused',
        compute_sudo=True)

    @api.depends('retail_net_amount')
    def _compute_retail_net_refused(self):
        # A net still below zero is money owed that cannot be taken in part -- except on a leaver's
        # final payslip, which the settlement nets into its own total and was built to absorb: a
        # leaver has no next month. Once it is settled (the General Manager approving the payslip it
        # sent him); never a draft or a cancelled one.
        negative = self.filtered(lambda payslip: payslip.retail_net_amount < 0)
        absorbed = self.env['retail.final.settlement'].search(
            [('final_payslip_id', 'in', negative.ids), ('state', '=', 'done')]
        ).final_payslip_id.ids if negative else ()
        for payslip in self:
            payslip.retail_net_refused = payslip in negative \
                and payslip._origin.id not in absorbed

    def action_payslip_done(self):
        carried = {}
        for payslip in self:
            # Always recomputed here: confirm is reachable straight from draft, and OCA only
            # computes on confirm when a setting about a different workflow happens to be off.
            if payslip.state in ('draft', 'verify'):
                payslip._retail_fill_contract()
                payslip.compute_sheet()
            payslip._retail_check_payable()
            # Before super moves it out of draft, while the deduction days can still be read as they
            # stood at this moment.
            payslip._retail_stamp_open_month()
            # Also before super: once the payslip is done these read the records it carried, which
            # is nothing until the settling below has linked them. What the payslip took, not what
            # the schedule asked for: the net floor may have taken less, and recording the full
            # instalment would repay what was never deducted.
            carried[payslip.id] = (payslip.retail_charge_ids,
                                   payslip._retail_advance_taken(),
                                   payslip.retail_travel_ids,
                                   payslip._retail_overtime_records())
            payslip._retail_record_figures()
        # One at a time: OCA's own method reads a field off the whole recordset, so confirming
        # several payslips from the list raised "Expected singleton". The sheet has just been
        # computed above, so OCA is told not to compute it a second time.
        for payslip in self:
            super(HrPayslipConfirm, payslip.with_context(without_compute_sheet=True)).action_payslip_done()
        result = True
        for payslip in self:
            charges, instalments, travel, overtime = carried[payslip.id]
            payslip._retail_settle_charges(charges, instalments)
            payslip._retail_settle_travel(travel)
            # Linked so the next payslip, which also reaches back for late approvals, does not
            # pay these hours a second time.
            overtime.filtered(lambda a: not a.retail_payslip_id).write(
                {'retail_payslip_id': payslip.id})
        return result

    def refund_sheet(self):
        # OCA's refund copies the payslip with the same signs, confirms it and settles its
        # deductions and advances a second time; the reports then count it as another month's
        # pay. A wrong payslip here is cancelled and made again.
        raise UserError(_("A payslip is not refunded here: cancel it, then create it again."))

    def action_payslip_cancel(self):
        done = self.filtered(lambda p: p.state == 'done')
        result = super().action_payslip_cancel()
        done._retail_release_settled()
        return result

    def action_payslip_draft(self):
        # Reached from done only by a server-side caller -- a settlement undone takes its negative
        # final payslip back to draft -- and it must give back what confirming settled, as
        # cancelling does. Left settled, the recompute dropped the posted deductions, the linked
        # overtime and the paid travel, leave cash and holiday cash, and re-confirming paid none of
        # them.
        done = self.filtered(lambda p: p.state == 'done')
        result = super().action_payslip_draft()
        done._retail_release_settled()
        return result

    def _retail_release_settled(self):
        """Everything a confirmed payslip settled, given back when it stops being confirmed:
        cancelled or set back to draft. One hook, extended by each module for what it settles
        (leave cash, holiday cash, sick refunds), so neither way out can forget one."""
        self._retail_unsettle()

    def _retail_settle_travel(self, requests):
        """Mark the allowances this payslip carried as paid, so nothing pays them twice."""
        self.ensure_one()
        # Another payslip carrying the same late item may have settled it first.
        requests = requests.filtered(lambda r: r.state == 'approved')
        if not requests:
            return
        requests.sudo().write({
            'state': 'paid',
            'paid_by': self.env.uid,
            'paid_on': fields.Datetime.now(),
            'payslip_id': self.id,
        })
        for request in requests:
            request.sudo().message_post(body=self.env._(
                "Paid through payslip %(slip)s.", slip=self.number or self.display_name))

    def _retail_settle_charges(self, charges, instalments):
        """Stamp the month's recorded deductions as carried, and book this month's instalment of
        every advance, as (advance, amount due). After the super call: a payslip that is refused
        must leave both untouched and still claimable."""
        self.ensure_one()
        charges = charges.filtered(lambda c: c.state == 'approved')
        if charges:
            charges.sudo().write({'state': 'posted', 'payslip_id': self.id})
        Repayment = self.env['retail.advance.repayment'].sudo()
        booked = Repayment.search([('payslip_id', '=', self.id)]).advance_id
        for advance, due in instalments:
            if due <= 0 or advance in booked:
                continue
            Repayment.create({'advance_id': advance.id, 'payslip_id': self.id,
                              'date': self.date_to, 'amount': due})
            if advance.residual <= 0.005:
                advance.sudo().write({'state': 'posted', 'payslip_id': self.id})

    def _retail_unsettle(self):
        """A confirmed payslip cancelled: its instalments come off the advances and its recorded
        deductions become claimable again."""
        Repayment = self.env['retail.advance.repayment'].sudo()
        for payslip in self:
            repayments = Repayment.search([('payslip_id', '=', payslip.id)])
            advances = repayments.advance_id
            repayments.unlink()
            advances.filtered(lambda a: a.state == 'posted').sudo().write(
                {'state': 'approved', 'payslip_id': False})
            self.env['retail.salary.charge'].sudo().search([
                ('payslip_id', '=', payslip.id), ('charge_type', '=', 'deduction'),
                ('state', '=', 'posted')]).write({'state': 'approved', 'payslip_id': False})
            self.env['hr.attendance'].sudo().search(
                [('retail_payslip_id', '=', payslip.id)]).write({'retail_payslip_id': False})
            # The allowances it paid are owed again, or the payslip made for the month in its
            # place -- which carries approved requests only -- never pays them. Two writes: a
            # paid request is frozen except for reversing its payment, and once it is approved
            # again the link to this payslip can go.
            travel = self.env['retail.travel.allowance.request'].sudo().search([
                ('payslip_id', '=', payslip.id), ('state', '=', 'paid')])
            if travel:
                travel.with_context(retail_reversing_payment=True).write(
                    {'state': 'approved', 'paid_by': False, 'paid_on': False})
                travel.write({'payslip_id': False})
                for request in travel:
                    request.message_post(body=self.env._(
                        "Owed again: payslip %(slip)s, which paid it, was cancelled.",
                        slip=payslip.number or payslip.display_name))

    def _retail_unjudged_days(self):
        """The days of this payslip with no shift on the roster and no fingerprint: nothing
        judged them, so nothing was deducted for them. A leaver last seen on 30/10, his branch's
        roster stopped at 9/10, was paid the whole of November. Somebody not asked to fingerprint is not counted."""
        self.ensure_one()
        employee = self.employee_id.sudo()
        if not (employee and self.date_from and self.date_to) or employee.no_fingerprint_expected:
            return []
        return self.env['retail.attendance.day'].sudo().with_context(
            active_test=False).search([
                ('employee_id', '=', employee.id), ('state', '=', 'none'),
                ('date', '>=', self.date_from), ('date', '<=', self.date_to)],
            order='date').mapped('date')

    def _retail_check_payable(self):
        """Refuse to confirm a payslip that has nothing behind it, naming what is missing."""
        self.ensure_one()
        contract = self.contract_id
        problems = []

        if not contract:
            problems.append(_("no contract version is attached to it"))
        elif not contract.struct_id:
            problems.append(_(
                "%(name)s has no salary structure, so there are no rules to apply",
                name=self.employee_id.name or ''))
        # Everything else that makes a person unpayable -- no contract start, no wage, insured with
        # no insurance wage -- is a fact about the employee, not about this payslip, and is defined
        # once on hr_employee so the payroll run screens on exactly the same rules before it creates
        # anything. An unset insurance status pays as not insured until insurance starts.
        gap = self.employee_id._retail_unpayable_reason(
            insurance_wage=self.retail_insurance_wage)
        if gap:
            problems.append(_("%(name)s: %(gap)s", name=self.employee_id.name or '', gap=gap))
        unjudged = self._retail_unjudged_days()
        if unjudged:
            problems.append(_(
                "%(name)s has %(count)s day(s) with no shift and no fingerprint (%(days)s): put "
                "them on the roster as work or rest, or record the leave, and they are judged",
                name=self.employee_id.name or '', count=len(unjudged),
                days=", ".join(day.strftime('%d/%m') for day in unjudged[:10])
                + (" ..." if len(unjudged) > 10 else "")))
        # A day still open can be rejudged or waived after this payslip is confirmed, and a
        # confirmed payslip is never recomputed. Refusing over it is OPT-IN (see
        # res_company.retail_require_closed_month): no month has ever been closed here, so
        # refusing by default would mean nobody carrying a deduction could be paid at all. The
        # default records the fact instead, in _retail_stamp_open_month below.
        if (self._retail_settings().retail_require_closed_month
                and not self.retail_deduction_month_closed
                and not self.retail_pay_before_close
                and self._retail_open_deduction_day_count()):
            problems.append(_(
                "%(name)s has %(count)s attendance day(s) carrying a deduction in a month "
                "nobody has closed yet, so those figures can still move; close the attendance "
                "month first, or tick \"Pay Before the Attendance Month Is Closed\" and say why",
                name=self.employee_id.name or '',
                count=self._retail_open_deduction_day_count()))
        if self.retail_pay_before_close and not self.retail_pay_before_close_reason:
            problems.append(_(
                "paying before the attendance month is closed needs a reason written down"))

        # The net floor already gave back the advance and the penalties. Read afresh: the cached
        # answer does not know a settlement settled since. A settlement's own Settle, running now,
        # absorbs its payslip too.
        self.invalidate_recordset(['retail_net_refused'], flush=False)
        if self.retail_net_refused and self.id not in SETTLING_FINAL.get():
            problems.append(_(
                "%(name)s's deductions are more than this month pays (net %(net)s), even after "
                "the advance and the penalties gave way. Move a deduction to next month, or settle "
                "it in the employee's final settlement.",
                name=self.employee_id.name or '', net=self.retail_net_amount))

        # This payslip's own insurance figure can be overridden per month, so it is checked here
        # as well as on the file.
        if self.retail_insured and not self.retail_insurance_wage:
            problems.append(_(
                "%(name)s is insured this month but has no insurance wage -- enter it on the "
                "employee's file or on this payslip", name=self.employee_id.name or ''))

        # One payslip per person per month. Nothing stopped a second one, and on the local copy of
        # production one employee had six open for the same month: confirming two pays twice and
        # takes an advance instalment twice.
        others = self.search([('id', '!=', self.id), ('employee_id', '=', self.employee_id.id),
                              ('date_from', '=', self.date_from), ('state', '!=', 'cancel'),
                              ('credit_note', '=', False)])
        if others:
            problems.append(_(
                "%(name)s already has another payslip for this month (%(refs)s) -- cancel the "
                "extra ones first, so the month is paid once",
                name=self.employee_id.name or '',
                refs=", ".join(others.mapped(lambda p: p.number or p.name or str(p.id)))))

        # HR decides before the month is paid. A deduction or an advance still waiting for a
        # signature is neither taken nor left out on purpose -- confirming over it would settle the
        # month on a question nobody has answered, and the entry would then fall into a month
        # already paid.
        waiting = self._retail_undecided_charges()
        if waiting:
            problems.append(_(
                "%(name)s has %(count)s deduction(s) or advance(s) in this month still waiting "
                "for a decision (%(entries)s) -- HR approves or refuses them first",
                name=self.employee_id.name or '', count=len(waiting),
                entries=", ".join(waiting.mapped('display_name'))))
            if len(problems) == 1:
                raise RedirectWarning(
                    _("This payslip cannot be confirmed: %(problem)s.", problem=problems[0]),
                    {'type': 'ir.actions.act_window', 'name': _("Waiting for a Decision"),
                     'res_model': 'retail.salary.charge', 'view_mode': 'list,form',
                     'views': [(False, 'list'), (False, 'form')],
                     'domain': [('id', 'in', waiting.ids)]},
                    _("Open them"))

        if problems:
            raise UserError(_(
                "This payslip cannot be confirmed:\n\n  - %(problems)s",
                problems="\n  - ".join(problems)))

        if not self.line_ids:
            raise UserError(_(
                "This payslip has no lines, so there is nothing to pay.\n\n"
                "The structure %(struct)s produced no result for %(name)s. Check that its rules "
                "apply to this employee before confirming.",
                struct=contract.struct_id.name or '', name=self.employee_id.name or ''))

    def _retail_undecided_charges(self):
        """This employee's deductions dated in the cycle, and advances whose first instalment
        falls in it or earlier, that are still a draft or waiting for approval."""
        self.ensure_one()
        Charge = self.env['retail.salary.charge'].sudo()
        if not (self.employee_id and self.date_from and self.date_to):
            return Charge
        return Charge.search([
            ('employee_id', '=', self.employee_id.id),
            ('state', 'in', ('draft', 'to_approve')),
            '|',
            '&', '&', ('charge_type', '=', 'deduction'),
            ('date', '>=', self.date_from), ('date', '<=', self.date_to),
            '&', '&', ('charge_type', '=', 'advance'), ('date', '<=', self.date_to),
            '|', ('first_deduction_date', '=', False), ('first_deduction_date', '<=', self.date_to),
        ])
