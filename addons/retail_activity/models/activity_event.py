"""One row per thing a person did: signing in and out, opening a screen or a record, adding,
editing or deleting a record -- with the record's name and what was changed -- pressing a button
such as approve or refuse, and attaching a file.

A record opened twice within a few minutes is one line, so a person paging back and forth does
not fill the log.
"""
from odoo import api, fields, models

KINDS = [
    ('login', "Logged in"),
    ('logout', "Logged out"),
    ('open', "Opened a screen"),
    ('view', "Viewed"),
    ('create', "Created"),
    ('write', "Edited"),
    ('unlink', "Deleted"),
    ('action', "Pressed"),
    ('upload', "Uploaded"),
]
# The kinds that change something, as against looking or signing in.
CHANGES = ('create', 'write', 'unlink', 'action', 'upload')


class RetailActivityEvent(models.Model):
    _name = 'retail.activity.event'
    _description = "System usage event"
    _order = 'create_date desc'

    session_id = fields.Many2one('retail.activity.session', ondelete='cascade', index=True)
    user_id = fields.Many2one('res.users', required=True, ondelete='cascade', index=True)
    kind = fields.Selection(KINDS, required=True, index=True)
    is_change = fields.Boolean(help="A create, edit, delete, button or upload -- not a look.")
    model_name = fields.Char(string="Model", index=True)
    # The model itself, so a list names the screen in the reader's language; model_label is the
    # English description as it stood when the change was made.
    model_id = fields.Many2one('ir.model', string="Screen", ondelete='set null', index=True)
    model_label = fields.Char(string="Screen label")
    res_id = fields.Integer(string="Record id", index=True)
    res_name = fields.Char(string="Record")
    res_count = fields.Integer(default=1, help="How many records the action touched.")
    # What was changed and to what, or the button pressed, or the file's name.
    detail = fields.Char()
    summary = fields.Char()

    @api.depends('summary', 'model_label', 'kind')
    def _compute_display_name(self):
        for event in self:
            event.display_name = event.summary or event.model_label or event.kind
