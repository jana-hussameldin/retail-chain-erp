"""The HR interview booked by the system.

HR sets once, on the job, when it interviews: the days, the hours and how long one interview takes
(Saturday to Thursday, 12 to 3, a quarter of an hour, unless HR changes it). The days are chosen
one by one and the hours read 1 and 2 in the afternoon, not 13 and 14.

An application from the website books nothing: HR reviews it first. Approving
it for the interview gives it the next free slot from the next day on
(retail_interview_approval.py), and HR may choose another free one. The applicant is told as
before: the invitation HR sends on WhatsApp and the «تابع طلبك» page. A job HR turned this off
for works by hand: HR sets each interview.

Free means no other applicant's interview, for any job, runs into it: HR interviews one person at
a time. It was "nobody starts at that very minute", and a job of half-hour interviews at 12:00
left 12:15 free for a quarter-hour job. Each interview lasts its own job's
minutes.

Two bookings landing together take turns on one shared row, which the second can only update
once the first has finished. A transaction lock queued them as well, but each kept the view of
the database it had started with, so the second still did not see the slot the first had just
booked and took it too. Updating the row the first one changed fails the
second with a serialization error instead, and Odoo runs the second request again, on a fresh
view, where the slot is taken.

One national ID holds one booking per job: another application to that job while the booked one is
still open gets no slot of its own, so repeated submissions cannot fill HR's hours.
"""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

CAIRO = ZoneInfo('Africa/Cairo')
UTC = ZoneInfo('UTC')
WEEKDAY_SELECTION = [('0', "Monday"), ('1', "Tuesday"), ('2', "Wednesday"), ('3', "Thursday"),
                     ('4', "Friday"), ('5', "Saturday"), ('6', "Sunday")]
# How far ahead a slot is looked for: past this the hours are full, and HR sets the day by hand.
LOOK_AHEAD_DAYS = 30
# The row every booking updates, so that two of them take turns (see the module docstring). A
# system parameter only because the table is there already: nothing reads its value.
BOOKING_TURN_KEY = 'ar_recruitment.interview_booking_turns'
# How long an interview lasts when its job says nothing.
DEFAULT_INTERVIEW_MINUTES = 15


def time_choices(env, quarters=range(0, 24 * 4 + 1)):
    """[(value, label)] every quarter of an hour, on a twelve-hour clock: "1:00 م", not "13:00".
    The value is "13:00", which the float fields read back."""
    arabic = (env.lang or '').startswith('ar')
    choices = []
    for quarter in quarters:
        hour, minute = divmod(quarter * 15, 60)
        morning = hour < 12 or hour == 24
        twelve = hour % 12 or 12
        suffix = ('ص' if morning else 'م') if arabic else ('AM' if morning else 'PM')
        choices.append(('%d:%02d' % (hour, minute), '%d:%02d %s' % (twelve, minute, suffix)))
    return choices


def to_choice(value):
    minutes = round((value or 0.0) * 60 / 15) * 15
    return '%d:%02d' % divmod(minutes, 60)


def from_choice(choice):
    hour, minute = (int(part) for part in choice.split(':'))
    return hour + minute / 60.0


class RetailWeekday(models.Model):
    """The seven days, for choosing several of them (the interview days); Saturday first, as
    the week runs here."""
    _name = 'retail.weekday'
    _description = "Day of the Week"
    _order = 'sequence'

    name = fields.Char(required=True, translate=True)
    code = fields.Selection(WEEKDAY_SELECTION, required=True)
    sequence = fields.Integer()


class HrJobInterviewSlots(models.Model):
    _inherit = 'hr.job'

    retail_auto_interview = fields.Boolean(
        string="Book the HR interview automatically", default=True,
        help="Every applicant HR approves for the interview is given the next free interview "
             "slot in the hours below. Off: HR sets each interview by hand.")
    retail_interview_from = fields.Float(string="Interviews from", default=12.0)
    retail_interview_to = fields.Float(string="Interviews until", default=15.0)
    retail_interview_minutes = fields.Integer(string="Minutes per interview", default=15)
    # The days HR interviews, chosen one by one. It was one day off a week.
    retail_interview_day_ids = fields.Many2many(
        'retail.weekday', 'hr_job_retail_interview_day_rel', 'job_id', 'day_id',
        string="Interview days", default=lambda self: self._retail_default_interview_days())
    # The hours on a twelve-hour clock, written back to the two figures the booking reads.
    retail_interview_from_time = fields.Selection(
        selection='_retail_time_choices', string="Interviews from",
        compute='_compute_retail_interview_times', inverse='_inverse_retail_interview_times')
    retail_interview_to_time = fields.Selection(
        selection='_retail_time_choices', string="Interviews until",
        compute='_compute_retail_interview_times', inverse='_inverse_retail_interview_times')

    @api.model
    def _retail_default_interview_days(self):
        return self.env['retail.weekday'].search([('code', '!=', '4')])

    @api.model
    def _retail_time_choices(self):
        return time_choices(self.env)

    @api.depends('retail_interview_from', 'retail_interview_to')
    def _compute_retail_interview_times(self):
        for job in self:
            job.retail_interview_from_time = to_choice(job.retail_interview_from)
            job.retail_interview_to_time = to_choice(job.retail_interview_to)

    def _inverse_retail_interview_times(self):
        for job in self:
            values = {}
            if job.retail_interview_from_time:
                values['retail_interview_from'] = from_choice(job.retail_interview_from_time)
            if job.retail_interview_to_time:
                values['retail_interview_to'] = from_choice(job.retail_interview_to_time)
            if values:
                job.write(values)

    @api.constrains('retail_interview_from', 'retail_interview_to',
                    'retail_interview_minutes')
    def _check_retail_interview_hours(self):
        for job in self:
            if job.retail_interview_minutes < 5:
                raise ValidationError(_("An interview takes at least 5 minutes."))
            if not 0 <= job.retail_interview_from < job.retail_interview_to <= 24:
                raise ValidationError(_("The interviews must end after they start, within the day."))

    def _retail_interview_slots(self, day):
        """The interview times on `day` (a date), as naive UTC datetimes, earliest first."""
        self.ensure_one()
        if str(day.weekday()) not in self.retail_interview_day_ids.mapped('code'):
            return []
        start = datetime.combine(day, time(), tzinfo=CAIRO)
        step = self.retail_interview_minutes
        slots = []
        minute = round(self.retail_interview_from * 60)
        while minute + step <= round(self.retail_interview_to * 60):
            moment = start + timedelta(minutes=minute)
            slots.append(moment.astimezone(UTC).replace(tzinfo=None))
            minute += step
        return slots


