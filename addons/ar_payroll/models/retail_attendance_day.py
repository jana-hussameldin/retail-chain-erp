from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date

from .retail_payroll_records import refuse_own_pay
from .hr_version import HrVersion

PAY_READERS = HrVersion._PAY_READERS


class RetailAttendanceDay(models.Model):
    """What the payslip needs to show about one attendance day: which deduction line it belongs
    to, what it is worth this month, the rule behind it, and whether HR waived it."""
    _inherit = 'retail.attendance.day'

    retail_waiver_id = fields.Many2one(
        'retail.deduction.waiver', string="Waiver",
        compute='_compute_retail_waiver', compute_sudo=True, search='_search_retail_waiver')
    retail_waived = fields.Boolean(
        string="Waived", compute='_compute_retail_waiver', compute_sudo=True,
        search='_search_retail_waived')
    retail_kind = fields.Selection(
        [('absence', "Absence"), ('lateness', "Lateness"), ('missing_punch', "Forgotten punch")],
        string="Violation", compute='_compute_retail_kind')
    # The day's days times the daily wage: read by a branch role, it was the wage of each of his
    # staff, one RPC away (house rule 10). The days themselves stay readable.
    retail_deduction_amount = fields.Monetary(
        string="Deducted", compute='_compute_retail_deduction_amount',
        groups=PAY_READERS,
        currency_field='retail_currency_id',
        help="The day's deduction at the daily wage of the payslip it was opened from. Zero once "
             "HR has waived it.")
    retail_currency_id = fields.Many2one(
        'res.currency', compute='_compute_retail_deduction_amount')
    retail_legal_reference = fields.Text(
        string="Legal Reference", compute='_compute_retail_kind')
    retail_waiver_ids = fields.One2many('retail.deduction.waiver', 'day_id',
                                            string="Waivers")
    # What HR may take off: a deduction for coming late, leaving early or a forgotten punch. An
    # absence is not waived here.
    retail_waivable = fields.Boolean(
        string="May Be Waived", compute='_compute_retail_waivable',
        help="A deduction for lateness, leaving early or a forgotten punch, not yet waived.")
    # Who took it off and why, on the row itself, in its own colour.
    retail_waiver_note = fields.Char(
        string="Deduction Waived", compute='_compute_retail_waiver_note', compute_sudo=True)

    # ------------------------------------------------------------------ the one final result A
    # waived day keeps the rules' verdict -- the waiver is the record that the rule produced a
    # deduction and somebody decided it should not be taken -- and only the payslip stopped counting
    # it. The day kept showing «أيام الخصم 0.25» and «خصم ربع يوم» with no sign of the waiver, and
    # HR thought it had never been taken off. The day now reads as the payslip does: nothing
    # deducted, and who waived it and why. Payroll still asks the waivers themselves
    # (hr.payslip._retail_attendance_days), so nothing counts twice.

    def _retail_confirmed_waiver(self):
        self.ensure_one()
        return self.sudo().retail_waiver_ids.filtered(lambda w: w.state == 'confirmed')[:1]

    @api.depends('retail_waiver_ids.state')
    def _compute_final_deduction_days(self):
        super()._compute_final_deduction_days()
        for day in self:
            if day._retail_confirmed_waiver():
                day.final_deduction_days = 0.0

    @api.depends('retail_waiver_ids.state', 'retail_waiver_ids.reason')
    def _compute_final_banner(self):
        return super()._compute_final_banner()

    def _retail_final_banner(self):
        banner = super()._retail_final_banner()
        waiver = self._retail_confirmed_waiver()
        if not waiver:
            return banner
        waived = _("Deduction waived by %(name)s — %(reason)s", name=waiver.waived_by.name,
                   reason=(waiver.reason or '').strip())
        return "%s · %s" % (waived, banner) if banner else waived

    @api.depends('retail_waiver_ids.state')
    def _compute_ladder_step(self):
        return super()._compute_ladder_step()

    def _retail_ladder_step(self):
        step = super()._retail_ladder_step()
        waiver = self._retail_confirmed_waiver()
        if step and waiver:
            return _("%(step)s · waived by %(name)s, nothing deducted", step=step,
                     name=waiver.waived_by.name)
        return step

    @api.depends('retail_waiver_ids.state', 'retail_waiver_ids.reason')
    def _compute_explanation(self):
        return super()._compute_explanation()

    def _build_explanation(self):
        text = super()._build_explanation()
        waiver = self._retail_confirmed_waiver()
        if not waiver:
            return text
        waived = _("%(name)s waived this deduction, so nothing is deducted for the day: "
                   "%(reason)s", name=waiver.waived_by.name, reason=(waiver.reason or '').strip())
        return "%s %s" % (text, waived) if text else waived

    def _retail_hr_decision_record(self):
        # HR may decide a waived day otherwise. Payroll leaves a waived day out altogether, so any
        # decision but a full day present takes the waiver back in HR's name, with the decision's
        # reason, and the payslip counts what was decided. The record stays; taking the decision
        # back does not bring the waiver back.
        result = super()._retail_hr_decision_record()
        waiver = self._retail_confirmed_waiver()
        if waiver and self.hr_decision != 'present':
            waiver.sudo().with_context(retail_waiver_decision=True).write({
                'state': 'refused', 'decided_by_id': self.env.uid,
                'decided_on': fields.Datetime.now(),
                'gm_note': _("Replaced by HR's decision on the attendance day: %(reason)s",
                             reason=(self.hr_decision_reason or '').strip())})
        return result

    @api.model
    def _retail_rejudge_from(self, employees, first, last=None):
        """A day judged again may break the run a continuous-absence warning stands on: an
        absence approved as a permission, an errand recorded over it. The warning goes with it."""
        result = super()._retail_rejudge_from(employees, first, last)
        if employees and first:
            self.env['retail.violation']._retail_withdraw_unfounded_absence_warnings(
                employees)
        return result

    WAIVABLE_KINDS = ('lateness', 'missing_punch')

    def _retail_ladder_sides(self):
        """Which end of the day a lateness deduction was for: 'late', 'early' or 'both'. Leaving
        early reaches the ladder only on a day judged before «المتمم» took it off,
        and then its minutes are inside excess_minutes beside the lateness."""
        self.ensure_one()
        if self.late_arrival:
            return 'both' if self.early_leave_minutes and self.excess_minutes > self.late_minutes \
                else 'late'
        # Nothing late was counted, so what climbed the ladder was the early leave (a day with no
        # shift has no early minutes and stays a lateness, as it always read).
        return 'early' if self.early_leave_minutes else 'late'

    @api.depends('state', 'missing_punch', 'deduction_days', 'retail_waiver_ids.state')
    def _compute_retail_waivable(self):
        for day in self:
            day.retail_waivable = bool(
                day.state == 'deduction' and day.deduction_days
                and day.retail_kind in self.WAIVABLE_KINDS and not day.retail_waived)

    def _retail_check_waivable_kind(self):
        """Only lateness, leaving early and a forgotten punch."""
        for day in self:
            if day.state != 'deduction' or day.retail_kind not in self.WAIVABLE_KINDS:
                raise UserError(_(
                    "Only a deduction for coming late, leaving early or a forgotten punch can be "
                    "waived. The day of %(date)s for %(employee)s is not one.",
                    date=day.date, employee=day.employee_id.sudo().name))

    @api.depends('retail_waiver_ids.state', 'retail_waiver_ids.reason')
    def _compute_retail_waiver_note(self):
        for day in self:
            waiver = day.retail_waiver_id
            day.retail_waiver_note = _(
                "Waived by %(who)s on %(date)s: %(reason)s", who=waiver.waived_by.name or '',
                date=format_date(self.env, fields.Datetime.context_timestamp(
                    day, waiver.waived_on).date()) if waiver.waived_on else '',
                reason=waiver.reason or '') if waiver else False

    @api.depends('retail_waiver_ids.state')
    def _compute_retail_waiver(self):
        waivers = self.env['retail.deduction.waiver'].sudo().search(
            [('day_id', 'in', self.ids), ('state', '=', 'confirmed')])
        by_day = {waiver.day_id.id: waiver for waiver in waivers}
        for day in self:
            day.retail_waiver_id = by_day.get(day.id, False)
            day.retail_waived = day.id in by_day

    def _retail_ladder_skip_domain(self):
        # A forgotten punch HR waived leaves the ladder too.
        return super()._retail_ladder_skip_domain() + self._retail_waived_domain(False)

    def _retail_waived_domain(self, waived):
        """Days with (or without) a waiver, as a subquery rather than every waiver loaded."""
        query = self.env['retail.deduction.waiver'].sudo()._search([('state', '=', 'confirmed')])
        return [('id', 'in' if waived else 'not in', query.subselect('day_id'))]

    @staticmethod
    def _retail_search_values(operator, value):
        """Odoo 19 rewrites '=' and '!=' to ('in', {...}) / ('not in', {...}) before a search
        method sees them; anything else is not supported and says so."""
        if operator not in ('in', 'not in'):
            return None
        return set(value) if not isinstance(value, (str, int, bool)) else {value}

    def _search_retail_waiver(self, operator, value):
        values = self._retail_search_values(operator, value)
        if values is None:
            return NotImplemented
        if not values <= {False, None}:
            raise UserError(_("Search days by whether they have a waiver, not by which one."))
        return self._retail_waived_domain(operator == 'not in')

    def _search_retail_waived(self, operator, value):
        values = self._retail_search_values(operator, value)
        if values is None:
            return NotImplemented
        wants_waived = True in values
        wants_unwaived = bool(values & {False, None})
        if wants_waived == wants_unwaived:
            # Both, or neither: every day, or no day.
            return [] if wants_waived == (operator == 'in') else [('id', '=', False)]
        return self._retail_waived_domain(wants_waived == (operator == 'in'))

    @api.depends('state', 'missing_punch', 'hr_decision', 'deduction_days')
    def _compute_retail_kind(self):
        Law = self.env['retail.payroll.law']
        codes = {'absence': 'ABS', 'lateness': 'LATE', 'missing_punch': 'MISSP'}
        for day in self:
            if day.state == 'absent':
                kind = 'absence'
            elif day.missing_punch:
                kind = 'missing_punch'
            elif day.state in ('permission', 'warning', 'deduction'):
                kind = 'lateness'
            else:
                kind = False
            day.retail_kind = kind
            # A deduction HR decided by hand is waived like a lateness but is no penalty.
            code = 'MANUAL' if day._retail_manual_deduction_days() else codes.get(kind)
            day.retail_legal_reference = Law._reference(code) if kind else False

    def _retail_month_law(self):
        # The rule is the one for an absence without permission: one HR accepted is not under it.
        texts = super()._retail_month_law()
        if self.retail_legal_reference and not (
                self.state == 'absent' and not self._retail_absence_unexcused()):
            texts.append(self.retail_legal_reference)
        if self.motammem_minutes:
            texts.append(self.env['retail.payroll.law']._reference('MOTAMMEM'))
        return texts

    @api.depends_context('retail_daily_rate')
    def _compute_retail_deduction_amount(self):
        rate = self.env.context.get('retail_daily_rate') or 0.0
        for day in self:
            day.retail_currency_id = day.employee_id.sudo().company_id.currency_id \
                or self.env.company.currency_id
            day.retail_deduction_amount = 0.0 if day.retail_waived else round(
                day.deduction_days * (rate or day.employee_id.sudo().version_id.retail_daily_rate
                                      or 0.0), 2)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_waived(self):
        """A waiver is HR's decision, kept with its reason, and it dies with its day: the hourly
        rebuild then makes the day again without it, and the deduction HR took off comes back.
        The engine, which runs as the superuser, still removes a day it no longer judges at all:
        with no day there is no deduction left to waive."""
        if self.env.su:
            return
        waived = self.env['retail.deduction.waiver'].sudo().search([('day_id', 'in', self.ids)])
        if waived:
            raise UserError(_(
                "The day of %(date)s for %(employee)s carries a deduction HR waived, with a "
                "reason on record. It cannot be deleted while that decision stands.",
                date=waived[0].date, employee=waived[0].employee_id.name))

    def action_retail_waive(self):
        self.ensure_one()
        if not self.env.user._retail_decides_hr_work():
            raise UserError(_("Only HR can waive an attendance deduction."))
        if not self.deduction_days or self.retail_waived:
            raise UserError(_("There is no deduction on this day left to waive."))
        self._retail_check_waivable_kind()
        refuse_own_pay(self.env, self.employee_id,
                       _("Your own deduction is waived by another HR officer."))
        return {
            'type': 'ir.actions.act_window',
            'name': _("Waive this deduction"),
            'res_model': 'retail.deduction.waive.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_day_id': self.id},
        }

    def action_retail_waive_full_shift(self):
        """The waiver above for a late or early day whose presence still covered the whole shift
, with the reason already saying so.
        The same waiver and the same wizard, so it applies at once and the General Manager is
        told, as every waiver is."""
        self.ensure_one()
        if not self.full_shift_worked:
            raise UserError(_(
                "The time present on this day does not reach the length of the shift, so there "
                "is no full shift to waive the deduction for."))
        action = self.action_retail_waive()
        action['context'] = dict(action['context'], default_reason=_(
            "The whole shift was worked: %(summary)s", summary=self.shift_time_summary))
        return action

    def action_retail_waive_full_shift_many(self):
        """The rows HR ticked on the table of deductions that may go, waived
        in one press: HR's hand, not the system's. Only the days whose
        presence covered the whole shift go; any other ticked row is left as it is and named."""
        if not self.env.user._retail_decides_hr_work():
            raise UserError(_("Only HR can waive an attendance deduction."))
        days = self.filtered(lambda day: day.full_shift_worked and not day.retail_waived)
        # The officer's own rows are left for another officer, and named.
        own = days.filtered(lambda day: not self.env.su
                            and day.employee_id.sudo().user_id == self.env.user)
        days -= own
        if own and not days:
            raise UserError(_("Your own deduction is waived by another HR officer."))
        if not days:
            raise UserError(_(
                "None of the chosen days is a deduction on a full shift worked that is still "
                "standing. A shorter day is waived from its own row, with a reason."))
        self.env['retail.deduction.waiver'].create([{
            'day_id': day.id,
            'reason': _("The whole shift was worked: %(summary)s", summary=day.shift_time_summary),
        } for day in days])
        skipped = len(self) - len(days)
        return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
            'type': 'success',
            'message': _("%(count)s deductions waived.", count=len(days)) + (
                " " + _("%(skipped)s chosen days were left: not a full shift, or already waived.",
                        skipped=skipped - len(own)) if skipped - len(own) else "") + (
                " " + _("%(own)s chosen days are your own and were left for another HR officer.",
                        own=len(own)) if own else ""),
            'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
        }}
