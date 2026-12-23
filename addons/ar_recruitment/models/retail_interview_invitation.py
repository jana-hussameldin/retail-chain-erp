"""The invitation to the HR interview.

HR sets the day and the hour for each applicant; the system writes the message the applicant
receives: the application number they were given on the website, the day and the hour, the head
office's address as HR keeps it on the Administration department, and HR's number for questions.
HR sends it on WhatsApp in one press, or copies it.

The message is Arabic whatever language HR's own screen is in: it is read by the candidate, and the
jobs website is Arabic only.
"""
from urllib.parse import quote
from zoneinfo import ZoneInfo

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.ar_hr.models.retail_whatsapp import egyptian_whatsapp

HR_PHONE = '01000000001'
CAIRO = ZoneInfo('Africa/Cairo')
WEEKDAYS = ('الاثنين', 'الثلاثاء', 'الأربعاء', 'الخميس', 'الجمعة', 'السبت', 'الأحد')


class HrApplicantInterviewInvitation(models.Model):
    _inherit = 'hr.applicant'

    retail_interview_at = fields.Datetime(
        string="HR interview on", tracking=True,
        help="The day and hour HR set with the applicant. The invitation below is written from it.")
    retail_invitation = fields.Text(
        string="Invitation", compute='_compute_retail_invitation',
        help="What the applicant receives: the day and hour, the head office's address and HR's "
             "number.")
    retail_invitation_whatsapp = fields.Char(string="WhatsApp link",
                                                 compute='_compute_retail_invitation')
    retail_invitation_to = fields.Char(string="Sent to",
                                           compute='_compute_retail_invitation')

    @api.depends('retail_interview_at', 'partner_name', 'job_id', 'mobile_1',
                 'whatsapp_number', 'partner_phone')
    def _compute_retail_invitation(self):
        address = self.env['website']._retail_head_office_address()
        location = self.env['website']._retail_head_office_location()
        for applicant in self:
            # Whom WhatsApp opens on, as the Interview tab heads the message: "Name · number".
            applicant.retail_invitation_to = " · ".join(part for part in (
                applicant.partner_name, applicant.whatsapp_number or applicant.mobile_1
                or applicant.partner_phone) if part) or False
            if not applicant.retail_interview_at:
                applicant.retail_invitation = False
                applicant.retail_invitation_whatsapp = False
                continue
            moment = applicant.retail_interview_at.replace(
                tzinfo=ZoneInfo('UTC')).astimezone(CAIRO)
            hour = moment.hour % 12 or 12
            text = "\n".join(line for line in (
                "أهلًا %s،" % (applicant.partner_name or '').split(' ')[0] if applicant.partner_name
                else "أهلًا،",
                "بخصوص طلبك لوظيفة %s (رقم الطلب GH-%d):" % (applicant.job_id.name or '',
                                                            applicant._origin.id or 0),
                "نرجو الحضور لمقابلة الموارد البشرية يوم %s %s الساعة %d:%02d %s" % (
                    WEEKDAYS[moment.weekday()], moment.strftime('%d/%m/%Y'), hour, moment.minute,
                    'صباحًا' if moment.hour < 12 else 'مساءً'),
                "في مقر الشركة الرئيسي (الإدارة)%s" % (": " + address if address else "."),
                'الموقع: %s' % location if location else "",
                'ومعك البطاقة ورقم الطلب.',
                'يمكنك متابعة طلبك وموعد مقابلتك في أي وقت برقمك القومي وآخر 4 أرقام من هاتفك: '
                "%s/jobs/status" % applicant.get_base_url(),
                'للاستفسار اتصل بنا على %s' % HR_PHONE,
                "نخيل ماركت",
            ) if line)
            applicant.retail_invitation = text
            number = egyptian_whatsapp(applicant.whatsapp_number or applicant.mobile_1
                                       or applicant.partner_phone)
            applicant.retail_invitation_whatsapp = number and 'https://wa.me/%s?text=%s' % (
                number, quote(text))

    def action_retail_send_invitation(self):
        self.ensure_one()
        if not self.retail_interview_at:
            raise UserError(_("Set the day and hour of the interview first."))
        if not self.retail_invitation_whatsapp:
            raise UserError(_("%(name)s has no Egyptian mobile number on the application to send "
                              "it to. Copy the invitation and send it another way.",
                              name=self.partner_name or self.display_name))
        self.message_post(body=_("Invitation to the HR interview sent on WhatsApp."))
        return {'type': 'ir.actions.act_url', 'url': self.retail_invitation_whatsapp,
                'target': 'new'}
