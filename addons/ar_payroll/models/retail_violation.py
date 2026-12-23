"""Violations of the internal work regulation, and the penalty each one carries.

The regulation names a penalty for each violation, and for most of them a harsher one on repetition.
This model is where a violation is recorded: the branch -- its account or its accountant -- or HR
says what happened; HR approves; and the penalty is worked out from the regulation, not typed by
hand, so two branches cannot punish the same thing differently.

WHY A VIOLATION IS NOT JUST A PENALTY DEDUCTION
-----------------------------------------------
Half of the regulation's penalties are a warning, and a warning costs nothing: a deduction of zero
is refused on purpose (retail.salary.charge._check_amount). Yet the warning is exactly what
makes the NEXT one a deduction, so it has to be on the record. The violation is that record; when
the penalty includes days of pay, approving it raises the deduction for them through the same
charge the rest of payroll reads -- so the five-day monthly cap of Labour Law 14/2025 and the
written-investigation rule above one day still apply, unchanged.

WHAT THE BRANCH SEES
--------------------
Days, never money. The amount of a penalty is days times the daily wage, and the branch accountant
may not see the wage. The deduction itself is created by HR's approval.

REPETITION
----------
"On repetition" is counted inside the financial month (21st to 20th), the same window the
forgotten-punch ladder already counts in. The regulation does not name a window; the month is the
one every other count in this system uses.
"""
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from odoo.addons.ar_leave.models.retail_absence_streak import RUN_NEUTRAL, absence_runs

from .retail_payroll_records import refuse_own_pay

# type: (label, clause of the regulation, penalty on the 1st, 2nd, 3rd... occurrence)
# Each penalty is (warning, days). None for days means HR decides the days when approving: the
# regulation says "a penalty according to the internal regulation" without a figure.
VIOLATIONS = {
    'workplace': ("Leaving the assigned place of work", 29,
                  [(False, 0.25)]),
    'hierarchy': ("Not following the chain of command", 30,
                  [(True, 0.0), (False, 0.25)]),
    'task': ("Not carrying out a task from the direct manager", 31,
             [(True, 0.25)]),
    'interference': ("Interfering in work outside one's own duties", 32,
                     [(True, 0.0), (False, 0.25)]),
    'left_without_permission': ("Leaving work without permission", 33,
                                [(False, 1.0), (False, 2.0), (False, 4.0)]),
    'assault': ("Verbal or physical assault, or indecent gestures, on colleagues or managers", 34,
                [(True, 3.0)]),
    'uniform': ("Not wearing the company uniform / appearance", 19,
                [(True, None)]),
    'forbidden_dress': ("Forbidden dress (slippers, torn trousers, shorts)", 21,
                        [(True, None)]),
    'forgotten_punch_repeat': ("Forgetting the fingerprint again after the third time", 6,
                               [(True, None)]),
    'absence_5_days': ("Absent 5 days in a row without an accepted excuse: first dismissal warning",
                       26, [(True, 0.0)]),
    'absence_10_days': ("Absent 10 days in a row without an accepted excuse: second dismissal "
                        "warning, dismissal", 26, [(True, 0.0)]),
    'other': ("Breach of the regulations, company property or instructions", 35,
              [(True, None)]),
}


