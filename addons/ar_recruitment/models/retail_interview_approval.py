"""HR approves an application before it gets an interview.

An application from the website books nothing. HR reviews it and presses «Approve for the
interview»: the next free slot of the job's interview hours is booked by itself, the application
moves to the HR interview stage, and the chatter says who approved it and for when. HR may choose
another free slot from the next interview days instead, under the same lock and the same
one-booking-per-national-ID rule as the booking itself. Then HR sends the date on WhatsApp: the
system opens WhatsApp with the message ready and HR presses send.

A job with no interview hours, or none free within the look-ahead, leaves the date empty and HR
sets it by hand. A date HR sets by hand approves the application too.
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from babel.dates import format_date

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import babel_locale_parse

from odoo.addons.ar_recruitment.models.retail_applicant_stages import HR_INTERVIEW_STAGE
from odoo.addons.ar_recruitment.models.retail_interview_routing import HrApplicantInterviews
from odoo.addons.ar_recruitment.models.retail_interview_slots import CAIRO, LOOK_AHEAD_DAYS

UTC = ZoneInfo('UTC')
RECRUITERS = 'hr_recruitment.group_hr_recruitment_user'
# How many interview days the form offers to choose a slot from.
SLOT_BOARD_DAYS = 3


def _clock(moment):
    """A naive UTC datetime as the slot's time in Cairo on a twelve-hour clock: "12:15", "1:00"."""
    local = moment.replace(tzinfo=UTC).astimezone(CAIRO)
    return '%d:%02d' % (local.hour % 12 or 12, local.minute)


