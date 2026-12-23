"""Fields only the record's own buttons may write.

A user who may edit a record may edit every field on it over RPC, whatever the form shows as
read-only: a branch account could set its own request to approved, or move a decided one back.
A model that inherits this names its state and decision fields:

    _inherit = ['...', 'retail.guarded.state']
    _retail_guarded_fields = ('state', 'approved_by', 'approved_on')

and create and write then refuse them unless env.su. The buttons check who is pressing, then
write through .sudo. A context key is never a way past this: a client sets any context it likes.
On create a guarded field may still carry its default (or nothing), which is what a form sends.
"""
from odoo import _, api, models
from odoo.exceptions import UserError


class RetailGuardedState(models.AbstractModel):
    _name = 'retail.guarded.state'
    _description = "Fields written by the record's own steps only"

    _retail_guarded_fields = ()

    def _retail_refuse_guarded(self, names):
        labels = ", ".join(self._fields[name].string or name for name in names)
        raise UserError(_(
            "%(fields)s on %(model)s change only through the record's own buttons, never by "
            "editing it directly.", fields=labels, model=self._description))

    @api.model_create_multi
    def create(self, vals_list):
        guarded = self._retail_guarded_fields
        if not guarded or self.env.su:
            return super().create(vals_list)
        # A default_<field> key in the context would otherwise set the field for the caller,
        # both as a value missing from vals and as the "default" a value is compared with.
        records = self.with_context({
            key: value for key, value in self.env.context.items()
            if not (key.startswith('default_') and key[len('default_'):] in guarded)})
        defaults = records.default_get([name for name in guarded if name in self._fields])
        for vals in vals_list:
            touched = [name for name in guarded if name in vals and vals[name]
                       and vals[name] != defaults.get(name)]
            if touched:
                records._retail_refuse_guarded(touched)
        return super(RetailGuardedState, records).create(vals_list)

    def write(self, vals):
        if self._retail_guarded_fields and not self.env.su:
            touched = [name for name in self._retail_guarded_fields if name in vals]
            if touched:
                self._retail_refuse_guarded(touched)
        return super().write(vals)