class HrApplicantInterviewSlots(models.Model):
    _inherit = 'hr.applicant'

    def _retail_lock_slots(self):
        """Wait for any other transaction booking a slot, and give up if it booked one this
        transaction cannot see: the next free one is then really free.

        An advisory lock only made them wait: under Odoo's REPEATABLE READ the second still read
        the database as it was before the first booked. Updating one shared
        row waits the same way, and PostgreSQL refuses the update with a serialization error
        when the row was changed by a transaction that finished after this one began. Odoo
        retries the request on that error, and the retry sees the first booking."""
        self.env.cr.execute("""
            INSERT INTO ir_config_parameter (key, value, create_uid, create_date, write_uid,
                                             write_date)
            VALUES (%(key)s, '1', %(uid)s, now() at time zone 'UTC', %(uid)s,
                    now() at time zone 'UTC')
            ON CONFLICT (key) DO UPDATE
               SET write_uid = EXCLUDED.write_uid, write_date = EXCLUDED.write_date
        """, {'key': BOOKING_TURN_KEY, 'uid': self.env.uid})

    def _retail_booked_twin(self):
        """Another open application to the same job, with the same national ID, that already holds
        an interview."""
        self.ensure_one()
        Applicant = self.sudo().with_context(active_test=False)
        if not self.id_card_number:
            return Applicant.browse()
        return Applicant.search([
            ('id', '!=', self._origin.id or 0), ('job_id', '=', self.job_id.id),
            ('id_card_number', '=', self.id_card_number),
            ('retail_interview_at', '!=', False),
            ('active', '=', True), ('date_closed', '=', False)], limit=1)

    def _retail_taken_slots(self, first, last):
        """The interviews held between the days `first` and `last` by any open application other
        than these, as (start, end) pairs: each lasts its own job's minutes."""
        Applicant = self.sudo().with_context(active_test=False)
        return [
            (applicant.retail_interview_at, applicant.retail_interview_at + timedelta(
                minutes=applicant.job_id.retail_interview_minutes or DEFAULT_INTERVIEW_MINUTES))
            for applicant in Applicant.search([
                ('id', 'not in', self._origin.ids),
                ('retail_interview_at', '>=',
                 datetime.combine(first, time()) - timedelta(days=1)),
                ('retail_interview_at', '<=',
                 datetime.combine(last, time()) + timedelta(days=1)),
                ('active', '=', True),
            ])
        ]

    @api.model
    def _retail_slot_free(self, moment, minutes, taken):
        """Whether an interview of `minutes` from `moment` runs into none of the `taken` ones."""
        end = moment + timedelta(minutes=minutes or DEFAULT_INTERVIEW_MINUTES)
        return all(not (moment < taken_end and taken_start < end)
                   for taken_start, taken_end in taken)

    def _retail_book_interview(self):
        """Give each applicant the next free slot of their job, from tomorrow on."""
        if not self:
            return
        self._retail_lock_slots()
        today = datetime.now(CAIRO).date()
        for applicant in self:
            if applicant._retail_booked_twin():
                continue
            job = applicant.job_id.sudo()
            first, last = today + timedelta(days=1), today + timedelta(days=LOOK_AHEAD_DAYS)
            taken = applicant._retail_taken_slots(first, last)
            slot = next((moment for offset in range(1, LOOK_AHEAD_DAYS + 1)
                         for moment in job._retail_interview_slots(today + timedelta(days=offset))
                         if self._retail_slot_free(
                             moment, job.retail_interview_minutes, taken)), None)
            if slot:
                applicant.sudo().retail_interview_at = slot
