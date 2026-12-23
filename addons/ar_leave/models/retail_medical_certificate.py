"""A medical certificate is HR's to read, and the employee's own.

The person's leave manager, Finance and Operations read sick and maternity leave -- its type, dates
and state -- and an attachment follows the access of the record it is attached to, so they read the
certificate behind it too. These keep the leave and lose the file: its record, its content
(/web/content), the leave's attachment field and the chatter, which hands message attachments out
through sudo with a download token.
"""
from odoo import _, api, models
from odoo.exceptions import AccessError
from odoo.fields import Domain

from odoo.addons.mail.tools.discuss import Store

from .hr_leave import MEDICAL_LEAVE_TYPES


class IrAttachment(models.Model):
    _inherit = 'ir.attachment'

    def _retail_certificate_leaves(self):
        """Domain of the leaves whose files the current user may not read, or None when the user
        reads them all. Whoever uploaded a file keeps it (somebody entering sick leave for staff
        with no login of their own)."""
        user = self.env.user
        if self.env.su or user._is_system() or user.has_group('hr.group_hr_user'):
            return None
        types = [self.env.ref(xmlid, raise_if_not_found=False) for xmlid in MEDICAL_LEAVE_TYPES]
        return [('holiday_status_id', 'in', [leave_type.id for leave_type in types if leave_type]),
                ('employee_id', 'not in', user.employee_ids.ids)]

    def _retail_hidden_certificates(self):
        """The attachments of `self` that are a medical certificate the current user may not
        read."""
        leaves_domain = self._retail_certificate_leaves()
        if leaves_domain is None or not self:
            return self.browse()
        on_leave = self.sudo().filtered(lambda a: a.res_model == 'hr.leave' and a.res_id
                                        and a.create_uid.id != self.env.uid)
        if not on_leave:
            return self.browse()
        leaves = self.env['hr.leave'].sudo().with_context(active_test=False).browse(
            set(on_leave.mapped('res_id'))).exists().filtered_domain(leaves_domain)
        return self.browse([a.id for a in on_leave if a.res_id in leaves.ids])

    def _check_access(self, operation):
        result = super()._check_access(operation)
        # Attaching one stays open to who may write the leave; reading it back does not.
        if operation == 'create':
            return result
        forbidden = result[0] if result else self.browse()
        hidden = (self - forbidden)._retail_hidden_certificates()
        if not hidden:
            return result
        error = result[1] if result else (
            lambda: AccessError(_("A medical certificate is for HR to read.")))
        return forbidden | hidden, error

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None, *, active_test=True,
                bypass_access=False):
        leaves_domain = None if bypass_access else self._retail_certificate_leaves()
        if leaves_domain is not None:
            leaves = self.env['hr.leave'].sudo().with_context(active_test=False)._search(
                leaves_domain)
            domain = Domain(domain) & ~(Domain('res_model', '=', 'hr.leave')
                                        & Domain('res_id', 'in', leaves)
                                        & Domain('create_uid', '!=', self.env.uid))
        return super()._search(domain, offset, limit, order, active_test=active_test,
                               bypass_access=bypass_access)


class MailMessage(models.Model):
    _inherit = 'mail.message'

    def _to_store_defaults(self, target):
        fields = super()._to_store_defaults(target)
        for field in fields:
            if isinstance(field, Store.Many) and field.field_name == 'attachment_ids':
                # Read through sudo by core, so the access check above never runs on them.
                field.value = lambda message: message._retail_visible_attachments()
        return fields

    def _retail_visible_attachments(self):
        attachments = self.sudo().attachment_ids
        return attachments - attachments.with_env(self.env)._retail_hidden_certificates()
