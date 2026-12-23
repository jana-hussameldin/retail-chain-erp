"""Access errors in plain words: what the person tried, on what, and what to do.

Odoo's own messages name the user's database id, the technical model name, the record rules that
blocked it and, in English, a joke about cookies. None of it tells an HR officer or a branch
account what to do next. The same information still goes to the server log -- Odoo logs every
denial before building the message -- so nothing is lost for whoever has to investigate; only the
dialog changes.

What stays: the name of the kind of record (in the reader's language), and, when the record
belongs to another branch company the user can switch to, that company -- with the switch button
Odoo offers for it.
"""
from odoo import api, models
from odoo.exceptions import AccessError

def _operation(env, mode):
    return {
        'read': env._("open"),
        'write': env._("change"),
        'create': env._("create"),
        'unlink': env._("delete"),
    }.get(mode, mode)


def _message(env, mode, kind, extra=None):
    parts = [env._("You do not have permission to %(operation)s %(kind)s.",
               operation=_operation(env, mode), kind=kind)]
    if extra:
        parts.append(extra)
    parts.append(env._("If your work needs it, ask the system administrator to give you the right "
                   "role."))
    return "\n\n".join(parts)


class IrRule(models.Model):
    _inherit = 'ir.rule'

    def _make_access_error(self, operation, records):
        original = super()._make_access_error(operation, records)
        env = self.with_context(self.env.user.context_get()).env
        kind = env['ir.model']._get(records._name).name or records._name
        extra = None
        context = getattr(original, 'context', None)
        suggested = (context or {}).get('suggested_company')
        if suggested:
            extra = env._(
                "This record belongs to %(company)s. Choose it from the company list at the top "
                "of the screen and try again.", company=suggested['display_name'])
        exception = AccessError(_message(env, operation, kind, extra))
        if context:
            exception.context = context
        return exception


class IrModelAccess(models.Model):
    _inherit = 'ir.model.access'

    @api.model
    def _make_access_error(self, model, mode):
        super()._make_access_error(model, mode)   # keeps Odoo's own log line
        env = self.with_context(self.env.user.context_get()).env
        kind = env['ir.model']._get(model).name or model
        return AccessError(_message(env, mode, kind))


class Base(models.AbstractModel):
    _inherit = 'base'

    # No field label in it: "Version" is the name of an internal record, and a branch reading it
    # asked what it meant. The kind of record is enough to say what was refused.
    def _retail_hidden_error(self):
        env = self.with_context(self.env.user.context_get()).env
        kind = env['ir.model']._get(self._name).name or self._name
        return AccessError(env._(
            "Part of the %(kind)s information is kept for the people whose work needs it, so "
            "your account cannot see it.", kind=kind))

    # The switcher rules read a record's company through its employee, so Odoo's own fix for a
    # record of an unticked company -- name the company, let the form tick it and open -- found
    # none, and HR opening an absence from the month close's list stopped at «خطأ في الوصول».
    def _get_redirect_suggested_company(self):
        company = super()._get_redirect_suggested_company()
        if not company and 'employee_id' in self._fields:
            company = self.sudo().employee_id.company_id
        return company

    def _check_field_access(self, field, operation):
        try:
            return super()._check_field_access(field, operation)
        except AccessError:
            raise self._retail_hidden_error() from None

    # Odoo appends "Implicitly accessed through 'Employee' (hr.employee)" to the message above
    # when the refused field was reached through a related field or an inherited one -- a
    # technical model name in a dialog a branch reads. Same plain sentence instead.
    def _compute_field_value(self, field):
        try:
            return super()._compute_field_value(field)
        except AccessError:
            if not field.related:
                raise
            raise self._retail_hidden_error() from None

    def write(self, vals):
        try:
            return super().write(vals)
        except AccessError:
            if not any(self._fields[name].inherited for name in vals if name in self._fields):
                raise
            raise self._retail_hidden_error() from None


class HrEmployeeFriendlyErrors(models.Model):
    _inherit = 'hr.employee'

    # hr's own refusal for somebody who may only read the public profile names the technical
    # fields asked for ("The fields identification_id ... are not available"), which is the same
    # internal vocabulary as above.
    def _check_private_fields(self, field_names):
        try:
            return super()._check_private_fields(field_names)
        except AccessError:
            raise self._retail_hidden_error() from None

