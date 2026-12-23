"""A person's branches and fingerprints in one place.

THE TRANSFER SCREEN takes the number the person was registered under on the other branch's
terminal, so moving or covering and the new fingerprint are one step instead of two (the second
used to wait for their first punch to show up as unknown).

THE "BRANCHES AND FINGERPRINTS" TAB tells the story in lines, oldest first: where they started,
every cover and every transfer, and under each the fingerprint they have on that branch's terminal.
Read from the transfers and the enrolments themselves, so it cannot disagree with either.
"""
from datetime import UTC

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.ar_hr.models.retail_employee_transfer import _retail_site

from .retail_device_enrolment import fingerprint_label


class RetailTransferWizardFingerprint(models.TransientModel):
    _inherit = 'retail.employee.transfer.wizard'

    device_id = fields.Many2one(
        'retail.biometric.device', string="Terminal",
        compute='_compute_device_id', store=True, readonly=False,
        domain="[('id', 'in', device_ids)]")
    device_ids = fields.Many2many('retail.biometric.device',
                                  compute='_compute_device_ids')
    device_choice = fields.Boolean(compute='_compute_device_ids')
    device_user_id = fields.Char(
        string="Number on its terminal",
        help="The number they were registered under on the new branch's terminal, if they were. "
             "It becomes their next fingerprint; leave it empty if they are not registered yet.")
    fingerprint_note = fields.Char(compute='_compute_fingerprint_note')

    @api.depends('to_department_id')
    def _compute_device_ids(self):
        Device = self.env['retail.biometric.device'].sudo()
        for wizard in self:
            branch = _retail_site(wizard.to_department_id) if wizard.to_department_id \
                else wizard.to_department_id
            devices = Device.search([('department_id', 'child_of', branch.id)]) if branch \
                else Device
            wizard.device_ids = devices
            wizard.device_choice = len(devices) > 1

    @api.depends('to_department_id')
    def _compute_device_id(self):
        for wizard in self:
            # Filled in only when there is one: a branch with two doors still asks.
            devices = wizard.device_ids
            wizard.device_id = devices if len(devices) == 1 else False

    @api.depends('employee_id', 'device_user_id', 'kind')
    def _compute_fingerprint_note(self):
        Enrolment = self.env['retail.device.enrolment']
        for wizard in self:
            if not (wizard.employee_id and (wizard.device_user_id or '').strip()) \
                    or wizard.kind == 'correction':
                wizard.fingerprint_note = False
                continue
            order = Enrolment._retail_next_fingerprint(wizard.employee_id)
            wizard.fingerprint_note = _("Number %(number)s becomes their %(order)s fingerprint.",
                                        number=wizard.device_user_id.strip(),
                                        order=fingerprint_label(self.env, order))

    def action_confirm(self):
        code = (self.device_user_id or '').strip()
        if code and self.kind != 'correction' and not self.device_id:
            raise UserError(_("Choose which terminal of %(branch)s the number is on.",
                              branch=self.to_department_id.display_name))
        result = super().action_confirm()
        if code and self.kind != 'correction':
            self.env['retail.device.enrolment'].sudo()._retail_enrol(
                self.device_id, code, self.employee_id)
        return result


class HrEmployeeBranchHistory(models.Model):
    _inherit = 'hr.employee'

    retail_branch_history = fields.Html(
        string="Branches and Fingerprints", compute='_compute_retail_branch_history',
        sanitize=False, groups='hr.group_hr_user')

    def _compute_retail_branch_history(self):
        for employee in self:
            employee.retail_branch_history = employee._retail_branch_story()

    def _retail_branch_story(self):
        """The lines of the tab, as HTML: [(day, title, detail)] rendered oldest first."""
        self.ensure_one()
        employee = self.sudo()
        moves = employee.retail_transfer_ids.sorted(lambda t: (t.date, t.id))
        enrolments = employee.enrolment_ids.sorted('fingerprint_order')
        used = self.env['retail.device.enrolment']

        tz = self.env['hr.employee']._punch_activity_timezone()

        def described(found):
            return [_("%(order)s fingerprint: %(device)s, number %(number)s",
                      order=fingerprint_label(self.env, e.fingerprint_order),
                      device=e.device_id.display_name, number=e.device_user_id)
                    + (_(" · last punch %(day)s", day=fields.Date.to_string(
                        e.last_punch_at.replace(tzinfo=UTC).astimezone(tz).date()))
                       if e.last_punch_at else '')
                    for e in found]

        def fingerprints(department):
            """The fingerprints on this branch's terminals not told yet, as lines."""
            nonlocal used
            site = _retail_site(department)
            found = enrolments.filtered(
                lambda e: e not in used and e.device_id.department_id
                and _retail_site(e.device_id.department_id) == site)
            used |= found
            return described(found)

        transfers = moves.filtered(lambda t: t.kind == 'transfer')
        start = transfers[:1].from_department_id or employee.department_id
        lines = [(employee.hire_date,
                  _("Joined at %(branch)s", branch=_retail_site(start).name or start.name),
                  fingerprints(start))]
        for move in moves:
            branch = _retail_site(move.to_department_id).name or move.to_department_id.name
            if move.kind == 'cover':
                title = _("Covered %(branch)s", branch=branch) if move.date_end else \
                    _("Covers %(branch)s", branch=branch)
                if move.date_end:
                    title += _(" (until %(day)s)", day=fields.Date.to_string(move.date_end))
            else:
                title = _("Moved to %(branch)s", branch=branch) if move.applied else \
                    _("Moves to %(branch)s", branch=branch)
            if move.reason:
                title += " — " + move.reason
            lines.append((move.date, title, fingerprints(move.to_department_id)))
        rest = enrolments - used
        if rest:
            lines.append((False, _("Other fingerprints"), described(rest)))

        rows = Markup('').join(
            Markup('<div class="d-flex gap-3 mb-3"><div class="text-muted" style="min-width:'
                   '96px">%s</div><div><div class="fw-bold">%s</div>%s</div></div>') % (
                fields.Date.to_string(day) if day else '', title,
                Markup('').join(Markup('<div class="small text-muted">%s</div>') % detail
                                for detail in details))
            for day, title, details in lines)
        note = Markup('<div class="small text-muted mt-2">%s</div>') % _(
            "A transfer takes the whole month it falls in to the new branch, so the month is "
            "closed and paid in one branch. The months before it stay in the branch they were "
            "worked in.")
        return Markup('<div class="o_retail_branch_history">%s%s</div>') % (rows, note)
