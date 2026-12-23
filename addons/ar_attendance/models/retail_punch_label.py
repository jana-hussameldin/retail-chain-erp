"""The device number as a person reads it: "L-32" rather than "32".

WHY A SECOND FIELD AND NOT A CHANGE TO THE FIRST
================================================
device_user_id is not a label, it is an identity. It is half of the pair that
retail.device.enrolment matches on -- (device, number) -> employee -- and it is what a
terminal's own staff report is reconciled against. That reconciliation is not hypothetical: the
Giza/Administration serial mix-up was settled by asking the device what it held and comparing it
to what was stored, and a stored value that had been decorated for display would have made that
comparison impossible.

So the raw value is untouched and this is an extra field alongside it. Nothing matches on it,
nothing writes back through it.

WHY IT IS STORED
================
Every terminal numbers its own staff from 1, so the number alone says nothing: user 1 at Giza and
user 1 at Administration are different people. The letter is what makes a number readable across
5183 rows, and those rows have to be sorted, grouped and searched -- all of which a non-stored
compute cannot do without a hand-written search method, and this module already carries two
recorded scars from writing those.

Being stored also means it follows the branch letter. Set Administration's letter today and all
5183 of its punches acquire one; correct a letter later and they all change with it. That is the
right behaviour here and the opposite of what department_id does on the same model, which is
frozen at capture on purpose -- but the two are not in tension: department_id answers "where did
this happen", which must never move, while this answers "how do we write that down", which is a
presentation choice the company is allowed to revise.
"""
from odoo import api, fields, models

from .device_label import format_device_label


class RetailAttendancePunchLabel(models.Model):
    _inherit = 'retail.attendance.punch'

    device_user_label = fields.Char(
        string="Device Number",
        compute='_compute_device_user_label',
        store=True,
        index=True,
        help="The number on the terminal prefixed with the site's letter, e.g. L-32. "
             "Empty while the site has no letter yet -- no letter is ever invented.",
    )
    branch_code_missing = fields.Boolean(
        string="Branch Letter Not Set",
        compute='_compute_device_user_label',
        store=True,
        help="This punch's site has no letter yet, so it cannot be labelled. Filterable, so the "
             "sites still owed one can be listed rather than remembered.",
    )

    # Both fields are stored and share one compute, which is allowed precisely because they agree
    # on it. A stored field and a non-stored one on the same method is the combination Odoo warns
    # about -- reading the non-stored one can then write the stored one -- and it is reported as a
    # warning rather than an error, so it surfaces only when odoo shell refuses to start. That
    # happened once here already, on retail.salary.charge.
    @api.depends('device_user_id', 'department_id', 'department_id.branch_code')
    def _compute_device_user_label(self):
        for punch in self:
            code = punch.department_id.branch_code
            number = (punch.device_user_id or '').strip()
            # No letter means no label, not a guessed one. A punch from a site nobody has assigned
            # a letter to shows nothing in this column -- and the raw number is still its own
            # column in the list, so the row never becomes unidentifiable.
            punch.device_user_label = format_device_label(code, number)
            punch.branch_code_missing = bool(number) and not code
