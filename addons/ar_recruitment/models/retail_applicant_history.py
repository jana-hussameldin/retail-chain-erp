"""Who the applicant already is to us, and the word a refused one gets.

APPLIED BEFORE, OR WORKED HERE
------------------------------
The same national ID applying a second time, or belonging to someone who worked here and left,
went through as a stranger. The application now says so at the top: how many times before, and
the former employee's name and departure date, for HR to read before the interview. Read with
sudo and shown to HR only -- the archived employee is not something HR's own access would hide,
but a departure is not the branch's business.

THE REFUSAL
-----------
A refused applicant heard nothing. HR now sends a short, polite message on WhatsApp in one press,
the same way as the interview invitation: the application number, thanks, and HR's number.
"""
from urllib.parse import quote

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.ar_recruitment.models.retail_interview_invitation import (
    HR_PHONE, egyptian_whatsapp)


class HrApplicantHistory(models.Model):
    _inherit = 'hr.applicant'

    retail_applied_before = fields.Integer(
        string="Applied before", compute='_compute_retail_history',
        search='_search_retail_applied_before', groups='hr_recruitment.group_hr_recruitment_user',
        help="Other applications with the same national ID, refused ones included.")
    retail_former_employee_id = fields.Many2one(
        'hr.employee', string="Worked here before", compute='_compute_retail_history',
        groups='hr_recruitment.group_hr_recruitment_user',
        help="An employee, current or archived, with the same national ID.")
    retail_history_note = fields.Char(compute='_compute_retail_history',
                                          groups='hr_recruitment.group_hr_recruitment_user')
    retail_rejection_whatsapp = fields.Char(
        string="Refusal on WhatsApp", compute='_compute_retail_rejection')

    @api.depends('id_card_number')
    def _compute_retail_history(self):
        Applicant = self.sudo().with_context(active_test=False)
        Employee = self.env['hr.employee'].sudo().with_context(active_test=False)
        numbers = [n for n in self.mapped('id_card_number') if n]
        counts = dict(Applicant._read_group([('id_card_number', 'in', numbers)],
                                            ['id_card_number'], ['__count'])) if numbers else {}
        employees = {}
        for employee in Employee.search([('identification_id', 'in', numbers)]) if numbers else ():
            employees.setdefault(employee.identification_id, employee)
        for applicant in self:
            number = applicant.id_card_number
            # The saved application is in the count only under the number it was saved with:
            # while HR types another one in the form, it is not one of that number's.
            itself = 1 if applicant._origin.id and applicant._origin.id_card_number == number \
                else 0
            before = max(counts.get(number, 0) - itself, 0) if number else 0
            employee = employees.get(number, Employee)
            notes = []
            if before:
                notes.append(_("Applied %(count)s time(s) before with the same national ID.",
                               count=before))
            if employee:
                if employee.active:
                    notes.append(_("%(name)s already works here.", name=employee.name))
                else:
                    notes.append(_("Worked here before as %(name)s, left on %(date)s.",
                                   name=employee.name, date=employee.departure_date or '-'))
            applicant.retail_applied_before = before
            applicant.retail_former_employee_id = employee
            applicant.retail_history_note = ' '.join(notes)

    def _search_retail_applied_before(self, operator, value):
        # Odoo 19 hands `= 0` and `!= 0` over as `in`/`not in` a set, which came back empty. Only
        # "applied before or not" is answerable from the counts.
        if operator in ('in', 'not in'):
            values = set(value) if not isinstance(value, (bool, int)) else {value}
            if len(values) != 1:
                return [('id', '=', False)]
            operator = '=' if operator == 'in' else '!='
            value = int(next(iter(values)))
        if operator not in ('>', '>=', '!=', '=') or not isinstance(value, int):
            return [('id', '=', False)]
        self.env['hr.applicant'].flush_model(['id_card_number'])
        self.env.cr.execute("""
            SELECT id_card_number FROM hr_applicant
             WHERE id_card_number IS NOT NULL AND id_card_number != ''
          GROUP BY id_card_number HAVING count(*) > 1
        """)
        repeated = [row[0] for row in self.env.cr.fetchall()]
        # Only zero against at least one: "more than one time before" is not counted here.
        if (operator, value) in (('>', 0), ('!=', 0), ('>=', 1)):
            return [('id_card_number', 'in', repeated)]
        if (operator, value) in (('=', 0),):
            return ['|', ('id_card_number', 'not in', repeated), ('id_card_number', '=', False)]
        return [('id', '=', False)]

    @api.depends('active', 'partner_name', 'job_id', 'whatsapp_number', 'mobile_1',
                 'partner_phone')
    def _compute_retail_rejection(self):
        for applicant in self:
            number = egyptian_whatsapp(applicant.whatsapp_number or applicant.mobile_1
                                       or applicant.partner_phone)
            if applicant.active or not number:
                applicant.retail_rejection_whatsapp = False
                continue
            first = (applicant.partner_name or '').split(' ')[0]
            text = "\n".join((
                "أهلًا %s،" % first if first else "أهلًا،",
                "شكرًا لاهتمامك بوظيفة %s في نخيل ماركت (رقم الطلب GH-%d)." % (
                    applicant.job_id.name or '', applicant._origin.id or 0),
                'للأسف لن نتمكن من استكمال طلبك هذه المرة، وسنحتفظ ببياناتك إذا ظهرت فرصة مناسبة.',
                'للاستفسار اتصل بنا على %s' % HR_PHONE,
                "نخيل ماركت",
            ))
            applicant.retail_rejection_whatsapp = 'https://wa.me/%s?text=%s' % (
                number, quote(text))

    def action_retail_send_rejection(self):
        self.ensure_one()
        if not self.retail_rejection_whatsapp:
            raise UserError(_("%(name)s has no Egyptian mobile number on the application: "
                              "call them, or send the refusal another way.",
                              name=self.partner_name or self.display_name))
        self.message_post(body=_("Refusal sent on WhatsApp."))
        return {'type': 'ir.actions.act_url', 'url': self.retail_rejection_whatsapp,
                'target': 'new'}

    @api.model
    def _retail_unbind_sms(self):
        """hr_recruitment_sms puts "Send SMS" in the applicants' Action menu. Sending needs paid
        IAP credit the company does not have, so the action only ever failed: it is unbound from
        the menu on every upgrade, since the module's own upgrade binds it again."""
        action = self.env.ref('hr_recruitment_sms.action_applicant_send_sms',
                              raise_if_not_found=False)
        if action and action.binding_model_id:
            action.sudo().binding_model_id = False
