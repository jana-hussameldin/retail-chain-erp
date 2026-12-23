"""The terminal codes an employee is known by, on the employee record itself.

WHERE THE LINK ACTUALLY COMES FROM
==================================
Not from hr.employee.barcode. Matching a terminal number against barcode is precisely the defect
that was removed: barcode is unique across the whole database, while every terminal
numbers its own staff from 1 independently, so "user 1" resolved to a single person company-wide
and Giza's attendance landed on the head-office employee. Because the record rules filter on the
branch stamped on a punch, that also decided who was allowed to see whom.

The identity is the PAIR, held in retail.device.enrolment: (device, number) -> employee.
hr.employee.enrolment_ids already exposes it. Everything here reads that, so an employee enrolled
on three terminals genuinely has three codes and each one keeps its own branch -- which is the
transfer case, and the reason a single code field would have been wrong from the start.

WHY NEITHER FIELD IS STORED
===========================
Requirement: the code must never show a stale value after a transfer, a re-enrolment or a branch
letter being corrected. A non-stored compute cannot be stale -- it is read from the enrolments
every time -- and it also means an archived enrolment drops out on its own, because enrolment_ids
excludes archived records by default. Storing this would need a dependency chain reaching through
device to department to branch_code, and would have to be right about invalidation forever; not
storing it is right by construction.

The per-enrolment label IS stored, because that one is a column people sort and group a terminal
register by, and its dependency chain is short and local.
"""
from odoo import api, fields, models

from .device_label import format_device_label


class RetailDeviceEnrolmentLabel(models.Model):
    _inherit = 'retail.device.enrolment'

    device_label = fields.Char(
        string="Device Code",
        compute='_compute_device_label',
        store=True,
        index=True,
        help="The site's letter and this number, e.g. L-32. Empty while the site has no letter.",
    )

    # department_id here is related to device_id.department_id and stored, so moving a terminal to
    # another branch re-labels its enrolments -- which is correct: an enrolment describes a
    # standing arrangement on a machine, not a historical event. The punch is the opposite and
    # freezes its branch at capture, and the difference between the two is deliberate.
    @api.depends('device_user_id', 'department_id', 'department_id.branch_code')
    def _compute_device_label(self):
        for enrolment in self:
            enrolment.device_label = format_device_label(
                enrolment.department_id.branch_code, enrolment.device_user_id)


class RetailEmployeeDeviceLabel(models.Model):
    _inherit = 'hr.employee'

    device_label = fields.Char(
        string="Device Code",
        compute='_compute_device_label',
        help="The code this employee is known by on each terminal, with the branch it belongs to. "
             "Somebody enrolled on more than one terminal has more than one code.",
    )
    device_label_ids = fields.One2many(
        'retail.device.enrolment', 'employee_id',
        string="Device Codes",
        readonly=True,
        help="One row per terminal this employee is enrolled on.",
    )

    @api.depends('enrolment_ids',
                 'enrolment_ids.device_user_id',
                 'enrolment_ids.device_label',
                 'enrolment_ids.department_id',
                 'enrolment_ids.department_id.branch_code',
                 'enrolment_ids.department_id.name')
    def _compute_device_label(self):
        for employee in self:
            parts = []
            for enrolment in employee.enrolment_ids:
                branch = enrolment.department_id.display_name or ''
                if enrolment.device_label:
                    parts.append('%s (%s)' % (enrolment.device_label, branch) if branch
                                 else enrolment.device_label)
                else:
                    # The branch has no letter yet. The number is still shown, because hiding it
                    # would lose the only thing identifying this enrolment, and the reason is said
                    # out loud instead of a placeholder letter being invented.
                    parts.append('%s (%s — branch letter not set)'
                                 % (enrolment.device_user_id, branch or '?'))
            employee.device_label = ' · '.join(parts) if parts else False
