"""Paid by the General Manager's final approval: one concept for every document that pays somebody.

The, and of how:.
It started on the month's payslips and the final settlements of the people who leave are paid the same way, so the stamp, its guards, the screen that
gives it and the way to take it back live here once:

  * retail.payable.mixin -- the stamp on the document (the day, who approved it, bank or cash
    as the person's file said that day, a note), the state it reads as (not paid yet, held, paid),
    and the refusals around it: the stamp is written by the approval alone, and a paid document is
    not undone until the payment is taken back with the reason;
  * retail.final.approval.wizard -- what the General Manager approves: the documents of the
    branches chosen, split into transfers and cash with their counts and totals, and who is left
    out and why (held, the file does not say how to pay, not ready yet);
  * retail.payment.takeback.wizard -- the reason a payment is taken back.

A model that pays somebody inherits the mixin and answers five questions about itself:
_retail_payable_ready (confirmed, so it may be paid), _retail_payable_held,
_retail_payable_amount, _retail_payable_version (the contract version whose payment
method and account it is paid by) and _retail_payable_branch; and names the fields its state
depends on in _retail_pay_state_depends.
"""
import json

from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError

PAY_METHODS = [('cash', "Cash"), ('bank_transfer', "Bank Transfer")]
PAID_FIELDS = ('retail_paid_on', 'retail_paid_by_id', 'retail_paid_method',
               'retail_paid_note')


def check_final_approver(env):
    """The General Manager, not somebody who only watches; the system acting for nobody."""
    if not (env.su or env.user._retail_is_gm_approver()):
        raise UserError(env._("Only the General Manager gives the final approval and takes a "
                              "payment back."))


class RetailPayableMixin(models.AbstractModel):
    _name = 'retail.payable.mixin'
    _description = "Paid by the General Manager's final approval"

    retail_paid_on = fields.Date(
        string="Paid On", readonly=True, copy=False, index=True, tracking=True,
        help="The day of the General Manager's final approval: it is paid.")
    retail_paid_by_id = fields.Many2one(
        'res.users', string="Final Approval By", readonly=True, copy=False)
    retail_paid_method = fields.Selection(
        PAY_METHODS, string="Paid Through", readonly=True, copy=False,
        help="As the employee's file said on the day it was paid.")
    retail_paid_note = fields.Char(string="Payment Note", readonly=True, copy=False)
    retail_pay_state = fields.Selection(
        [('waiting', "Not Paid Yet"), ('held', "Held"), ('paid', "Paid")],
        string="Payment", compute='_compute_retail_pay_state', store=True, index=True,
        help="Once confirmed: paid on the General Manager's final approval, held, or waiting for "
             "it.")

    # ------------------------------------------------------------------ what each model answers

    def _retail_pay_state_depends(self):
        return []

    def _retail_payable_ready(self):
        """Confirmed, so the final approval may pay it."""
        raise NotImplementedError

    def _retail_payable_held(self):
        return False

    def _retail_payable_amount(self):
        raise NotImplementedError

    def _retail_payable_version(self):
        """The contract version whose payment method and account the payment follows."""
        raise NotImplementedError

    def _retail_payable_branch(self):
        raise NotImplementedError

    # ------------------------------------------------------------------ the state

    @api.depends(lambda self: ['retail_paid_on'] + self._retail_pay_state_depends())
    def _compute_retail_pay_state(self):
        for record in self:
            if record.retail_paid_on:
                record.retail_pay_state = 'paid'
            elif not record._retail_payable_ready():
                record.retail_pay_state = False
            elif record._retail_payable_held():
                record.retail_pay_state = 'held'
            else:
                record.retail_pay_state = 'waiting'

    def write(self, vals):
        if not self.env.su and set(vals) & set(PAID_FIELDS):
            raise UserError(_("It is paid only by the General Manager's final approval."))
        return super().write(vals)

    def _retail_check_not_paid(self, doing):
        paid = self.filtered('retail_paid_on')
        if paid:
            raise UserError(_(
                "%(document)s was paid on %(day)s: it cannot be %(doing)s until the General "
                "Manager takes the payment back.",
                document=paid[0].display_name, day=paid[0].retail_paid_on, doing=doing))

    # ------------------------------------------------------------------ how it is paid

    def _retail_pay_method(self):
        """'cash' or 'bank_transfer' as the person's file says, or False when it does not say --
        or names a transfer with no account to go to."""
        self.ensure_one()
        version = self._retail_payable_version().sudo()
        method = version.retail_payment_method
        if method == 'bank_transfer' and not (version.retail_bank_account_number or '').strip():
            return False
        return method or False

    def _retail_stamp_paid(self, day, method, note=False):
        """Stamp these paid. Called by the final approval only."""
        check_final_approver(self.env)
        self.sudo().write({'retail_paid_on': day, 'retail_paid_by_id': self.env.uid,
                           'retail_paid_method': method, 'retail_paid_note': note})

    # ------------------------------------------------------------------ taking it back

    def action_retail_unpay(self):
        check_final_approver(self.env)
        paid = self.filtered('retail_paid_on')
        if not paid:
            raise UserError(_("None of these is paid."))
        return {'type': 'ir.actions.act_window', 'name': _("Take the Payment Back"),
                'res_model': 'retail.payment.takeback.wizard', 'view_mode': 'form',
                'target': 'new', 'context': {'default_res_model': paid._name,
                                             'default_res_ids': json.dumps(paid.ids)}}

    def _retail_unpay(self, reason):
        check_final_approver(self.env)
        if not (reason or '').strip():
            raise UserError(_("Say why the payment is taken back."))
        # As the General Manager, who reads these documents and has no right to edit one.
        author = self.env.user.partner_id.id
        for record in self.filtered('retail_paid_on'):
            record.sudo().message_post(author_id=author, body=_(
                "Payment of %(day)s taken back by %(user)s: %(reason)s",
                day=record.retail_paid_on, user=self.env.user.name, reason=reason.strip()))
        self.sudo().write(dict.fromkeys(PAID_FIELDS, False))


