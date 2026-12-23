"""The applicant's card on the board, and the head of the application.

A card said the name and the job, three empty stars, a clock and a paperclip with a zero. What HR
decides on from the board -- how old, from where, how long they have been left waiting, whether
they applied or worked here before, when the interview is -- meant opening every application.
The card now says it, and calls or opens WhatsApp in one press. The application opens the same
way: the photo, the name, the job, the number and how long ago, and the same two buttons.
"""
from odoo import _, api, fields, models

from odoo.addons.ar_hr.models.retail_whatsapp import egyptian_whatsapp
from odoo.addons.ar_recruitment.models.retail_jobs_board import CAIRO, UTC, WAITING_DAYS

HR = 'hr_recruitment.group_hr_recruitment_user'


class HrApplicantCard(models.Model):
    _inherit = 'hr.applicant'

    retail_card_facts = fields.Char(
        string="Age and governorate", compute='_compute_retail_card')
    retail_initial = fields.Char(string="Initial", compute='_compute_retail_card')
    retail_waiting_label = fields.Char(string="Waiting", compute='_compute_retail_card')
    retail_hero_line = fields.Char(string="Application", compute='_compute_retail_card')
    retail_call_url = fields.Char(
        string="Call", compute='_compute_retail_card', groups=HR)
    retail_chat_url = fields.Char(
        string="WhatsApp", compute='_compute_retail_card', groups=HR)

    @api.depends('birth_date', 'current_governorate', 'id_card_governorate', 'partner_name',
                 'stage_id', 'create_date', 'mobile_1', 'partner_phone', 'whatsapp_number',
                 'job_id')
    @api.depends_context('uid')
    def _compute_retail_card(self):
        today = fields.Datetime.now().replace(tzinfo=UTC).astimezone(CAIRO).date()
        new_stage = self.env.ref('hr_recruitment.stage_job0', raise_if_not_found=False)
        reaches = self.env.user.has_group('hr_recruitment.group_hr_recruitment_user')
        for applicant in self:
            facts = []
            born = applicant.birth_date
            if born:
                age = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
                facts.append(_("%s years", age))
            governorate = applicant.current_governorate or applicant.id_card_governorate
            if governorate:
                facts.append(governorate)
            applicant.retail_card_facts = " · ".join(facts)
            applicant.retail_initial = (applicant.partner_name or '').strip()[:1].upper()
            waited = days = 0
            if applicant.create_date:
                applied = applicant.create_date.replace(tzinfo=UTC).astimezone(CAIRO).date()
                days = (today - applied).days
                if applicant.stage_id == new_stage:
                    waited = days
            line = [applicant.job_id.name] if applicant.job_id else []
            if applicant.id:
                line.append(_("Application GH-%s", applicant.id))
                line.append(_("Applied %s days ago", days) if days else _("Applied today"))
            applicant.retail_hero_line = " · ".join(line)
            applicant.retail_waiting_label = _("Waiting %s days", waited) \
                if waited > WAITING_DAYS else False
            if reaches:
                phone = applicant.mobile_1 or applicant.partner_phone
                chat = egyptian_whatsapp(applicant.whatsapp_number or phone)
                applicant.retail_call_url = phone and 'tel:%s' % ''.join(
                    c for c in phone if c.isdigit() or c == '+')
                applicant.retail_chat_url = chat and 'https://wa.me/%s' % chat
            else:
                applicant.retail_call_url = applicant.retail_chat_url = False

    def action_retail_open_chat(self):
        self.ensure_one()
        return self.retail_chat_url and {
            'type': 'ir.actions.act_url', 'url': self.retail_chat_url, 'target': 'new'}

    def action_retail_call(self):
        self.ensure_one()
        return self.retail_call_url and {
            'type': 'ir.actions.act_url', 'url': self.retail_call_url, 'target': 'self'}
