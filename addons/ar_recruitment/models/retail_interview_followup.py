"""After the application: HR reminded of the interview, and the candidate able to see where their
application stands without calling.

THE REMINDER
An hour before an interview HR set, the recruiter on the application -- or, with none, every HR
officer -- gets a chat message with the name, the job and the hour. Once per interview hour: a
new hour set later earns a new reminder.

THE STATUS PAGE
/jobs/status asks for the national ID the candidate applied with and the last four digits of the
mobile they gave. Both must match: a national ID is printed on a card shown
everywhere, so on its own it let anybody holding somebody else's see where they had applied. Each
application shows for the mobile given on it only. What
it shows is the candidate's own step, in their own words, and the interview's day, hour and
address once HR has set them -- nothing an employee wrote.
"""
import logging
import re
from datetime import timedelta
from zoneinfo import ZoneInfo

from odoo import _, api, fields, models

from odoo.addons.ar_recruitment.models.retail_interview_invitation import (
    CAIRO, HR_PHONE, WEEKDAYS)
from odoo.addons.ar_recruitment.models.hr_applicant import western_digits

_logger = logging.getLogger(__name__)

REMIND_AHEAD = timedelta(minutes=75)

# The candidate's steps, in the order the status page draws them.
STEPS = [('received', "استلمنا طلبك"), ('hr', "مقابلة الموارد البشرية"),
         ('decider', 'المقابلة الثانية'), ('accepted', "القبول")]


# How much of the mobile the status page asks for, besides the national ID.
MOBILE_END_DIGITS = 4


def _all_digits(value):
    return re.sub(r'[^0-9]', '', western_digits(value or ''))


