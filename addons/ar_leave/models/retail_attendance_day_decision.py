"""HR's decision on the attendance day (ar_attendance, retail_attendance_day_decision.py), for
the choices that are leave, and the absence review it settles.

  * absent with permission one day from pay, without the penalty; a day that
                             should come from the balance is decided as annual leave
  * casual leave one day from the annual leave balance when there is one, else one day
                             from pay without the penalty, at most seven a leave year
  * annual leave a Time Off request of its type, approved by HR: the balance or nothing
  * sick leave a sick leave, approved by HR, the medical certificate attached when HR
                             has it and never waited for; paid as sick leave is
  * official holiday day off a «بدل إجازة رسمية» request, from the official holiday balance
  * compensatory rest day a «بدل راحة» request, from the rest days worked and given back so

The two absences are kept on the day's absence review, approved as HR decided -- the record a
branch's excused absence leaves, which the balance, the casual-day count and the runs of absences
read. The others are real Time Off requests of their own type, so their balance, the sick pay
and every leave screen count them as any other. A request is counted in the working calendar's
days, and the branches' calendars have Friday off while their people are rostered on it: one made
by a decision counts its one day whatever the calendar says (_get_durations below).

What the decision recorded is taken back with it: the review reopened, to be classified again if
the day is still an absence, the request cancelled.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError

# The review's classification for each decision that settles one.
REVIEW_CLASSIFICATION = {'unexcused': 'unexcused', 'excused': 'permission',
                         'casual': 'casual', 'mission': 'mission'}
# The absences whose day is kept on its review, made when the day has none.
FROM_THE_BALANCE = ('excused', 'casual')
# The leaves recorded as a Time Off request of their type.
LEAVE_TYPES = {'annual': 'ar_leave.leave_type_annual',
               'sick': 'ar_leave.leave_type_sick',
               'holiday': 'ar_leave.leave_type_holiday_compensation',
               'rest_compensation': 'ar_leave.leave_type_rest_compensation'}
LEAVE_DECISIONS = [('excused', "Absent with permission"),
                   ('unexcused',),
                   ('annual', "Annual leave"),
                   ('sick', "Sick leave"),
                   ('casual', "Casual leave"),
                   ('holiday', "Day off for an official holiday"),
                   ('rest_compensation', "Compensatory rest day"),
                   ('rest',)]
LEAVE_DECISIONS_ONDELETE = {key: 'set null' for key, *_label in LEAVE_DECISIONS if _label}
# The dialog's choice is required, and a dialog is thrown away anyway.
WIZARD_ONDELETE = {key: 'cascade' for key in LEAVE_DECISIONS_ONDELETE}
# Writing these on a request a decision made would move the day away from the decision.
DECIDED_LEAVE_FIELDS = {'state', 'employee_id', 'holiday_status_id', 'request_date_from',
                        'request_date_to', 'date_from', 'date_to'}


class RetailAttendanceDayLeaveDecision(models.Model):
    _inherit = 'retail.attendance.day'

    hr_decision = fields.Selection(selection_add=LEAVE_DECISIONS,
                                   ondelete=LEAVE_DECISIONS_ONDELETE)

    def _retail_decision_review(self):
        """The absence review this day's decision settled."""
        self.ensure_one()
        return self.sudo().absence_review_id.filtered('by_day_decision')[:1]

    def _retail_hr_decision_outcome(self):
        if self.hr_decision in FROM_THE_BALANCE:
            if self._retail_decision_review().outcome == 'balance':
                return {'state': 'leave'}
            return {'state': 'absent', 'deduction_days': 1.0}
        if self.hr_decision in LEAVE_TYPES:
            return {'state': 'leave'}
        return super()._retail_hr_decision_outcome()

    def _retail_hr_decision_sentence(self, name):
        kind = self._retail_hr_decision_label()
        if self.hr_decision in LEAVE_TYPES:
            return _("Decided by hand by %(name)s: %(kind)s, recorded as a leave request HR "
                     "approved, nothing deducted for the day.", name=name, kind=kind)
        if self.hr_decision not in FROM_THE_BALANCE:
            return super()._retail_hr_decision_sentence(name)
        if self.hr_decision == 'excused':
            return _("Decided by hand by %(name)s: absent with permission, one day deducted, "
                     "without the penalty.", name=name)
        if self.state == 'leave':
            return _("Decided by hand by %(name)s: %(kind)s, one day taken from the annual leave "
                     "balance, nothing deducted.", name=name, kind=kind)
        return _("Decided by hand by %(name)s: %(kind)s with nothing left to take it from, so "
                 "only the day not worked is deducted (%(days)s day), without the penalty.",
                 name=name, kind=kind, days='%g' % self.deduction_days)

    def _retail_hr_decision_note(self, choice, days=0.0):
        if choice == 'sick':
            return _("A sick leave for the day, approved by HR and paid as sick leave is. Attach "
                     "the medical certificate here when HR has it.")
        employee = self.employee_id.sudo()
        if choice == 'holiday':
            left = employee._retail_holiday_available(self.date.year)
            return _("A day off from the official holiday balance (%(left)s left), nothing "
                     "deducted.", left='%g' % round(left, 2))
        if choice == 'rest_compensation':
            left = employee._retail_rest_available(self.date.year)
            return _("A day off for a weekly rest day worked (%(left)s left), nothing deducted.",
                     left='%g' % left)
        if choice == 'excused':
            return _("One day deducted, without the penalty. For a day that should come from the "
                     "annual leave balance, choose annual leave.")
        if choice not in FROM_THE_BALANCE + ('annual',):
            return super()._retail_hr_decision_note(choice, days)
        balance = employee._retail_annual_balance_on(
            self.date, exclude_review=self.sudo().absence_review_id[:1])
        left = '%g' % round(balance or 0.0, 2)
        if choice == 'annual':
            if not balance or balance < 1.0:
                return _("No day of annual leave left, so it cannot be recorded as annual "
                         "leave.")
            return _("An annual leave request for the day, approved by HR: one day from the "
                     "annual leave balance (%(left)s left).", left=left)
        covered = self.env['retail.absence.review']._retail_balance_covers(
            self.employee_id, self.date, REVIEW_CLASSIFICATION[choice],
            exclude_review=self.sudo().absence_review_id[:1])
        if covered:
            return _("One day from the annual leave balance (%(left)s left), nothing deducted.",
                     left=left)
        if choice == 'casual':
            return _("Past the seven casual days of the leave year, or no balance left: one day "
                     "deducted, without the penalty.")

    def _retail_hr_decision_record(self):
        mission = super()._retail_hr_decision_record()
        if self.hr_decision in LEAVE_TYPES:
            self._retail_hr_decision_request()
            return mission
        classification = REVIEW_CLASSIFICATION.get(self.hr_decision)
        if not classification:
            return mission
        Review = self.env['retail.absence.review'].sudo()
        review = self.sudo().absence_review_id[:1]
        if not review:
            if self.hr_decision not in FROM_THE_BALANCE:
                return mission
            review = Review.create({'day_id': self.id})
        elif not review.by_day_decision and (review.classification
                                             or review.state != 'submitted'):
            review.before_day_decision = review._retail_review_snapshot()
        review.write({'classification': classification, 'reason': self.hr_decision_reason,
                      'refusal_reason': False})
        if self.hr_decision in FROM_THE_BALANCE:
            outcome = 'balance' if review._would_use_balance() else 'salary_day'
        else:
            outcome = classification
        review.write({'state': 'approved', 'outcome': outcome, 'by_day_decision': True,
                      'decided_by': self.env.uid, 'decided_on': fields.Datetime.now(),
                      'mission_id': mission.id if self.hr_decision == 'mission' else False})
        review.message_post(body=_(
            "Decided by hand on the attendance day by %(name)s: %(decision)s.",
            name=self.env.user.name, decision=self._retail_hr_decision_label()))
        return mission

    def _retail_hr_decision_request(self):
        """The Time Off request of the decided type over this one day, made and approved at once
        in HR's name. Its own rules hold -- the annual balance and the service it needs, the
        official holiday balance -- but a sick day is never held for its certificate, attached
        when HR has it (passed in the context by the dialog)."""
        self.ensure_one()
        leave_type = self.env.ref(LEAVE_TYPES[self.hr_decision])
        Leave = self.env['hr.leave'].sudo().with_context(
            retail_day_decision=True, retail_rejudge_later=True,
            mail_activity_automation_skip=True)
        leave = Leave.create({
            'employee_id': self.employee_id.id, 'holiday_status_id': leave_type.id,
            'request_date_from': self.date, 'request_date_to': self.date,
            'name': self.hr_decision_reason, 'retail_day_decision_id': self.id})
        certificate = self.env.context.get('retail_decision_certificate')
        if certificate:
            self.env['ir.attachment'].sudo().create({
                'name': certificate[0], 'datas': certificate[1],
                'res_model': 'hr.leave', 'res_id': leave.id})
            leave.invalidate_recordset(['attachment_ids', 'supported_attachment_ids'])
        leave.action_approve(check_state=False)
        leave.message_post(body=_(
            "Recorded and approved by %(name)s with the HR decision on the attendance day: "
            "%(reason)s", name=self.env.user.name, reason=self.hr_decision_reason))
        return leave

    def _retail_hr_decision_undo(self):
        super()._retail_hr_decision_undo()
        reviews = self.env['retail.absence.review'].sudo().search(
            [('day_id', 'in', self.ids), ('by_day_decision', '=', True)])
        # One classified or decided the normal way before the decision goes back to that; the
        # rest wait to be classified again.
        restored = reviews.filtered('before_day_decision')
        for review in restored:
            review.write(dict(review._retail_review_from_snapshot(), by_day_decision=False,
                              before_day_decision=False))
            review.message_post(body=_(
                "The decision made by hand on the attendance day was taken back by %(name)s: "
                "the absence is again as it was before it.", name=self.env.user.name))
        (reviews - restored).write({
            'state': 'submitted', 'outcome': False, 'decided_by': False, 'decided_on': False,
            'mission_id': False, 'by_day_decision': False})
        for review in reviews - restored:
            review.message_post(body=_(
                "The decision made by hand on the attendance day was taken back by %(name)s: "
                "the absence waits to be classified again.", name=self.env.user.name))
        leaves = self.env['hr.leave'].sudo().search([
            ('retail_day_decision_id', 'in', self.ids),
            ('state', 'not in', ('cancel', 'refuse'))])
        if leaves:
            leaves.with_context(retail_day_decision=True, retail_rejudge_later=True,
                                mail_activity_automation_skip=True)._force_cancel(
                _("Taken back with the HR decision on the attendance day."),
                notify_responsibles=False)


