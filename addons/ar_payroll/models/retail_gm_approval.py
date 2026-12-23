"""Payslips go to the General Manager before they are paid.

HR computes the month and presses Confirm, as before, but a payslip is not confirmed by HR any more:
it is checked as payable, marked as waiting, and the General Manager is told at once. He approves
it -- and only then is it confirmed, by the same action_payslip_done as always -- or refuses it,
with a note if he wants one, and the officer who sent it is told.

The system itself (a test fixture, an import) and the General Manager pressing Confirm himself
still confirm at once. Nothing in the context counts as his approval: his own Approve confirms
through sudo, after checking it is him.

While a payslip waits, what its figures rest on is frozen and the net he was told is kept: he
approves that figure, so a payslip whose net has moved since is refused back to HR, not paid.

Since HR confirms the month itself: an HR officer's Confirm confirms, like the General Manager's always did
(res.users._retail_decides_hr_work). Anybody else whose Confirm reaches here -- somebody
holding HR's group only to watch -- still sends, and HR approves; a payslip that was waiting for
the General Manager is HR's to decide as well. Nobody confirms their own payslip.
"""
from odoo import _, api, fields, models
from odoo.exceptions import RedirectWarning, UserError

from .retail_payroll_records import refuse_own_pay


class HrPayslipGmApproval(models.Model):
    _inherit = 'hr.payslip'

    # Named for nobody in particular: HR approves what waits now, and a payslip it approved said
    # «approved by the GM» under a General Manager who never saw it.
    retail_gm_state = fields.Selection(
        [('pending', "Waiting for approval"), ('approved', "Approved"), ('refused', "Refused")],
        string="Approval", copy=False, readonly=True, index=True, tracking=True)
    retail_gm_requested_by_id = fields.Many2one('res.users', string="Sent by", copy=False,
                                                    readonly=True)
    retail_gm_note = fields.Char(string="Refusal note", copy=False,
                                     help="Why it was refused, if the approver said.")
    retail_gm_net = fields.Monetary(
        string="Net Sent for Approval", copy=False, readonly=True,
        currency_field='retail_currency_id',
        help="The net the approver was told when this payslip was sent for approval.")

    # Written by the sending and deciding steps only, under sudo. Written straight, an officer
    # could mark a payslip approved, or line the kept net up with a figure that has since moved.
    _RETAIL_GM_FIELDS = ('retail_gm_state', 'retail_gm_requested_by_id',
                             'retail_gm_net')

    def write(self, vals):
        if not self.env.su:
            if set(vals) & set(self._RETAIL_GM_FIELDS):
                raise UserError(_("Whether a payslip waits for approval changes only through its "
                                  "own buttons."))
            frozen = set(vals) & set(self._RETAIL_RECOMPUTE_TRIGGERS + (
                'retail_pay_before_close', 'retail_pay_before_close_reason'))
            waiting = self.filtered(lambda p: p.retail_gm_state == 'pending')
            if waiting and frozen:
                raise UserError(_(
                    "%(payslip)s is waiting for approval on the figures it was sent with. Have "
                    "it refused, change it, then send it again.",
                    payslip=waiting[0].display_name))
        return super().write(vals)

    def _retail_gm_may_confirm(self):
        return self.env.su or self.env.user._retail_decides_hr_work()

    def _retail_check_not_own(self):
        refuse_own_pay(self.env, self.employee_id, _(
            "This is your own payslip; another HR officer confirms it."))

    def action_payslip_done(self):
        if self._retail_gm_may_confirm():
            self._retail_check_not_own()
            result = super().action_payslip_done()
            self.filtered(lambda p: p.state == 'done' and p.retail_gm_state == 'pending') \
                .sudo().write({'retail_gm_state': 'approved'})
            return result
        self._retail_send_to_gm()
        self._retail_tell_gm_payslips(self)
        return True

    def _retail_send_to_gm(self):
        """Check each payslip as payable and mark it waiting. Raises on the first that is not, the
        same refusal Confirm gave, so nothing unpayable reaches the approver."""
        for payslip in self.filtered(lambda p: p.state in ('draft', 'verify')):
            # Sent again while waiting: its new figures replace the ones the approver was told.
            payslip.sudo().write({'retail_gm_state': False})
            payslip._retail_fill_contract()
            payslip.compute_sheet()
            payslip._retail_check_payable()
            payslip.sudo().write({'retail_gm_state': 'pending', 'retail_gm_note': False,
                                  'retail_gm_requested_by_id': self.env.uid,
                                  'retail_gm_net': payslip.retail_net_amount})

    @api.model
    def _retail_tell_gm_payslips(self, payslips, run=None):
        payslips = payslips.filtered(lambda p: p.retail_gm_state == 'pending')
        if not payslips:
            return
        net = sum(payslips.mapped('retail_net_amount'))
        what = run.name if run else ", ".join(payslips[:3].employee_id.sudo().mapped('name'))
        message = _("%(hr)s sent %(count)s payslip(s) for your approval: %(what)s. Net total "
                    "%(net)s.", hr=self.env.user.name, count=len(payslips), what=what,
                    net="{:,.2f}".format(net))
        # A bonus is entered by hand and approved with the payslip, so it is named, not left inside
        # the net total.
        bonus = sum(payslips.mapped('retail_bonus_amount'))
        if bonus:
            message += " " + _("It includes bonuses of %(bonus)s.",
                               bonus="{:,.2f}".format(bonus))
        # Incentives are entered the same way on their own line (change 20), so they are named too.
        incentive = sum(payslips.mapped('retail_incentive_amount'))
        if incentive:
            message += " " + _("It includes incentives of %(incentive)s.",
                               incentive="{:,.2f}".format(incentive))
        # Every other figure HR typed by hand is named the same way: a 5,000 'other' addition sat
        # inside the net total, and one click approved it unseen.
        added = round(sum(payslips.mapped('retail_adjustment_addition')), 2)
        taken = round(sum(payslips.mapped('retail_adjustment_deduction')), 2)
        if added or taken:
            adjusted = payslips.filtered(lambda p: p.retail_adjustment_addition
                                         or p.retail_adjustment_deduction)
            message += " " + _(
                "It includes manual additions of %(added)s and manual deductions of %(taken)s, "
                "on %(count)s payslip(s): %(who)s.",
                added="{:,.2f}".format(added), taken="{:,.2f}".format(taken),
                count=len(adjusted),
                who=", ".join(adjusted[:5].employee_id.sudo().mapped('name')))
        excluded = self.env['retail.payslip.line.exclusion'].sudo().search(
            [('payslip_id', 'in', payslips.ids)])
        if excluded:
            message += " " + _(
                "On %(count)s payslip(s) HR excluded a line: %(who)s.",
                count=len(excluded.payslip_id),
                who=", ".join(excluded.payslip_id[:5].employee_id.sudo().mapped('name')))
        # HR approves them now, so HR is told, the sender aside. Nobody is told to approve their own
        # payslip.
        self.env['retail.task.board']._retail_tell_hr(
            _("Retail Chain · payslips to approve"), message, 'payslips_to_approve',
            action='ar_payroll.action_payslip_gm_pending', about=payslips.employee_id)

    def _retail_check_gm(self):
        if not self._retail_gm_may_confirm():
            raise UserError(_("Only HR approves payslips."))

    def _retail_check_gm_net(self):
        """Recompute, and refuse if the net is no longer the one sent for approval."""
        self.ensure_one()
        self._retail_fill_contract()
        self.compute_sheet()
        sent = self.retail_gm_net
        if round(self.retail_net_amount - sent, 2):
            raise UserError(_(
                "the net is now %(now)s, not the %(sent)s sent for approval; it has to be sent "
                "again",
                now="{:,.2f}".format(self.retail_net_amount), sent="{:,.2f}".format(sent)))

    def _retail_own_payslips(self):
        """The payslips among these that are the person pressing's own."""
        if self.env.su:
            return self.browse()
        return self.filtered(lambda p: self.env.user in p.employee_id.sudo().user_id)

    def _retail_own_left_notice(self, own, done):
        names = ", ".join(own.employee_id.sudo().mapped('name'))
        return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
            'type': 'warning', 'sticky': True,
            'message': _("%(done)s payslip(s) done. Your own payslip (%(names)s) was left "
                         "waiting for another HR officer.", done=done, names=names),
            'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
        }}

    def action_retail_gm_approve(self):
        """Confirm every waiting payslip; one that can no longer be confirmed is listed, not lost.
        The officer's own is left waiting for another and named, as Confirm All leaves it: refused
        inside the loop, it rolled back every other approval of the same click."""
        self._retail_check_gm()
        waiting = self.filtered(lambda p: p.retail_gm_state == 'pending')
        own = waiting._retail_own_payslips()
        if own and own == waiting:
            own._retail_check_not_own()
        refused = []
        for payslip in waiting - own:
            # Its own prefetch, as Confirm All: out of the whole lot each confirm read again what it
            # invalidated for every payslip waiting.
            payslip = payslip.with_prefetch()
            try:
                with self.env.cr.savepoint():
                    payslip._retail_check_not_own()
                    payslip.sudo()._retail_check_gm_net()
                    payslip.sudo().action_payslip_done()
            except (UserError, RedirectWarning) as error:
                payslip.invalidate_recordset()
                refused.append("%s: %s" % (payslip.employee_id.sudo().name,
                                           error.args[0].split("\n")[0]))
        if refused:
            raise UserError(_("These could not be confirmed:\n%(rows)s",
                              rows="\n".join(refused)))
        if own:
            return self._retail_own_left_notice(own, len(waiting - own))
        return True

    def action_retail_gm_refuse(self):
        self._retail_check_gm()
        waiting = self.filtered(lambda p: p.retail_gm_state == 'pending')
        # The officer's own is not his to refuse, and does not stop the others being refused.
        own = waiting._retail_own_payslips()
        if own and own == waiting:
            own._retail_check_not_own()
        return self.env['retail.gm.refuse.wizard']._open_for_approver(waiting - own)

    def _retail_gm_refuse(self, note):
        """Back to a draft, with the note; each sender told once for all of theirs."""
        self._retail_check_gm()
        waiting = self.filtered(lambda p: p.retail_gm_state == 'pending')
        waiting._retail_check_not_own()
        waiting.sudo().write({'retail_gm_state': 'refused', 'retail_gm_note': note})
        for payslip in waiting:
            payslip.sudo().message_post(body=_(
                "Refused by %(name)s.%(note)s", name=self.env.user.name,
                note=(" " + note) if note else ""))
        Wizard = self.env['retail.gm.refuse.wizard']
        for sender in waiting.retail_gm_requested_by_id:
            mine = waiting.filtered(lambda p: p.retail_gm_requested_by_id == sender)
            Wizard._tell_requester(sender, _("%(count)s payslip(s): %(names)s", count=len(mine),
                                             names=", ".join(mine[:5].employee_id.sudo().mapped(
                                                 'name'))), note)