class HrApplicantInterviewApproval(models.Model):
    _inherit = 'hr.applicant'
    # Approval is the button's to record, never an edit of the form.
    _retail_guarded_fields = HrApplicantInterviews._retail_guarded_fields + (
        'retail_interview_approved', 'retail_interview_approved_by',
        'retail_interview_approved_on')

    retail_interview_approved = fields.Boolean(
        string="Approved for the interview", readonly=True, copy=False, tracking=True,
        help="HR reviewed the application and approved it for the HR interview.")
    retail_interview_approved_by = fields.Many2one(
        'res.users', string="Approved by", readonly=True, copy=False)
    retail_interview_approved_on = fields.Datetime(
        string="Approved on", readonly=True, copy=False)
    retail_approval_state = fields.Selection(
        [('waiting', "Waiting for HR approval"), ('approved', "Approved, no date yet"),
         ('booked', "Approved, has a date")],
        string="HR approval", compute='_compute_retail_approval_state')
    retail_interview_slots = fields.Json(
        string="Interview slots", compute='_compute_retail_interview_slots')

    def write(self, vals):
        """A date HR sets by hand approves the application as well: HR is the one who sets it."""
        waiting = self.filtered(lambda a: not a.retail_interview_approved)             if vals.get('retail_interview_at') else self.browse()
        result = super().write(vals)
        if waiting:
            waiting.sudo().write({
                'retail_interview_approved': True,
                'retail_interview_approved_by': self.env.uid,
                'retail_interview_approved_on': fields.Datetime.now(),
            })
        return result

    @api.depends('retail_interview_approved', 'retail_interview_at')
    def _compute_retail_approval_state(self):
        # A date HR set by hand, or one booked before approval existed, is an approval too.
        for applicant in self:
            applicant.retail_approval_state = (
                'booked' if applicant.retail_interview_at
                else 'approved' if applicant.retail_interview_approved else 'waiting')

    # ------------------------------------------------------------------ labels

    def _retail_when(self, moment):
        """(weekday, day/month, time) of a naive UTC datetime in Cairo, in the user's language:
        ("السبت", "24/10", "12:15 م")."""
        local = moment.replace(tzinfo=UTC).astimezone(CAIRO)
        lang = self.env.lang or 'en_US'
        arabic = lang.startswith('ar')
        weekday = format_date(local.date(), 'EEEE', locale=babel_locale_parse(lang))
        suffix = ('ص' if local.hour < 12 else 'م') if arabic else ('AM' if local.hour < 12 else 'PM')
        return (weekday, local.strftime('%d/%m'),
                '%d:%02d %s' % (local.hour % 12 or 12, local.minute, suffix))

    def _retail_when_label(self):
        self.ensure_one()
        weekday, day, hour = self._retail_when(self.retail_interview_at)
        return '%s %s %s' % (weekday, day, hour)

    # ------------------------------------------------------------------ the slots to choose from

    @api.depends('retail_interview_at', 'retail_interview_approved', 'job_id', 'active')
    def _compute_retail_interview_slots(self):
        for applicant in self:
            applicant.retail_interview_slots = applicant._retail_slot_board()

    def _retail_slot_board(self):
        """What the Interview tab draws: the date booked, and the slots of the next interview days,
        those another applicant holds marked taken."""
        self.ensure_one()
        lang = self.env.lang or 'en_US'
        chosen = self.retail_interview_at
        board = {
            'approved': self.retail_approval_state != 'waiting',
            'can_choose': bool(self.active and self.retail_approval_state != 'waiting'
                               and self.env.user.has_group(RECRUITERS)),
            'minutes': self.job_id.sudo().retail_interview_minutes or 0,
            'chosen': False,
            'days': [],
        }
        if chosen:
            local = chosen.replace(tzinfo=UTC).astimezone(CAIRO)
            weekday, _day, hour = self._retail_when(chosen)
            board['chosen'] = {
                'month': format_date(local.date(), 'MMMM', locale=babel_locale_parse(lang)),
                'day': local.day, 'weekday': weekday, 'hour': hour,
            }
        job = self.job_id.sudo()
        if not job.retail_auto_interview or not job.retail_interview_day_ids:
            return board
        today = datetime.now(CAIRO).date()
        days = []
        for offset in range(1, LOOK_AHEAD_DAYS + 1):
            day = today + timedelta(days=offset)
            slots = job._retail_interview_slots(day)
            if slots:
                days.append((day, slots))
            if len(days) == SLOT_BOARD_DAYS:
                break
        if not days:
            return board
        taken = self._retail_taken_slots(days[0][0], days[-1][0])
        for day, slots in days:
            weekday, label, _hour = self._retail_when(slots[0])
            board['days'].append({
                'label': '%s %s' % (weekday, label),
                'slots': [{
                    'value': fields.Datetime.to_string(moment),
                    'label': _clock(moment),
                    'taken': not self._retail_slot_free(
                        moment, job.retail_interview_minutes, taken),
                    'chosen': moment == chosen,
                } for moment in slots],
            })
        return board

    # ------------------------------------------------------------------ the buttons

    def _retail_check_recruiter(self):
        if not self.env.user.has_group(RECRUITERS):
            raise UserError(_("Only HR approves an applicant for the interview and sets its date."))

    def action_retail_approve_interview(self):
        """HR approved the application: the next free slot is booked, and it moves on to the HR
        interview."""
        self._retail_check_recruiter()
        for applicant in self:
            if not applicant.active:
                raise UserError(_("%(name)s is refused or archived: restore the application first.",
                                  name=applicant.partner_name or applicant.display_name))
        applicants = self.filtered(lambda a: a.retail_approval_state == 'waiting')
        applicants.sudo().write({
            'retail_interview_approved': True,
            'retail_interview_approved_by': self.env.uid,
            'retail_interview_approved_on': fields.Datetime.now(),
        })
        applicants.filtered(lambda a: a.job_id.retail_auto_interview)._retail_book_interview()
        applicants._retail_move_to(HR_INTERVIEW_STAGE)
        for applicant in applicants:
            if applicant.retail_interview_at:
                body = _("Approved for the interview · Date %(when)s",
                         when=applicant._retail_when_label())
            else:
                body = _("Approved for the interview · No free slot: set the date by hand.")
            applicant.message_post(body=body)
        unbooked = applicants.filtered(lambda a: not a.retail_interview_at)
        if not unbooked:
            return True
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {
                'type': 'warning', 'sticky': True,
                'title': _("No interview date yet"),
                'message': _("The job has no interview hours, or none free in the next %(days)s "
                             "days. Set the date of the interview by hand in the Interviews tab.",
                             days=LOOK_AHEAD_DAYS),
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }

    def action_retail_choose_slot(self, slot):
        """HR chose another free slot for an approved applicant."""
        self.ensure_one()
        self._retail_check_recruiter()
        if not self.active or self.retail_approval_state == 'waiting':
            raise UserError(_("Approve the application for the interview first."))
        moment = fields.Datetime.to_datetime(slot) if isinstance(slot, str) else None
        if not moment or moment <= fields.Datetime.now():
            raise UserError(_("Choose one of the interview times still to come."))
        job = self.job_id.sudo()
        day = moment.replace(tzinfo=UTC).astimezone(CAIRO).date()
        if not job.retail_auto_interview or moment not in job._retail_interview_slots(day):
            raise UserError(_("That time is not one of the job's interview hours."))
        self._retail_lock_slots()
        if not self._retail_slot_free(moment, job.retail_interview_minutes,
                                          self._retail_taken_slots(day, day)):
            raise UserError(_("Another applicant already holds %(when)s. Choose a free time.",
                              when='%s %s %s' % self._retail_when(moment)))
        twin = self._retail_booked_twin()
        if twin:
            raise UserError(_("The same national ID already holds an interview for this job, on "
                              "application GH-%(number)s.", number=twin.id))
        self.retail_interview_at = moment
        return True

    def action_retail_open_applicant(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'res_model': 'hr.applicant', 'res_id': self.id,
            'view_mode': 'form', 'views': [(False, 'form')],
        }