class RetailAbsenceReviewBeforeDecision(models.Model):
    _inherit = 'retail.absence.review'

    _SNAPSHOT_FIELDS = ('state', 'outcome', 'classification', 'reason', 'refusal_reason',
                        'notified_day_before', 'decided_by', 'decided_on', 'mission_id')

    def _retail_review_snapshot(self):
        """The review as it stands, to be put back when the decision is taken back."""
        self.ensure_one()
        snapshot = {}
        for name in self._SNAPSHOT_FIELDS:
            value = self[name]
            if isinstance(value, models.BaseModel):
                value = value.id or False
            elif name == 'decided_on':
                value = fields.Datetime.to_string(value) if value else False
            snapshot[name] = value
        return snapshot

    def _retail_review_from_snapshot(self):
        self.ensure_one()
        values = dict(self.before_day_decision or {})
        mission = values.get('mission_id')
        if mission and not self.env['retail.attendance.mission'].sudo().browse(
                mission).exists():
            values['mission_id'] = False
        return values


class HrLeaveDayDecision(models.Model):
    _inherit = 'hr.leave'

    retail_day_decision_id = fields.Many2one(
        'retail.attendance.day', string="Recorded by the HR Decision on", readonly=True,
        copy=False, index='btree_not_null', ondelete='set null')

    def _retail_check_not_decided_on_a_day(self):
        """A request a decision on the day made moves only with that decision: approved,
        cancelled or moved here by somebody, it would leave the day saying leave over no leave.

        Odoo's own flows write as superuser and go through: a public holiday weighing the leaves
        under it again, a departure cancelling the leaves after it, a contract change -- refused,
        they failed whole, and the departure with them. The day follows them on its next build,
        and a day a departure takes out of the employment goes with its decision
        (_retail_drop_days_outside_employment). A person's own Cancel is refused below."""
        if self.env.su:
            return
        decided = self.filtered(lambda leave: leave.retail_day_decision_id.hr_decision
                                and leave.state not in ('cancel', 'refuse'))
        if decided:
            raise UserError(_(
                "%(leave)s was recorded by HR's decision on the attendance day of %(date)s. Take "
                "it back from the day itself, with «Back to the automatic calculation».",
                leave=decided[0].holiday_status_id.name,
                date=decided[0].retail_day_decision_id.date))

    def _action_user_cancel(self, reason=None):
        # The cancel dialog cancels through sudo (_force_cancel), so it is asked here, as the
        # person pressing it.
        self._retail_check_not_decided_on_a_day()
        return super()._action_user_cancel(reason)

    def _retail_check_documents(self):
        # A sick day HR decides by hand is one HR was told about, and it is recorded whether or not
        # the certificate has arrived: attached when HR has it, never waited for.
        return super(HrLeaveDayDecision, self.filtered(
            lambda leave: not leave.retail_day_decision_id))._retail_check_documents()

    def write(self, vals):
        if 'retail_day_decision_id' in vals and not self.env.su:
            raise UserError(_("A leave is tied to an attendance day by HR's decision on it only."))
        if DECIDED_LEAVE_FIELDS & set(vals):
            self._retail_check_not_decided_on_a_day()
        return super().write(vals)

    def unlink(self):
        self._retail_check_not_decided_on_a_day()
        return super().unlink()

    def _get_durations(self, check_leave_type=True, resource_calendar=None):
        """A request a decision on the day made is that one rostered day, whatever the working
        calendar says of it: the branches' calendars have Friday off while their people are
        rostered on it, and counted nothing there, the day cost no balance and hr_holidays refused
        to approve it as a day nobody works."""
        result = super()._get_durations(check_leave_type=check_leave_type,
                                        resource_calendar=resource_calendar)
        for leave in self.filtered('retail_day_decision_id'):
            days, _hours = result.get(leave.id, (0, 0))
            if not days:
                day = leave.retail_day_decision_id.sudo()
                result[leave.id] = (1.0, day.expected_hours
                                    or day.employee_id._retail_full_day_hours())
        return result

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and any(vals.get('retail_day_decision_id') for vals in vals_list):
            raise UserError(_("A leave is tied to an attendance day by HR's decision on it only."))
        return super().create(vals_list)


class RetailAttendanceDayLeaveDecisionWizard(models.TransientModel):
    _inherit = 'retail.attendance.day.decision'

    choice = fields.Selection(selection_add=LEAVE_DECISIONS, ondelete=WIZARD_ONDELETE)
    certificate = fields.Binary(string="Medical certificate", attachment=False)
    certificate_name = fields.Char(string="Certificate file name")

    def action_save(self):
        self.ensure_one()
        if self.choice == 'sick' and self.certificate:
            return super(RetailAttendanceDayLeaveDecisionWizard, self.with_context(
                retail_decision_certificate=(self.certificate_name or _("Medical certificate"),
                                                 self.certificate))).action_save()
        return super().action_save()
