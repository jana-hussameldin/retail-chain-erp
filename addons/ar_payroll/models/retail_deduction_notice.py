"""Telling the person before the deduction reaches their pay.

On a violation or a recorded deduction HR opens a WhatsApp chat with the employee, the message
already written: who is writing from HR, what was recorded, on which day and what it costs. HR
adds anything else and sends it from their own phone; the server sends nothing. The message is
Arabic whatever language HR's screen is in, because the employee reads it.
"""
from odoo import _, models
from odoo.exceptions import UserError

from odoo.addons.ar_hr.models.retail_whatsapp import whatsapp_link


class RetailDeductionNotice(models.AbstractModel):
    _name = 'retail.deduction.notice'
    _description = "WhatsApp notice to the employee"

    def _retail_notice_text(self):
        raise NotImplementedError

    def action_retail_whatsapp_notice(self):
        self.ensure_one()
        if not self.env.user.has_group('hr.group_hr_user'):
            raise UserError(_("HR tells the employee."))
        employee = self.employee_id.sudo()
        link = whatsapp_link(employee.mobile_phone or employee.private_phone,
                             self._retail_notice_text())
        if not link:
            raise UserError(_("%(name)s has no Egyptian mobile number on file.",
                              name=employee.name))
        self.message_post(body=_("%(who)s opened a WhatsApp notice to the employee.",
                                 who=self.env.user.name))
        return {'type': 'ir.actions.act_url', 'url': link, 'target': 'new'}

    def _retail_arabic(self):
        # A database without Arabic installed (CI) refuses the code outright.
        return self.with_context(lang=self.env['res.lang']._get_code('ar_001') or self.env.lang)

    def _retail_greeting(self):
        first = (self.employee_id.sudo().name or '').split(' ')[0]
        return 'السلام عليكم يا %s،\nمعك %s من الموارد البشرية في نخيل ماركت.\n' % (
            first, self.env.user.name)


class RetailViolationNotice(models.Model):
    _name = 'retail.violation'
    _inherit = ['retail.violation', 'retail.deduction.notice']

    def _retail_notice_text(self):
        arabic = self._retail_arabic()
        kind = dict(arabic._fields['violation_type']._description_selection(arabic.env)).get(
            self.violation_type, '')
        return self._retail_greeting() + (
            'نُبلغك بأنه سُجّل عليك «%s» يوم %s، والجزاء: %s.\n'
            'لأي استفسار تواصل معنا.') % (kind, self.date, arabic.penalty_summary or '')


class RetailSalaryChargeNotice(models.Model):
    _name = 'retail.salary.charge'
    _inherit = ['retail.salary.charge', 'retail.deduction.notice']

    def _retail_notice_text(self):
        amount = self.currency_id.with_env(self._retail_arabic().env).format(self.amount) \
            if self.currency_id else '%.2f' % self.amount
        return self._retail_greeting() + (
            'نُبلغك بأنه سيُخصم من راتبك %s، بتاريخ %s، والسبب: %s.\n'
            'لأي استفسار تواصل معنا.') % (amount, self.date, self.reason or '')