class HrPayslipRunGmApproval(models.Model):
    _inherit = 'hr.payslip.run'

    retail_gm_pending_count = fields.Integer(
        string="Waiting for approval", compute='_compute_retail_gm_pending_count')

    def _compute_retail_gm_pending_count(self):
        for run in self:
            run.retail_gm_pending_count = len(
                run.slip_ids.filtered(lambda p: p.retail_gm_state == 'pending'))

    def action_retail_confirm_all(self):
        """HR's Confirm All confirms the month; anybody else's sends it to HR
        for approval."""
        self.ensure_one()
        Payslip = self.env['hr.payslip']
        if Payslip._retail_gm_may_confirm():
            return super().action_retail_confirm_all()
        open_slips = self.slip_ids.filtered(
            lambda s: s.state in ('draft', 'verify') and s.retail_gm_state != 'pending')
        if not open_slips:
            return self._retail_notice(_("Every payslip in this run is already confirmed or "
                                             "waiting for approval."))
        sent, refused = 0, []
        for payslip in open_slips:
            payslip = payslip.with_prefetch()  # its own prefetch, as Confirm All
            try:
                with self.env.cr.savepoint():
                    payslip._retail_send_to_gm()
                sent += 1
            except (UserError, RedirectWarning) as error:
                payslip.invalidate_recordset()
                refused.append((payslip.employee_id, error.args[0].split("\n")[0]))
        self.retail_skipped_html = self._retail_skipped_html(refused, sent, step='send')
        Payslip._retail_tell_gm_payslips(open_slips, run=self)
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'title': _("Sent for approval"),
                       'message': _("%(sent)s payslip(s) wait for HR's approval; %(left)s could "
                                    "not be sent and are listed on the run.", sent=sent,
                                    left=len(refused)),
                       'type': 'success', 'next': {'type': 'ir.actions.act_window_close'}},
        }

    def action_retail_gm_approve(self):
        self.ensure_one()
        return self.slip_ids.filtered(lambda p: p.retail_gm_state == 'pending') \
            .action_retail_gm_approve()

    def action_retail_gm_refuse(self):
        self.ensure_one()
        return self.slip_ids.filtered(lambda p: p.retail_gm_state == 'pending') \
            .action_retail_gm_refuse()