def _payables(env, res_model, res_ids):
    """The documents a wizard was opened on, refused unless their model is paid this way."""
    if res_model not in env or not isinstance(env[res_model],
                                              env.registry['retail.payable.mixin']):
        raise UserError(env._("These records are not paid by the final approval."))
    return env[res_model].browse(json.loads(res_ids or '[]')).exists()


class RetailPaymentTakebackWizard(models.TransientModel):
    _name = 'retail.payment.takeback.wizard'
    _description = "Take a payment back"

    res_model = fields.Char(string="Document Type", required=True, readonly=True)
    res_ids = fields.Char(string="Documents", required=True, readonly=True)
    reason = fields.Char(string="Why", required=True)

    def action_confirm(self):
        self.ensure_one()
        _payables(self.env, self.res_model, self.res_ids)._retail_unpay(self.reason)
        return {'type': 'ir.actions.act_window_close'}


class RetailFinalApprovalWizard(models.TransientModel):
    """What the General Manager approves: the documents of the branches chosen, the transfers and
    the cash each counted and added up, and who is left out and why."""
    _name = 'retail.final.approval.wizard'
    _description = "Final approval"

    res_model = fields.Char(string="Document Type", required=True, readonly=True)
    res_ids = fields.Char(string="Documents", required=True, readonly=True)
    run_id = fields.Many2one('hr.payslip.run', string="Payroll Run", readonly=True,
                             ondelete='cascade')
    department_ids = fields.Many2many(
        'hr.department', string="Branches",
        domain=lambda self: self.env['hr.department']._retail_branches_domain(),
        help="Empty for every branch.")
    date = fields.Date(string="Paid On", required=True,
                       default=lambda self: self.env['res.company']._retail_today())
    pay_bank = fields.Boolean(string="Bank Transfers", default=True)
    pay_cash = fields.Boolean(string="Cash", default=True)
    note = fields.Char(string="Note")
    currency_id = fields.Many2one('res.currency', string="Currency",
                                  default=lambda self: self.env.company.currency_id)
    bank_count = fields.Integer(string="Paid by Transfer", compute='_compute_figures')
    bank_amount = fields.Monetary(string="Transfers Total", compute='_compute_figures')
    cash_count = fields.Integer(string="Paid in Cash", compute='_compute_figures')
    cash_amount = fields.Monetary(string="Cash Total", compute='_compute_figures')
    count = fields.Integer(string="Paid With This Approval", compute='_compute_figures')
    amount = fields.Monetary(string="Total Paid", compute='_compute_figures')
    left_out_html = fields.Html(string="Left Out", compute='_compute_figures', sanitize=False)

    @api.model
    def _retail_open(self, documents, run=None, date=None):
        """The approval opened on `documents`, or a notice when none of them waits for it."""
        check_final_approver(self.env)
        if not documents.filtered(lambda doc: doc.retail_pay_state == 'waiting'):
            raise UserError(_(
                "Nothing waits for the final approval: what is not confirmed yet is not paid, and "
                "what is confirmed is paid or held."))
        values = {'res_model': documents._name, 'res_ids': json.dumps(documents.ids),
                  'run_id': run.id if run else False}
        if date:
            values['date'] = date
        wizard = self.create(values)
        return {'type': 'ir.actions.act_window', 'name': _("Final Approval"),
                'res_model': self._name, 'res_id': wizard.id, 'view_mode': 'form',
                'target': 'new'}

    def _retail_groups(self):
        """(bank, cash, held, unknown, not ready) among the documents not paid yet."""
        self.ensure_one()
        docs = _payables(self.env, self.res_model, self.res_ids).filtered(
            lambda doc: not doc.retail_paid_on)
        if self.department_ids:
            within = self.department_ids._retail_subtree()
            docs = docs.filtered(lambda doc: doc._retail_payable_branch() in within)
        not_ready = docs.filtered(lambda doc: not doc._retail_payable_ready())
        docs -= not_ready
        held = docs.filtered(lambda doc: doc._retail_payable_held())
        docs -= held
        methods = {doc.id: doc._retail_pay_method() for doc in docs}
        unknown = docs.filtered(lambda doc: not methods[doc.id])
        bank = docs.filtered(lambda doc: methods[doc.id] == 'bank_transfer')
        cash = docs.filtered(lambda doc: methods[doc.id] == 'cash')
        return bank, cash, held, unknown, not_ready

    @staticmethod
    def _total(docs):
        return sum(doc._retail_payable_amount() for doc in docs)

    @api.depends('res_ids', 'department_ids', 'pay_bank', 'pay_cash')
    def _compute_figures(self):
        for wizard in self:
            bank, cash, held, unknown, not_ready = wizard._retail_groups()
            wizard.bank_count, wizard.cash_count = len(bank), len(cash)
            wizard.bank_amount, wizard.cash_amount = self._total(bank), self._total(cash)
            chosen = (bank if wizard.pay_bank else bank.browse()) \
                | (cash if wizard.pay_cash else cash.browse())
            wizard.count = len(chosen)
            wizard.amount = self._total(chosen)
            rows = []
            for docs, text in (
                    (held, _("Held, not paid with the rest:")),
                    (unknown, _("No payment method on the file, or a transfer with no account "
                                "number -- paid once the file says how:")),
                    (not_ready, _("Not confirmed yet:"))):
                if docs:
                    people = ", ".join(docs.sudo().mapped('employee_id.name'))
                    rows.append(Markup('<div class="alert alert-warning py-2 mb-2">%s %s</div>')
                                % (escape(text), escape(people)))
            wizard.left_out_html = Markup('').join(rows) or False

    def action_confirm(self):
        self.ensure_one()
        check_final_approver(self.env)
        bank, cash, _held, _unknown, _not_ready = self._retail_groups()
        paid = []
        if self.pay_bank and bank:
            bank._retail_stamp_paid(self.date, 'bank_transfer', self.note)
            paid.append(_("%(count)s by bank transfer (%(amount)s)", count=len(bank),
                          amount="{:,.2f}".format(self._total(bank))))
        if self.pay_cash and cash:
            cash._retail_stamp_paid(self.date, 'cash', self.note)
            paid.append(_("%(count)s in cash (%(amount)s)", count=len(cash),
                          amount="{:,.2f}".format(self._total(cash))))
        if not paid:
            raise UserError(_("Nothing to approve: nothing of the choice above is waiting to be "
                              "paid."))
        summary = _("Final approval by %(user)s, paid on %(day)s: %(paid)s.",
                    user=self.env.user.name, day=self.date, paid="; ".join(paid))
        if self.run_id:
            self.run_id.sudo().message_post(body=summary, author_id=self.env.user.partner_id.id)
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'title': _("Paid"), 'message': summary, 'type': 'success',
                       'next': {'type': 'ir.actions.act_window_close'}},
        }