class HrApplicantFollowup(models.Model):
    _inherit = 'hr.applicant'

    retail_interview_reminded = fields.Boolean(copy=False, readonly=True)

    def write(self, vals):
        if 'retail_interview_at' in vals:
            vals = dict(vals, retail_interview_reminded=False)
        return super().write(vals)

    # ------------------------------------------------------------------ the reminder

    @api.model
    def _cron_retail_interview_reminders(self):
        now = fields.Datetime.now()
        due = self.sudo().search([
            ('active', '=', True), ('retail_interview_reminded', '=', False),
            ('retail_interview_at', '>', now),
            ('retail_interview_at', '<=', now + REMIND_AHEAD)])
        Board = self.env['retail.task.board'].sudo()
        for applicant in due:
            # One applicant's failure is logged and skipped: it stopped the whole run, which came
            # back every quarter of an hour to the same failure.
            try:
                with self.env.cr.savepoint():
                    applicant._retail_remind_interview(Board)
            except Exception:  # noqa: BLE001
                _logger.exception("retail: interview reminder failed for applicant %s",
                                  applicant.id)
        return len(due)

    def _retail_remind_interview(self, Board):
        for applicant in self:
            users = applicant.user_id.filtered('active') or Board._retail_hr_officers()
            moment = applicant.retail_interview_at.replace(
                tzinfo=ZoneInfo('UTC')).astimezone(CAIRO)
            for user in users:
                env = Board.with_user(user).with_context(lang=user.lang or 'ar_001').env
                body = env._("Interview at %(hour)s: %(name)s, for %(job)s.",
                             hour=moment.strftime('%H:%M'),
                             name=applicant.partner_name or applicant.display_name,
                             job=applicant.job_id.name or '')
                Board._retail_chat(user, body, push={
                    'title': env._("Retail Chain · An interview within the hour"),
                    'body': body, 'action': 'ar_recruitment.action_interview_calendar'})
            applicant.retail_interview_reminded = True

    # ------------------------------------------------------------------ the status page

    @api.model
    def _retail_public_statuses(self, national_id, mobile_end):
        """The applications made with this national ID whose own mobile ends in the four digits
        typed, newest first, for the status page. A wrong ID and a wrong mobile give the same nothing, and nginx
        limits how fast the page answers.

        Each application answers for its own mobile only. One match used to
        open every application under the ID, so that somebody who changed their number still saw
        both; but anybody may apply with somebody else's national ID and their own mobile, and
        that one planted application then opened all of the victim's. Somebody who changed their
        number sees each application with the mobile given on it."""
        typed = _all_digits(national_id)
        end = _all_digits(mobile_end)
        if len(typed) != 14 or len(end) != MOBILE_END_DIGITS:
            return []
        candidates = self.sudo().with_context(active_test=False).search(
            [('id_card_number', '=', typed)], order='create_date desc, id desc')
        matching = candidates.filtered(lambda a: a._retail_has_mobile_ending(end))
        return [applicant._retail_public_card() for applicant in matching]

    def _retail_has_mobile_ending(self, end):
        self.ensure_one()
        numbers = (self.mobile_1, self.mobile_2, self.whatsapp_number, self.partner_phone)
        return any(len(_all_digits(n)) > len(end) and _all_digits(n).endswith(end)
                   for n in numbers if n)

    def _retail_public_card(self):
        """One application as the status page draws it."""
        self.ensure_one()
        applicant = self
        if applicant.application_status == 'hired' or applicant.date_closed:
            step, message = 'accepted', 'أهلًا بك في نخيل ماركت. ستتواصل معك الموارد البشرية بخصوص أول يوم.'
        elif not applicant.active:
            step, message = None, ('شكرًا لاهتمامك بالعمل معنا. للأسف لن نتمكن من استكمال طلبك في المرة '
                                   'الحالية، وبياناتك لدينا إذا ظهرت فرصة مناسبة.')
        elif applicant.retail_interview_stage == 'accepted':
            step, message = 'accepted', 'تهانينا، قُبلت. ستتواصل معك الموارد البشرية بشأن خطوات التعيين.'
        elif applicant.retail_interview_stage == 'decider':
            step, message = 'decider', ('اجتزت مقابلة الموارد البشرية، وطلبك الآن لدى صاحب القرار '
                                        'للمقابلة الثانية. سنتواصل معك بالموعد.')
        elif applicant.retail_interview_at:
            step, message = 'hr', 'أحضر معك البطاقة ورقم الطلب.'
        else:
            # HR reviews every application before it is given a date.
            step, message = 'received', (
                'الموارد البشرية تراجع طلبك. ادخل هنا في أي وقت لتعرف إلى أين وصل: إذا قُبلت ستجد '
                'موعد المقابلة والعنوان هنا، وسيصلك أيضًا على واتساب.')

        interview = None
        if step == 'hr' and applicant.retail_interview_at:
            moment = applicant.retail_interview_at.replace(
                tzinfo=ZoneInfo('UTC')).astimezone(CAIRO)
            hour = moment.hour % 12 or 12
            interview = {
                'day': "%s %s" % (WEEKDAYS[moment.weekday()], moment.strftime('%d/%m/%Y')),
                'hour': "%d:%02d %s" % (hour, moment.minute, 'ص' if moment.hour < 12 else 'م'),
                'address': self.env['website']._retail_head_office_address(),
                'location': self.env['website']._retail_head_office_location(),
            }
        # The word beside the job: under review until HR gives a date, then the interview.
        pill = {'received': ('wait', 'تُراجَع'), 'hr': ('ok', "مقابلة")}.get(step)
        reached = [key for key, _label in STEPS]
        done_until = reached.index(step) if step in reached else -1
        return {
            'reference': 'GH-%d' % applicant.id,
            'applied_on': applicant.create_date.strftime('%d/%m/%Y') if applicant.create_date else '',
            'name': (applicant.partner_name or '').split(' ')[0],
            'job': applicant.job_id.sudo().name or '',
            'message': message,
            'closed': step is None,
            'steps': [{'label': label, 'state': 'done' if index < done_until else
                       'current' if index == done_until else 'todo'}
                      for index, (_key, label) in enumerate(STEPS)],
            'interview': interview,
            'pill': pill and {'kind': pill[0], 'label': pill[1]},
            'phone': HR_PHONE,
        }
