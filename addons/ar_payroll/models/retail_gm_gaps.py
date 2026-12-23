"""The acts in payroll that waited for the General Manager:

  * a change to somebody's wage -- an entry where there was none is data entry and is not held;
  * an end-of-service settlement;
  * a violation whose penalty is more than a day of pay.

HR approves all three itself (and of pay,, so each
model's level is 'hr': pressed by an HR officer the act happens at once, and only somebody who does
not decide HR's work still has it held and sent -- to HR. What was already waiting is HR's to
decide too (migrations/19.0.1.45.0). Nobody settles or changes their own pay, as everywhere
(refuse_own_pay). See retail.gm.approval.mixin.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .retail_final_settlement import SETTLED_ON
from .retail_payroll_records import refuse_own_pay


class RetailFinalSettlementGm(models.Model):
    _name = 'retail.final.settlement'
    _inherit = ['retail.final.settlement', 'retail.gm.approval.mixin']

    # What the General Manager was sent, as payslips keep retail_gm_net: a settlement still a draft
    # while he decides could otherwise be raised after he opened it, and his approval would settle
    # the new figure.
    gm_total = fields.Monetary(string="Total Sent for Approval", copy=False, readonly=True,
                               currency_field='currency_id')
    _GM_FIELDS = ('gm_state', 'gm_requested_by_id', 'gm_note', 'gm_approver', 'gm_total')

    def write(self, vals):
        waiting = self.filtered(lambda s: s.gm_state == 'pending')
        if waiting and not self.env.su and set(vals) & set(SETTLED_ON):
            raise UserError(_(
                "%(name)s is waiting for approval, so what it is settled on cannot change. Have "
                "it refused first.", name=waiting[0].display_name))
        return super().write(vals)

    def _retail_check_gm_total(self):
        """Recompute, and refuse if the total is no longer the one sent for approval."""
        self.ensure_one()
        self._retail_ensure_final_payslip()
        self._retail_refresh()
        if round(self.total_amount - self.gm_total, 2):
            raise UserError(_(
                "The settlement now comes to %(now)s, not the %(sent)s sent for approval; it has "
                "to be sent again.",
                now="{:,.2f}".format(self.total_amount), sent="{:,.2f}".format(self.gm_total)))

    def _retail_gm_summary(self):
        if self.final_payslip_id.sudo().state != 'done':
            return _("the end-of-service settlement of %(name)s, with the final month's payslip "
                     "it confirms", name=self.employee_id.sudo().name)
        return _("the end-of-service settlement of %(name)s", name=self.employee_id.sudo().name)

    def _retail_gm_level(self):
        return 'hr'

    def _retail_gm_check_approver(self):
        super()._retail_gm_check_approver()
        self._retail_check_not_own()

    def action_retail_settle(self):
        self._retail_check_may_change()
        self._retail_check_not_own()
        if self._retail_gm_decides_now():
            return super().action_retail_settle()
        self.ensure_one()
        self._retail_check_ready()
        # Made and computed now, so one approval confirms the month and the settlement together,
        # and anything that would stop the payslip is fixed before anybody is asked.
        self._retail_ensure_final_payslip()
        self._retail_check_final_month_answered()
        self._retail_refresh()
        result = self._retail_gm_request(
            action='ar_payroll.action_retail_final_settlement', key='gm_settlements')
        self.sudo().write({'gm_total': self.total_amount})
        return result

    def _retail_gm_apply(self):
        for settlement in self:
            settlement._retail_check_gm_total()
            settlement.action_retail_settle()


class RetailViolationGm(models.Model):
    _name = 'retail.violation'
    _inherit = ['retail.violation', 'retail.gm.approval.mixin']

    def _is_hr(self):
        # The approval being applied runs as the officer who asked (see _retail_gm_apply);
        # the marker is on the cursor, out of any client's reach, unlike a context key.
        return super()._is_hr() or self.env.su or self._retail_gm_applying()

    def _retail_gm_summary(self):
        return _("a %(days)s-day penalty on %(name)s", days="%g" % self.penalty_days,
                 name=self.employee_id.sudo().name)

    # Approve no longer holds a penalty of more than a day's pay: HR's approval of any violation is
    # the decision, as it always was for a day or less, and the five-day cap and the written
    # investigation above a day are still checked on the deduction it raises. Only a violation held
    # before that waits, now for HR.
    def _retail_gm_level(self):
        return 'hr'

    def _retail_gm_check_approver(self):
        # A held violation approved or refused by the officer it is against decided his own pay.
        super()._retail_gm_check_approver()
        refuse_own_pay(self.env, self.employee_id,
                       _("This violation is against you; another HR officer decides it."))

    def _retail_gm_apply(self):
        # As the HR officer who approved it: the deduction it raises is then recorded and
        # approved by HR exactly as for any other penalty, this approval being the step in front
        # of it.
        for violation in self:
            violation.with_user(violation.gm_requested_by_id).action_approve()


# The contract figures that are somebody's monthly pay, held alike. The transport allowance is half
# of what HrVersion calls the monthly salary and every payslip pays it, so a raise refused on the
# wage went through at once on the transport.
GM_HELD_PAY = ('wage', 'retail_transport_allowance')


class RetailWageChange(models.Model):
    """A change to a pay figure: the wage or the fixed transport allowance.

    Every change HR made waited here for the General Manager. Since
    HR's own change is made at once and kept here already approved, so the list and the wage
    changes report still hold every change; somebody who does not decide HR's work still has his
    held, waiting for HR. The contract keeps the old figure until a waiting change is approved;
    the payslips read the contract, so nothing is paid on the new figure before."""
    _name = 'retail.wage.change'
    _description = "Wage change"
    _inherit = ['mail.thread', 'retail.gm.approval.mixin']
    _order = 'id desc'

    version_id = fields.Many2one('hr.version', string="Contract", required=True, readonly=True,
                                 ondelete='cascade', index=True)
    employee_id = fields.Many2one(related='version_id.employee_id', store=True,
                                  string="Employee")
    field_name = fields.Selection(
        [('wage', "Wage"), ('retail_transport_allowance', "Transport Allowance")],
        string="Changes", required=True, default='wage', readonly=True, index=True)
    old_wage = fields.Monetary(string="Current figure", readonly=True,
                               currency_field='currency_id')
    new_wage = fields.Monetary(string="New figure", readonly=True, currency_field='currency_id')
    # What the General Manager was last sent, as payslips keep retail_gm_net: his approval applies
    # that figure or nothing.
    gm_wage = fields.Monetary(string="Figure Sent for Approval", copy=False, readonly=True,
                              currency_field='currency_id')
    currency_id = fields.Many2one('res.currency', default=lambda s: s.env.company.currency_id,
                                  readonly=True)

    _GM_FIELDS = ('gm_state', 'gm_requested_by_id', 'gm_note', 'gm_approver', 'gm_wage')

    def _retail_field_label(self):
        return dict(self._fields['field_name']._description_selection(self.env)).get(
            self.field_name, '')

    def _compute_display_name(self):
        for change in self:
            name = change.employee_id.sudo().name or ''
            if change.field_name != 'wage':
                name = "%s (%s)" % (name, change._retail_field_label())
            change.display_name = "%s: %s → %s" % (name, change.old_wage, change.new_wage)

    def _retail_gm_summary(self):
        if self.field_name == 'retail_transport_allowance':
            return _("changing %(name)s's transport allowance from %(old)s to %(new)s",
                     name=self.employee_id.sudo().name, old="{:,.2f}".format(self.old_wage),
                     new="{:,.2f}".format(self.new_wage))
        return _("changing %(name)s's wage from %(old)s to %(new)s",
                 name=self.employee_id.sudo().name, old="{:,.2f}".format(self.old_wage),
                 new="{:,.2f}".format(self.new_wage))

    def _retail_gm_level(self):
        return 'hr'

    def _retail_gm_check_approver(self):
        super()._retail_gm_check_approver()
        refuse_own_pay(self.env, self.employee_id,
                       _("This is your own pay; another HR officer changes it."))

    def _retail_send(self):
        """Ask for approval, and keep the figure that was sent."""
        for change in self:
            change._retail_gm_request(
                action='ar_payroll.action_retail_wage_change', key='gm_wage_changes')
            change.sudo().write({'gm_wage': change.new_wage})

    def _retail_gm_apply(self):
        # Runs under the approval's sudo, which is what lets the figure through the gate below.
        for change in self:
            # Corrected while he decided, the figure is sent to him again; a row approved from a
            # list opened before that is refused rather than applied.
            if round(change.new_wage - change.gm_wage, 2):
                raise UserError(_(
                    "%(name)s is now %(now)s, not the %(sent)s you were sent; it has been sent "
                    "to you again.", name=change.employee_id.sudo().name,
                    now="{:,.2f}".format(change.new_wage), sent="{:,.2f}".format(change.gm_wage)))
            # HR changes the contract straight, so a change asked before may be older than the
            # figure on it: applied, it would undo HR's newer one.
            current = change.version_id[change.field_name]
            if round(current - change.old_wage, 2):
                raise UserError(_(
                    "%(name)s's figure is %(now)s now, not the %(old)s this change was asked "
                    "on. Refuse it, and change the figure again if it still has to change.",
                    name=change.employee_id.sudo().name, now="{:,.2f}".format(current),
                    old="{:,.2f}".format(change.old_wage)))
            change.version_id.write({change.field_name: change.new_wage})


class HrVersionWageGm(models.Model):
    _inherit = 'hr.version'

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.su:
            return super().create(vals_list)
        decides = self.env.user._retail_decides_hr_work()
        # A new version dated today becomes the contract the payslip reads, so a direct create or
        # copy with another figure changes pay as surely as a write. HR's figures stand at once,
        # and are recorded as changes like a write's; from anybody else the version starts on the
        # figures it supersedes, and the new ones wait for approval like any change.
        changed = {}
        vals_list = [dict(vals) for vals in vals_list]
        for index, vals in enumerate(vals_list):
            names = [name for name in GM_HELD_PAY if name in vals]
            if not names or not vals.get('employee_id'):
                continue
            employee = self.env['hr.employee'].sudo().browse(vals['employee_id'])
            on = fields.Date.to_date(vals.get('date_version')) or fields.Date.context_today(self)
            previous = (employee._get_version(on) or employee.version_id).sudo()
            moved = [name for name in names if previous[name] != (vals[name] or 0.0)]
            if decides and moved:
                refuse_own_pay(self.env, employee, _(
                    "This is your own pay; another HR officer changes it."))
            # A contract with no wage yet is a file being completed, not a change.
            if not previous.wage:
                continue
            for name in moved:
                changed.setdefault(index, []).append((name, previous[name], vals[name] or 0.0))
                if not decides:
                    vals[name] = previous[name]
        versions = super().create(vals_list)
        Change = self.env['retail.wage.change'].sudo()
        for index, figures in changed.items():
            # Held straight away rather than through write: a version created without a wage of its
            # own would read there as a file still being completed.
            for name, old_value, new_value in figures:
                if decides:
                    versions[index]._retail_record_pay(Change, name, old_value, new_value)
                else:
                    versions[index]._retail_hold_pay(Change, name, old_value, new_value)
        return versions

    def write(self, vals):
        names = [name for name in GM_HELD_PAY if name in vals]
        if not names or self.env.su:
            return super().write(vals)
        if self.env.user._retail_decides_hr_work():
            # HR changes pay at once, never its own: refused on any figure of one's own contract
            # that would move, as every other own pay is.
            moving = self.filtered(lambda version: any(
                version.sudo()[name] != (vals[name] or 0.0) for name in names))
            refuse_own_pay(self.env, moving.sudo().employee_id, _(
                "This is your own pay; another HR officer changes it."))
            changes = [(version, name, version.sudo()[name], vals[name] or 0.0)
                       for version in moving.filtered(lambda version: version.sudo().wage)
                       for name in names if version.sudo()[name] != (vals[name] or 0.0)]
            result = super().write(vals)
            Change = self.env['retail.wage.change'].sudo()
            for version, name, old_value, new_value in changes:
                version._retail_record_pay(Change, name, old_value, new_value)
            return result
        # The held figure goes on a change written in sudo, and the contract itself may then be
        # written nothing at all: without this a read-only role (the watch-only owner) could
        # rewrite the pending figure about to be approved.
        self.check_access('write')
        Change = self.env['retail.wage.change'].sudo()
        held = {}
        for version in self:
            current = version.sudo()
            # A figure typed on a contract with no wage yet is the file being completed, not a
            # change: the wage and the transport go in together on the first save.
            if not current.wage:
                continue
            for name in names:
                new_value = vals[name] or 0.0
                if current[name] == new_value:
                    continue
                held.setdefault(version, []).append(name)
                version._retail_hold_pay(Change, name, current[name], new_value)
        rest = self - self.browse([version.id for version in held])
        result = True
        if rest:
            result = super(HrVersionWageGm, rest).write(vals)
        for version, held_names in held.items():
            others = {k: v for k, v in vals.items() if k not in held_names}
            if others:
                result = super(HrVersionWageGm, version).write(others) and result
        return result

    def _retail_record_pay(self, Change, name, old_value, new_value):
        """One figure HR changed at once, kept as a change approved by that same decision: the
        wage changes report and the employee's history go on listing every change to pay,
        whoever made it, now that HR's no longer waits."""
        self.ensure_one()
        approver = 'gm' if self.env.user._retail_is_gm_approver() else 'hr'
        change = Change.create({'version_id': self.id, 'field_name': name, 'old_wage': old_value,
                                'new_wage': new_value, 'gm_wage': new_value,
                                'gm_state': 'approved', 'gm_approver': approver,
                                'gm_requested_by_id': self.env.uid})
        # As for a change that waits: the figure on the change, which only wage readers open; the
        # employee's chatter, which people who never see pay read, says only that it changed.
        label = change._retail_field_label()
        change.message_post(body=_("%(who)s changed the %(what)s to %(new)s.",
                                   who=self.env.user.name, what=label,
                                   new="{:,.2f}".format(new_value)))
        self.employee_id.sudo().message_post(body=_("%(who)s changed the %(what)s.",
                                                    who=self.env.user.name, what=label))

    def _retail_hold_pay(self, Change, name, old_value, new_value):
        """Put one figure changed on a change waiting for approval."""
        self.ensure_one()
        label = dict(Change._fields['field_name']._description_selection(self.env)).get(name, '')
        # The contract still shows the old figure while it waits, so the same change is often
        # typed twice: it corrects the one already waiting rather than asking again.
        pending = Change.search([('version_id', '=', self.id), ('field_name', '=', name),
                                 ('gm_state', '=', 'pending')], limit=1)
        if pending:
            if pending.new_wage != new_value:
                pending.write({'new_wage': new_value})
                pending.message_post(body=_(
                    "%(who)s corrected the new figure to %(new)s.", who=self.env.user.name,
                    new="{:,.2f}".format(new_value)))
                # Sent again, so what reached the approver's chat is always the figure waiting:
                # corrected in silence, a figure never sent was approved.
                pending.with_user(self.env.user)._retail_send()
            return
        change = Change.create({'version_id': self.id, 'field_name': name,
                                'old_wage': old_value, 'new_wage': new_value})
        change.with_user(self.env.user)._retail_send()
        # The figure goes on the change, which only wage readers open. The employee's chatter is
        # read by people who never see pay.
        change.message_post(body=_(
            "%(who)s changed the %(what)s to %(new)s; it applies once HR approves it.",
            who=self.env.user.name, what=label, new="{:,.2f}".format(new_value)))
        self.employee_id.sudo().message_post(body=_(
            "%(who)s changed the %(what)s; it applies once HR approves it.",
            who=self.env.user.name, what=label))
