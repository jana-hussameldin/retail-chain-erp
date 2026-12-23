"""Every change to a day already on the roster, kept.

A roster row is one person on one day, and correcting it overwrote it: what the day said before,
who changed it and why were gone, and a person's year read as if it had always been planned that
way. Each change of shift or day off on an existing row -- and each row taken away -- now leaves a
line here first, whoever makes it and however it is made: the entry screen, an approved change
request, the list, an import. A new row is not a change; its own create_uid and create_date say
who entered it and when.

Ids, not words: the shift is kept as the version the row pointed at, so the times read back are the
times of then, and the label is built when it is read, in the reader's language.
"""
from odoo import api, fields, models


class RetailShiftRosterLog(models.Model):
    _name = 'retail.shift.roster.log'
    _description = "Roster Day Change"
    _order = 'id desc'

    employee_id = fields.Many2one('hr.employee', string="Employee", required=True, index=True,
                                  ondelete='cascade')
    date = fields.Date(string="Day", required=True, index=True)
    old_shift_type_id = fields.Many2one('retail.shift.type', string="Was",
                                        ondelete='restrict')
    old_is_rest = fields.Boolean(string="Was a day off")
    old_is_temporary = fields.Boolean(
        string="Was a copy", help="What it replaced was the system's copy of the week before, not "
                                  "something HR entered.")
    new_shift_type_id = fields.Many2one('retail.shift.type', string="Now",
                                        ondelete='restrict')
    new_is_rest = fields.Boolean(string="Now a day off")
    removed = fields.Boolean(string="Taken off the roster")
    reason = fields.Char(string="Why")
    user_id = fields.Many2one('res.users', string="Changed by", readonly=True,
                              default=lambda self: self.env.user, ondelete='set null')


class RetailShiftRosterLogged(models.Model):
    _inherit = 'retail.shift.roster'

    def write(self, vals):
        if not {'shift_type_id', 'is_rest'} & set(vals):
            return super().write(vals)
        before = {row.id: (row.shift_type_id, row.is_rest, row.is_temporary) for row in self}
        result = super().write(vals)
        reason = (vals.get('retail_lock_override_reason')
                  or self.env.context.get('retail_lock_override_reason'))
        self._retail_log([
            dict(self._retail_log_was(*before[row.id]), employee_id=row.employee_id.id,
                 date=row.date, new_shift_type_id=row.shift_type_id.id,
                 new_is_rest=row.is_rest, reason=reason)
            for row in self if before[row.id][:2] != (row.shift_type_id, row.is_rest)])
        return result

    def unlink(self):
        lines = [dict(self._retail_log_was(row.shift_type_id, row.is_rest, row.is_temporary),
                      employee_id=row.employee_id.id, date=row.date, removed=True,
                      reason=self.env.context.get('retail_lock_override_reason'))
                 for row in self]
        result = super().unlink()
        self._retail_log(lines)
        return result

    @api.model
    def _retail_log_was(self, shift, is_rest, is_temporary):
        return {'old_shift_type_id': shift.id, 'old_is_rest': is_rest,
                'old_is_temporary': is_temporary}

    @api.model
    def _retail_log(self, lines):
        # sudo: whoever may change the roster leaves the line, whether or not they read the log.
        if lines:
            self.env['retail.shift.roster.log'].sudo().create(
                [dict(line, user_id=self.env.uid) for line in lines])
