"""HR's own decision on an attendance day.

The calculation stays automatic for everybody. On top of it an HR officer may decide any day of an
open month by hand, with a reason: present for the full day, a forgotten punch, absent without
permission, a rest day, an official errand or a number of days deducted -- and, with ar_leave,
absent with permission, annual leave, sick leave, casual leave or a day off for an official
holiday. HR approves its own decisions: no branch manager, operations manager or
General Manager step (owner: HR's internal work is HR's to finish; only the month close stays with
the General Manager).

WHY IT IS APPLIED AT THE END OF THE BUILD, NOT WRITTEN OVER THE DAY ONCE
------------------------------------------------------------------------
Every input of a day can still be corrected, and the day is rebuilt from them every hour. A figure
written over the day once would be undone by the next run; a decision stored beside the evidence and
put back on top of the automatic judgment every time (_build_for_employee) holds until HR presses
. The automatic judgment is still worked out on every build and
kept beside the decision (auto_state, «حساب السيستم»), so HR always sees what the rules would say.

Applied in the month's order like everything else, a forgotten punch HR decided takes its place on
that ladder -- its warning, quarter or half day counted from the days before it, and counted by the
days after it -- while a manual deduction moves no step of the lateness ladder: it is HR's figure,
not a lateness.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .retail_attendance_day import ABSENCE_DEDUCTION_DAYS, DAY_STATES

# The decisions ar_attendance carries itself; ar_leave adds those that are leave, in HR's order:
# present, forgotten punch, with permission, without, annual, sick, casual, holiday day off, rest
# day, errand, manual deduction.
HR_DECISIONS = [('present', "Present, full day"),
                ('forgotten', "Forgotten punch"),
                ('unexcused', "Absent without permission"),
                ('rest', "Rest day"),
                ('mission', "Official errand"),
                ('deduction', "Manual deduction")]
DEDUCTION_PRESETS = [('0.25', "A quarter day"),
                     ('0.5', "Half a day"),
                     ('1', "One day"),
                     ('1.5', "A day and a half"),
                     ('2', "Two days"),
                     ('3', "Three days"),
                     ('other', "Another number")]
# The most one decision may deduct: the law's five days a month of disciplinary deductions, so a
# slip of the keyboard -- 15 for 1.5 -- cannot take half a month's pay.
MAX_DECISION_DAYS = 5.0

# What the automatic judgment worked out about the permission balance and the ladders. A decided
# day starts from none of it: it spends no permission minutes and climbs no ladder but its own.
_JUDGMENT_RESET = {
    'permission_used': False, 'permission_kind': False, 'permission_minutes_charged': 0,
    'permission_requested': False, 'permission_uncovered_minutes': 0,
    'permission_refusal': False, 'late_arrival': False, 'excess_minutes': 0, 'late_forgiven': False,
    'missing_punch': False, 'violation_sequence': 0, 'deduction_step': False,
    'deduction_days': 0.0, 'roster_unapproved': False, 'motammem_minutes': 0,
}


class RetailAttendanceDayDecision(models.Model):
    _inherit = 'retail.attendance.day'

    hr_decision = fields.Selection(
        HR_DECISIONS, string="HR Decision", readonly=True, copy=False, index=True,
        help="What HR decided this day was, by hand and with a reason. It holds through every "
             "recalculation until HR takes it back; the system's own calculation stays beside "
             "it.")
    hr_decision_days = fields.Float(
        string="Days Deducted by HR", readonly=True, copy=False, digits=(16, 2))
    hr_decision_reason = fields.Text(string="Reason for the Decision", readonly=True, copy=False)
    hr_decision_by = fields.Many2one('res.users', string="Decided by", readonly=True, copy=False)
    hr_decision_on = fields.Datetime(string="Decided on", readonly=True, copy=False)
    # The automatic judgment the decision sits on, refreshed on every build: what the rules say
    # of the day without HR. Empty while nobody decided the day -- then the day is its own.
    auto_state = fields.Selection(DAY_STATES, string="System's Outcome", readonly=True,
                                  copy=False)
    auto_deduction_days = fields.Float(string="System's Deduction", readonly=True, copy=False)
    auto_missing_punch = fields.Boolean(string="System Saw a Forgotten Punch", readonly=True,
                                        copy=False)
    hr_system_result = fields.Char(
        compute='_compute_hr_system_result', string="System's Calculation",
        help="What the rules make of this day on their own, whatever HR decided.")
    # The one figure the day shows: the rules' deduction or HR's decision, less what HR waived
    # (ar_payroll). Stored, for the lists' sums.
    final_deduction_days = fields.Float(
        compute='_compute_final_deduction_days', store=True, string="Days Deducted",
        help="What the day finally costs: the rules' deduction or HR's decision on the day, less "
             "any deduction HR waived.")
    final_banner = fields.Char(
        compute='_compute_final_banner', string="Final Word",
        help="Who decided this day by hand, or waived its deduction, and why.")

    @api.depends('deduction_days')
    def _compute_final_deduction_days(self):
        for day in self:
            day.final_deduction_days = day.deduction_days

    @api.depends('hr_decision', 'hr_decision_reason')
    @api.depends_context('lang')
    def _compute_final_banner(self):
        for day in self:
            day.final_banner = day._retail_final_banner()

    def _retail_final_banner(self):
        self.ensure_one()
        if not self.hr_decision:
            return False
        return _("HR decision: %(decision)s — %(reason)s",
                 decision=self._retail_hr_decision_label(),
                 reason=(self.hr_decision_reason or '').strip())

    @api.depends('hr_decision', 'auto_state', 'auto_deduction_days', 'auto_missing_punch',
                 'state', 'deduction_days', 'missing_punch')
    @api.depends_context('lang')
    def _compute_hr_system_result(self):
        states = dict(self._fields['state']._description_selection(self.env))
        for day in self:
            if day.hr_decision:
                state, days, forgotten = (day.auto_state, day.auto_deduction_days,
                                          day.auto_missing_punch)
            else:
                state, days, forgotten = day.state, day.deduction_days, day.missing_punch
            if not state:
                day.hr_system_result = _("Nothing to judge: the rules keep no day here")
                continue
            outcome = states.get(state, state)
            if forgotten and state in ('warning', 'deduction'):
                outcome = _("Forgotten punch: %(outcome)s", outcome=outcome)
            day.hr_system_result = _(
                "%(outcome)s, %(days)s day(s) deducted", outcome=outcome, days='%g' % days) \
                if days else _("%(outcome)s, nothing deducted", outcome=outcome)

    # ------------------------------------------------------------------ in the build

    @api.model
    def _retail_unjudged_values(self, attendances):
        """A day the rules no longer judge at all, kept because HR decided it: the same blank day
        a full-day errand starts from, with no outcome of its own."""
        return dict(self._apply_full_day_mission(attendances), state=False)

    @api.model
    def _retail_apply_hr_decision(self, record, employee, policy, day, values):
        """`values`, the day's automatic judgment, with HR's decision on `record` over it."""
        values = dict(values)
        automatic = {'auto_state': values.get('state') or False,
                     'auto_deduction_days': values.get('deduction_days') or 0.0,
                     'auto_missing_punch': bool(values.get('missing_punch'))}
        # The minutes the rules would have taken stay in the month's balance.
        if values.get('permission_minutes_charged'):
            values['permission_balance_left'] = (values.get('permission_balance_left') or 0) \
                + values['permission_minutes_charged']
        values.update(_JUDGMENT_RESET, **automatic)
        if record.hr_decision == 'forgotten':
            values['missing_punch'] = True
            return self._apply_missing_punch(employee, policy, day, values)
        values.update(record._retail_hr_decision_outcome())
        return values

    def _retail_hr_decision_outcome(self):
        """{'state': ..., 'deduction_days': ...} for the decisions that need no ladder."""
        self.ensure_one()
        if self.hr_decision == 'unexcused':
            return {'state': 'absent', 'deduction_days': ABSENCE_DEDUCTION_DAYS}
        if self.hr_decision == 'rest':
            return {'state': 'rest'}
        if self.hr_decision == 'mission':
            return {'state': 'mission'}
        if self.hr_decision == 'deduction':
            return {'state': 'deduction', 'deduction_days': self.hr_decision_days}
        return {'state': 'ok'}

    def _retail_manual_deduction_days(self):
        """The days HR deducted on this day by hand, or 0.

        The one place that says what a manual deduction is and that it is no penalty: it has its own line on the payslip and its
        own column on the sheets, and stays outside the five-day cap. Payroll reads it from here."""
        self.ensure_one()
        return self.deduction_days if self.hr_decision == 'deduction' else 0.0

    def _retail_disciplinary_days(self):
        self.ensure_one()
        if self._retail_manual_deduction_days():
            return 0.0
        return super()._retail_disciplinary_days()

    # ------------------------------------------------------------------ what the screens say

    def _retail_hr_decision_label(self):
        self.ensure_one()
        return dict(self._fields['hr_decision']._description_selection(self.env)).get(
            self.hr_decision, '')

    def _build_explanation(self):
        if not self.hr_decision:
            return super()._build_explanation()
        name = self.hr_decision_by.name or "?"
        if self.hr_decision == 'forgotten':
            if self.state == 'warning':
                outcome = _("a warning, nothing deducted")
            else:
                outcome = _("%(amount)s of a day deducted", amount=self._retail_step_amount())
            sentence = _("Decided by hand by %(name)s: a forgotten punch, no. %(n)s this month, "
                         "%(outcome)s.", name=name, n=self.violation_sequence, outcome=outcome)
        else:
            sentence = self._retail_hr_decision_sentence(name)
        reason = (self.hr_decision_reason or '').strip()
        return "%s %s" % (sentence, _("Reason: %(reason)s", reason=reason)) if reason \
            else sentence

    def _retail_hr_decision_sentence(self, name):
        self.ensure_one()
        if self.hr_decision == 'unexcused' and not self._retail_disciplinary_days():
            return _("Decided by hand by %(name)s: absent without permission, only the day not "
                     "worked is deducted (%(days)s day), with no penalty.",
                     name=name, days='%g' % self.deduction_days)
        if self.hr_decision == 'unexcused':
            return _("Decided by hand by %(name)s: absent without permission, %(days)s days "
                     "deducted -- the day not worked and half a day's penalty.",
                     name=name, days='%g' % self.deduction_days)
        if self.hr_decision == 'mission':
            return _("Decided by hand by %(name)s: on an official errand, nothing deducted.",
                     name=name)
        if self.hr_decision == 'rest':
            return _("Decided by hand by %(name)s: a rest day, nothing expected and nothing "
                     "deducted.", name=name)
        if self.hr_decision == 'deduction':
            return _("Decided by hand by %(name)s: %(days)s day(s) deducted.",
                     name=name, days='%g' % self.deduction_days)
        return _("Decided by hand by %(name)s: present for the full day, nothing deducted.",
                 name=name)

    def _retail_ladder_step(self):
        if not self.hr_decision:
            return super()._retail_ladder_step()
        decision = self._retail_hr_decision_label()
        if self.missing_punch and self.state == 'warning':
            return _("%(decision)s no. %(n)s, by HR: warning", decision=decision,
                     n=self.violation_sequence)
        if self.missing_punch:
            return _("%(decision)s no. %(n)s, by HR: %(days)s day(s) deducted",
                     decision=decision, n=self.violation_sequence,
                     days='%g' % self.deduction_days)
        if self.deduction_days:
            return _("%(decision)s, by HR: %(days)s day(s) deducted", decision=decision,
                     days='%g' % self.deduction_days)
        return _("%(decision)s, by HR: nothing deducted", decision=decision)

    def _retail_hr_decision_note(self, choice, days=0.0):
        """What `choice` would do to this day, said before HR saves it."""
        self.ensure_one()
        if choice == 'present':
            return _("Nothing deducted, and nothing taken from the permission balance.")
        if choice == 'forgotten':
            if self.policy_id and self.date \
                    and self.policy_id._retail_quarter_day_only(self.date):
                return _("On the month's forgotten-punch ladder: a warning the first time, a "
                         "quarter day every time after.")
            return _("On the month's forgotten-punch ladder: a warning the first time, a quarter "
                     "day the second, half a day from the third.")
        if choice == 'unexcused':
            return _("A day and a half deducted: the day not worked and half a day's penalty.")
        if choice == 'rest':
            return _("A rest day: nothing expected, nothing deducted, and no absence.")
        if choice == 'mission':
            return _("An official errand is recorded for the day: nothing deducted.")
        if choice == 'deduction':
            return _("%(days)s day(s) deducted by hand, not as a penalty.", days='%g' % days) \
                if days > 0 \
                else _("Choose how much to deduct.")
        return False

    # ------------------------------------------------------------------ deciding

    def _retail_check_hr_decision(self):
        """Whoever decides HR's work (res.users._retail_decides_hr_work, the rule every other
        act of HR's own asks since the same day): never somebody who holds HR's group only to
        watch, nor a branch manager. Never on their own day, and only while the month is open."""
        user = self.env.user
        if not (user.has_group('hr.group_hr_user') and user._retail_decides_hr_work()):
            raise UserError(_("Only HR decides an attendance day by hand."))
        Close = self.env['retail.attendance.month.close']
        for day in self:
            if day.employee_id & self.env.user.employee_ids:
                raise UserError(_("Your own attendance day is decided by somebody else in HR."))
            Close._retail_assert_open(day.employee_id, [day.date])

    def action_open_hr_decision(self):
        """The dialog behind the box on the day form, opened on the choice pressed."""
        self.ensure_one()
        self._retail_check_hr_decision()
        choice = self.env.context.get('retail_decision') or self.hr_decision or False
        same = choice and choice == self.hr_decision
        preset = False
        if same and choice == 'deduction':
            preset = next((key for key, _label in DEDUCTION_PRESETS
                           if key != 'other' and float(key) == self.hr_decision_days), 'other')
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'retail.attendance.day.decision',
            'view_mode': 'form',
            'target': 'new',
            'name': _("HR decision"),
            'context': {
                'default_day_id': self.id,
                'default_choice': choice,
                'default_reason': self.hr_decision_reason if same else False,
                'default_deduction_preset': preset or '0.5',
                'default_deduction_other': self.hr_decision_days if preset == 'other' else 0.0,
            },
        }

    def _retail_set_hr_decision(self, choice, reason, days=0.0):
        """Decide this day by hand, and judge its month again from it."""
        self.ensure_one()
        self._retail_check_hr_decision()
        if choice not in dict(self._fields['hr_decision'].selection):
            raise UserError(_("Choose what the day was first."))
        reason = (reason or '').strip()
        if not reason:
            raise UserError(_("Write the reason for the decision."))
        if choice != 'deduction':
            days = 0.0
        elif not 0 < (days or 0) <= MAX_DECISION_DAYS:
            raise UserError(_("A manual deduction is more than nothing and at most %(max)s days.",
                              max='%g' % MAX_DECISION_DAYS))
        self._retail_check_hr_decision_choice(choice)
        self._retail_hr_decision_undo()
        self.sudo().write({
            'hr_decision': choice, 'hr_decision_days': days, 'hr_decision_reason': reason,
            'hr_decision_by': self.env.uid, 'hr_decision_on': fields.Datetime.now()})
        self._retail_hr_decision_record()
        self.env['retail.attendance.day']._retail_rejudge_from(
            self.employee_id, self.date)
        return True

    def action_hr_decision_revert(self):
        """«رجوع للحساب الأوتوماتيك»: the day is the rules' again, and what the decision recorded
        outside it is taken back with it."""
        self._retail_check_hr_decision()
        for day in self.filtered('hr_decision'):
            day.sudo().write({'hr_decision': False, 'hr_decision_days': 0.0,
                              'hr_decision_reason': False, 'hr_decision_by': False,
                              'hr_decision_on': False})
            day._retail_hr_decision_undo()
            self.env['retail.attendance.day']._retail_rejudge_from(
                day.employee_id, day.date)
        return True

    def _retail_recorded_errand(self):
        """An errand recorded for this day by anything but a decision on it."""
        self.ensure_one()
        return self.env['retail.attendance.mission'].sudo().search([
            ('employee_id', '=', self.employee_id.id), ('state', '=', 'recorded'),
            ('date_from', '<=', self.date), ('date_to', '>=', self.date),
            ('hr_decision_day_id', '!=', self.id)], limit=1)

    def _retail_check_hr_decision_choice(self, choice):
        """Refuse a choice this day cannot take, before anything is written."""
        self.ensure_one()
        if choice == 'mission' and self._retail_recorded_errand().mission_type == 'half':
            raise UserError(_(
                "%(employee)s already has a half-day errand recorded on %(day)s. Cancel it from "
                "the errands first, or decide the day another way.",
                employee=self.employee_id.sudo().name, day=self.date))

    def _retail_hr_decision_record(self):
        """What the decision records outside the day -- the errand it is. ar_leave adds the
        absence review it settles. Returns the errand, if one stands for the day."""
        self.ensure_one()
        Mission = self.env['retail.attendance.mission'].sudo()
        if self.hr_decision != 'mission':
            return Mission
        recorded = self._retail_recorded_errand()
        if recorded:
            # Already a full-day errand: the decision stands on it, and taking it back leaves it.
            return recorded
        reason = self.hr_decision_reason
        return Mission.with_context(retail_rejudge_later=True).create({
            'employee_id': self.employee_id.id, 'date_from': self.date, 'date_to': self.date,
            'mission_type': 'full', 'destination': reason.splitlines()[0][:100],
            'reason': reason, 'hr_decision_day_id': self.id})

    def _retail_hr_decision_undo(self):
        """Take back what the decision recorded outside the day: its errand, cancelled rather than
        deleted, as every errand is."""
        self.env['retail.attendance.mission'].sudo().search([
            ('hr_decision_day_id', 'in', self.ids), ('state', 'in', ('requested', 'recorded')),
        ]).with_context(retail_rejudge_later=True).write({'state': 'cancelled'})