class RetailViolation(models.Model):
    _name = 'retail.violation'
    # Its «الفروع» side panel lists every branch (ar_hr, retail_branch_panel).
    _retail_branch_panel_fields = ('department_id',)
    _description = 'Violation of the Work Regulation'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'retail.dated.branch.mixin']
    _order = 'date desc, id desc'
    _retail_branch_date = 'date'

    name = fields.Char(compute='_compute_name', store=True)
    employee_id = fields.Many2one(
        'hr.employee', required=True, index=True, tracking=True, ondelete='restrict')
    department_id = fields.Many2one(
        'hr.department', compute='_compute_retail_dated_branch', store=True, index=True,
        readonly=True, string='Department',
        help="The branch the employee belonged to on this record's own date, not the one they"
             " are in today: a transfer leaves the past where it happened.")
    date = fields.Date(required=True, default=fields.Date.context_today, tracking=True,
                       index=True)
    violation_type = fields.Selection(
        [(key, label) for key, (label, _clause, _ladder) in VIOLATIONS.items()],
        string="Violation", required=True, tracking=True)
    description = fields.Text(
        required=True, tracking=True,
        help="What happened, in the words the employee would be told. Above one day's pay this is "
             "also the written investigation the law asks for.")
    clause = fields.Char(
        compute='_compute_penalty', string="Regulation clause",
        help="The clause of the work regulation (لائحة العمل التنظيمية) this violation falls "
             "under.")

    occurrence = fields.Integer(
        compute='_compute_penalty', string="Occurrence this month",
        help="Which time this is for the same violation inside the financial month, this one "
             "included. The penalty follows it.")
    penalty_warning = fields.Boolean(compute='_compute_penalty', string="Warning")
    penalty_days = fields.Float(
        compute='_compute_penalty', string="Deduction (days)", digits=(16, 2),
        help="Days of pay the regulation takes for this occurrence.")
    penalty_days_by_hr = fields.Boolean(
        compute='_compute_penalty',
        help="The regulation names no figure for this violation, so HR sets the days.")
    hr_days = fields.Float(
        string="Days set by HR", digits=(16, 2), tracking=True,
        help="For a violation the regulation leaves to the internal rules: the days of pay HR "
             "decides on. Zero keeps it a warning only.")
    penalty_summary = fields.Char(compute='_compute_penalty', string="Penalty")

    state = fields.Selection(
        [('draft', 'Draft'), ('to_approve', 'Awaiting HR'), ('approved', 'Approved'),
         ('refused', 'Refused')],
        default='draft', required=True, tracking=True, index=True)
    recorded_by = fields.Many2one('res.users', readonly=True, default=lambda s: s.env.user)
    approved_by = fields.Many2one('res.users', readonly=True, tracking=True)
    approved_on = fields.Datetime(readonly=True)
    refusal_reason = fields.Text(tracking=True)
    # The pay side's only: the branch records and reads violations in days, and the deduction is
    # days times the daily wage.
    charge_id = fields.Many2one(
        'retail.salary.charge', string="Deduction", readonly=True, copy=False,
        groups='hr.group_hr_user,payroll.group_payroll_user,ar_hr.group_finance_manager,'
               'ar_hr.group_ceo,ar_hr.group_operations_manager,ar_hr.group_executive_viewer',
        help="The deduction approving this raised, when the penalty includes days of pay.")
    system_generated = fields.Boolean(
        readonly=True, help="Raised by the system itself (continuous absence), not by a person.")

    @api.depends('employee_id', 'violation_type', 'date')
    def _compute_name(self):
        labels = dict(self._fields['violation_type']._description_selection(self.env))
        for record in self:
            record.name = "%s - %s" % (record.employee_id.name or '',
                                       labels.get(record.violation_type, ''))

    # ------------------------------------------------------------------ the regulation

    def _same_this_month(self):
        """Earlier approved violations of the same kind in this record's financial month."""
        self.ensure_one()
        date_from, date_to = self.env['res.company']._retail_financial_month(self.date)
        return self.sudo().search([
            ('id', '!=', self._origin.id or 0),
            ('employee_id', '=', self.employee_id.id),
            ('violation_type', '=', self.violation_type),
            ('state', '=', 'approved'),
            ('date', '>=', date_from), ('date', '<=', date_to),
            '|', ('date', '<', self.date),
            '&', ('date', '=', self.date), ('id', '<', self._origin.id or 0),
        ])

    @api.depends_context('lang')
    @api.depends('employee_id', 'violation_type', 'date', 'hr_days', 'state')
    def _compute_penalty(self):
        for record in self:
            if not record.violation_type or not record.employee_id or not record.date:
                record.update({'clause': False, 'occurrence': 0, 'penalty_warning': False,
                               'penalty_days': 0.0, 'penalty_days_by_hr': False,
                               'penalty_summary': False})
                continue
            _label, clause, ladder = VIOLATIONS[record.violation_type]
            occurrence = len(record._same_this_month()) + 1
            warning, days = ladder[min(occurrence, len(ladder)) - 1]
            if record.violation_type == 'left_without_permission' and occurrence > len(ladder):
                # "Doubled with repetition": every further time doubles the last.
                days = ladder[-1][1] * 2 ** (occurrence - len(ladder))
            by_hr = days is None
            days = record.hr_days if by_hr else days
            parts = []
            if warning:
                parts.append(_("Warning"))
            if days:
                parts.append(_("%(days)s day(s) of pay", days=("%g" % days)))
            if by_hr and not days:
                parts.append(_("days set by HR"))
            record.update({
                'clause': _("Clause %(n)s", n=clause),
                'occurrence': occurrence,
                'penalty_warning': warning,
                'penalty_days': days or 0.0,
                'penalty_days_by_hr': by_hr,
                'penalty_summary': " + ".join(parts),
            })

    # ------------------------------------------------------------------ the workflow

    def _is_hr(self):
        """HR deciding a violation: whoever decides HR's work (res.users.
        _retail_decides_hr_work), as for wages, payslips and settlements -- never somebody
        who holds HR's group only to watch, who records and submits like anybody else."""
        return self.env.user._retail_decides_hr_work()

    # Who recorded and decided it, and whether the system raised it: written by the record's own
    # steps only. A branch set "recorded by" to the General Manager and marked its own violation as
    # raised by the system.
    _RETAIL_AUDIT_FIELDS = ('recorded_by', 'approved_by', 'approved_on', 'system_generated')

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.su:
            return super().create(vals_list)
        hr = self._is_hr()
        records = self
        if not hr:
            # The same rule as write: a branch records a violation, HR decides it. A default_* key
            # would otherwise set the decision as the "default" of the new record.
            records = self.with_context({key: value for key, value in self.env.context.items()
                                         if key not in ('default_state', 'default_hr_days')})
        for values in vals_list:
            for name in self._RETAIL_AUDIT_FIELDS:
                values.pop(name, None)
            values['recorded_by'] = self.env.uid
            if not hr and (values.get('state') not in (None, 'draft', 'to_approve')
                           or values.get('hr_days')):
                raise UserError(_("A violation is decided by HR."))
        return super(RetailViolation, records).create(vals_list)

    def write(self, values):
        if not self.env.su and set(self._RETAIL_AUDIT_FIELDS) & set(values):
            raise UserError(_("Who recorded and decided a violation is written by its own "
                              "buttons, not edited."))
        # The branch records a violation and submits it; HR decides it. Without this a branch
        # could set its own violation to approved over RPC (raising the count that escalates the
        # next real penalty) or change one already with HR.
        if not (self.env.su or self._is_hr()):
            if values.get('state') not in (None, 'draft', 'to_approve') or 'hr_days' in values:
                raise UserError(_("A violation is decided by HR."))
            submitted = self.filtered(lambda r: r.state != 'draft')
            if submitted and values.get('state') != 'draft' and set(values) - {
                    'state', 'message_ids', 'message_follower_ids', 'activity_ids',
                    'message_main_attachment_id'}:
                raise UserError(_("This violation is with HR. Send it back to draft to change it."))
        return super().write(values)

    def action_submit(self):
        for record in self:
            if record.state != 'draft':
                raise UserError(_("Only a draft violation can be submitted."))
            record.state = 'to_approve'
            record.message_post(body=_("Submitted; waiting for HR to approve it."))
        return True

    def action_approve(self):
        if not self._is_hr():
            raise UserError(_("A violation is approved by HR."))
        for record in self:
            if record.state not in ('draft', 'to_approve'):
                raise UserError(_("Only a violation not yet decided can be approved."))
            days = record.penalty_days
            record.write({'state': 'approved'})
            record.sudo().write({'approved_by': self.env.uid,
                                 'approved_on': fields.Datetime.now()})
            if days > 0 and not record.charge_id:
                record._raise_deduction(days)
            record.message_post(body=_("Approved: %(penalty)s.",
                                       penalty=record.penalty_summary or _("no penalty")))
        return True

    def _raise_deduction(self, days):
        """The days of pay, as a penalty deduction HR has approved -- through the charge's own
        confirmation, so the five-day monthly cap is checked exactly as for any other penalty."""
        self.ensure_one()
        Charge = self.env['retail.salary.charge']
        rate = Charge.sudo().new({'date': self.date})._retail_rate(self.employee_id)
        if not rate:
            raise UserError(_(
                "%(employee)s has no basic wage on file, so %(days)s day(s) of pay cannot be "
                "turned into an amount. Record the wage first.",
                employee=self.employee_id.name, days=("%g" % days)))
        charge = Charge.create({
            'employee_id': self.employee_id.id,
            'charge_type': 'deduction',
            'reason_type': 'penalty',
            'date': self.date,
            'amount': round(days * rate, 2),
            'reason': "%s (%s)" % (self.name, self.clause),
            'investigation_note': self.description,
        })
        # HR's approval of the violation is HR's signature on the deduction, which a penalty of any
        # size now needs alone.
        charge._retail_confirm()
        self.charge_id = charge

    def action_refuse(self):
        if not self._is_hr():
            raise UserError(_("A violation is refused by HR."))
        # Refusing takes the penalty off the pay, so nobody refuses their own (refuse_own_pay).
        refuse_own_pay(self.env, self.employee_id,
                       _("This violation is against you; another HR officer decides it."))
        for record in self:
            if not (record.refusal_reason or '').strip():
                raise UserError(_("Write the reason for refusing before refusing."))
            if record.state == 'approved' and record.charge_id.state == 'posted':
                raise UserError(_(
                    "The deduction for this violation has already been paid out in a payslip, so "
                    "it cannot be refused now."))
            if record.charge_id and record.charge_id.state != 'posted':
                record.charge_id.refusal_reason = record.refusal_reason
                record.charge_id.action_refuse()
            record.state = 'refused'
        return True

    def action_reset_to_draft(self):
        for record in self:
            if record.state == 'approved':
                raise UserError(_("An approved violation is refused, not reopened."))
            if record.state == 'refused' and not (self.env.su or self._is_hr()):
                raise UserError(_("Only HR reopens a violation it refused."))
            # Otherwise what is being approved could change under the approver.
            if record.gm_state == 'pending':
                raise UserError(_("This violation is waiting for approval; it can be changed once "
                                  "it is decided."))
            record.state = 'draft'
        return True

    @api.constrains('hr_days')
    def _check_hr_days(self):
        for record in self:
            if record.hr_days < 0:
                raise ValidationError(_("Days cannot be negative."))

    # ------------------------------------------------------------------ continuous absence

    @api.model
    def _streak_start(self, employee, start, excused):
        """The first day of the run of absences that `start` belongs to, looking back past the
        cron's 30-day window.

        The window alone moved a long run's start forward a day at a time, and once it passed the
        date of the warning already raised for that run, the duplicate check stopped finding it:
        the same absence was warned of, and penalised, again every few days.
        """
        earlier = self.env['retail.attendance.day'].sudo().search([
            ('employee_id', '=', employee.id), ('date', '<', start)], order='date desc')
        for day in earlier:
            if day.state == 'absent' and day.date not in excused:
                start = day.date
            elif day.state not in RUN_NEUTRAL:
                break
        return start

    _ABSENCE_THRESHOLDS = {'absence_5_days': 5, 'absence_10_days': 10}

    @api.model
    def _retail_withdraw_unfounded_absence_warnings(self, employees=None):
        """Refuse the system's own continuous-absence warnings, still undecided, whose run of
        absences is no longer there: the days were
        classified as an errand or a permission, a scan arrived, the roster was corrected. They
        stayed waiting for HR over days that were no absence any more, and an undecided one holds
        its whole branch out of the payroll run."""
        domain = [('system_generated', '=', True), ('state', 'in', ('draft', 'to_approve')),
                  ('violation_type', 'in', list(self._ABSENCE_THRESHOLDS)),
                  ('gm_state', '!=', 'pending')]
        if employees is not None:
            if not employees:
                return self.browse()
            domain.append(('employee_id', 'in', employees.ids))
        warnings = self.sudo().search(domain)
        if not warnings:
            return warnings
        Day = self.env['retail.attendance.day'].sudo()
        excused_by = self.env['retail.absence.streak']._retail_excused(
            warnings.employee_id)
        withdrawn = self.browse()
        for warning in warnings:
            threshold = self._ABSENCE_THRESHOLDS[warning.violation_type]
            days = Day.search([('employee_id', '=', warning.employee_id.id),
                               ('date', '>=', warning.date - timedelta(days=threshold * 7)),
                               ('date', '<=', warning.date)], order='date')
            runs = absence_runs(days, excused_by.get(warning.employee_id.id, set()))
            if any(warning.date in run and run.index(warning.date) + 1 >= threshold
                   for _first, _last, run in runs):
                continue
            withdrawn |= warning
        for warning in withdrawn:
            warning.write({
                'state': 'refused',
                'refusal_reason': _("The absences behind this warning are no longer absences "
                                    "without an accepted excuse.")})
            warning.activity_unlink(['mail.mail_activity_data_todo'])
        return withdrawn

    @api.model
    def _cron_continuous_absence(self):
        """Clause 26: five days in a row absent without an accepted excuse is the first dismissal
        warning, ten is the second one and dismissal. The system raises the warning; dismissing
        somebody stays a person's decision, so HR is given the task, not the outcome."""
        self._retail_withdraw_unfounded_absence_warnings()
        Day = self.env['retail.attendance.day'].sudo()
        today = fields.Date.context_today(self)
        since = today - timedelta(days=30)
        days = Day.search([('date', '>=', since), ('date', '<', today)], order='employee_id, date')
        by_employee = {}
        for day in days:
            by_employee.setdefault(day.employee_id, []).append(day)
        hr_manager = self.env.ref('hr.group_hr_manager').sudo().user_ids.filtered(
            lambda u: u.active and not u._is_system())[:1]
        Streak = self.env['retail.absence.streak']
        excused_by = Streak._retail_excused(self.env['hr.employee'].browse(
            [employee.id for employee in by_employee]))
        for employee, rows in by_employee.items():
            excused = excused_by.get(employee.id, set())
            # The same runs the HR task counts (absence_runs, ar_leave).
            for start, _last, run in absence_runs(rows, excused):
                for threshold, kind in ((5, 'absence_5_days'), (10, 'absence_10_days')):
                    if len(run) < threshold:
                        continue
                    day_date = run[threshold - 1]
                    if not self.sudo().search_count([
                            ('employee_id', '=', employee.id), ('violation_type', '=', kind),
                            ('date', '>=', self._streak_start(employee, start, excused))]):
                        record = self.sudo().create({
                            'employee_id': employee.id, 'date': day_date,
                            'violation_type': kind, 'system_generated': True,
                            'state': 'to_approve',
                            'description': _(
                                "Absent %(n)s days in a row from %(start)s to %(end)s with no "
                                "accepted excuse on record.", n=threshold, start=start,
                                end=day_date),
                        })
                        if hr_manager:
                            record.activity_schedule(
                                'mail.mail_activity_data_todo', user_id=hr_manager.id,
                                summary=_("Dismissal warning due (clause 26)"),
                                note=record.description)
        return True


class HrEmployeeDepartureViolations(models.Model):
    _inherit = 'hr.employee'

    def _retail_leave_attendance(self):
        """The continuous-absence warnings the system raised over days after the last one go with
        those days. The days are removed on departure; a warning left waiting for HR would still
        put a deduction for them on the leaver's final payslip once approved. Only the system's
        own, still undecided: a violation a person recorded is that person's to refuse."""
        result = super()._retail_leave_attendance()
        Violation = self.env['retail.violation'].sudo()
        for employee in self.sudo().with_context(active_test=False):
            last = employee.departure_date
            if not last:
                continue
            stale = Violation.search([
                ('employee_id', '=', employee.id), ('system_generated', '=', True),
                ('state', 'in', ('draft', 'to_approve')), ('date', '>', last)])
            for violation in stale:
                violation.write({
                    'state': 'refused',
                    'gm_state': 'refused' if violation.gm_state == 'pending' else violation.gm_state,
                    'refusal_reason': _("Left on %(date)s, before these absences.", date=last)})
                violation.activity_unlink(['mail.mail_activity_data_todo'])
        return result
