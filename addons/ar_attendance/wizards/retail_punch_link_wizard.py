from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.retail_device_enrolment import fingerprint_label


class RetailPunchLinkWizard(models.TransientModel):
    """Say who a number on a terminal belongs to.

    What this writes is a retail.device.enrolment, not hr.employee.barcode. Matching is on
    the pair (device, number), so the answer to "who is user 7?" is only meaningful once you say
    which terminal is asking -- every unit numbers its own staff from 1 upwards. Writing the badge
    onto the employee instead would make one person the owner of that number company-wide, which
    is the bug this whole model exists to fix.

    It still fixes the future as well as the past: the enrolment attaches the punches already
    waiting and every punch that terminal sends afterwards, because matching reads the same table.
    """
    _name = 'retail.punch.link.wizard'
    _description = "Link Unknown Punches to an Employee"

    punch_ids = fields.Many2many('retail.attendance.punch', required=True)
    device_user_id = fields.Char(string="Number on Device", readonly=True)
    device_id = fields.Many2one('retail.biometric.device', string="Device", readonly=True)
    department_id = fields.Many2one(
        related='device_id.department_id', string="Branch", readonly=True,
    )
    punch_count = fields.Integer(string="Punches Waiting", readonly=True)

    employee_id = fields.Many2one(
        'hr.employee',
        string="Employee",
        required=True,
        help="The person enrolled under this number on this terminal.",
    )
    # Who the number probably is (models/retail_unknown_owner.py): offered, never chosen.
    suggested_employee_ids = fields.Many2many(
        'hr.employee', 'retail_punch_link_suggested_rel', 'wizard_id', 'employee_id',
        string="Suggested", readonly=True)
    suggestion_pick = fields.Many2one(
        'hr.employee', string="Probably",
        domain="[('id', 'in', suggested_employee_ids)]",
        help="Picking one fills the employee below. HR still decides: check before linking.")
    suggestion_note = fields.Text(string="Why", readonly=True)
    # A number from another branch's terminal is the person's second (third, fourth) fingerprint.
    # Given by itself, and said in one line once the person is chosen.
    fingerprint_order = fields.Integer(compute='_compute_fingerprint_order')
    fingerprint_note = fields.Char(compute='_compute_fingerprint_order')

    @api.depends('employee_id')
    def _compute_fingerprint_order(self):
        Enrolment = self.env['retail.device.enrolment']
        for wizard in self:
            if not wizard.employee_id:
                wizard.fingerprint_order = 0
                wizard.fingerprint_note = False
                continue
            order = Enrolment._retail_next_fingerprint(wizard.employee_id)
            wizard.fingerprint_order = order
            held = Enrolment.sudo().search([('employee_id', '=', wizard.employee_id.id)],
                                           order='fingerprint_order')
            if not held:
                wizard.fingerprint_note = _("Their first fingerprint.")
                continue
            wizard.fingerprint_note = _(
                "Their %(order)s fingerprint. %(held)s",
                order=fingerprint_label(self.env, order),
                held=" ".join(_(
                    "The %(order)s is at %(branch)s.",
                    order=fingerprint_label(self.env, e.fingerprint_order),
                    branch=e.department_id.name or e.device_id.display_name) for e in held))

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        punches = self.env['retail.attendance.punch'].browse(self.env.context.get('active_ids', []))
        punches = punches.filtered(lambda p: p.state == 'unmatched')
        if not punches:
            raise UserError(_("Select at least one punch that has no employee yet."))

        pairs = {(p.device_id.id, (p.device_user_id or '').strip()) for p in punches}
        if len(pairs) > 1:
            # Two numbers, or the same number on two terminals. Either way only one pairing could
            # be recorded, and the same number on two terminals is very often two different people.
            raise UserError(_(
                "These punches cover more than one terminal or number. Link one number on one "
                "terminal at a time."
            ))

        device_id, code = pairs.pop()
        # Everything under this pair, not merely the rows that happened to be selected: the point
        # of the exercise is that this number on this terminal belongs to this person.
        waiting = self.env['retail.attendance.punch'].search([
            ('state', '=', 'unmatched'),
            ('device_id', '=', device_id),
            ('device_user_id', '=', code),
        ])
        values.update({
            'punch_ids': [(6, 0, waiting.ids)],
            'device_user_id': code,
            'device_id': device_id,
            'punch_count': len(waiting),
        })
        suggestions = self.env['retail.attendance.punch']._retail_suggest_owners(
            self.env['retail.biometric.device'].browse(device_id), code)
        if suggestions:
            values['suggested_employee_ids'] = [(6, 0, [e.id for e, _s, _r in suggestions])]
            values['suggestion_note'] = "\n".join(
                "%s: %s" % (employee.name, "; ".join(reasons))
                for employee, _score, reasons in suggestions)
        return values

    @api.onchange('suggestion_pick')
    def _onchange_suggestion_pick(self):
        if self.suggestion_pick:
            self.employee_id = self.suggestion_pick

    def action_link(self):
        self.ensure_one()
        code = (self.device_user_id or '').strip()
        if not code or not self.device_id:
            raise UserError(_("This punch does not say which number on which terminal to link."))

        self.env['retail.device.enrolment']._retail_enrol(
            self.device_id, code, self.employee_id, order=self.fingerprint_order)

        still_waiting = self.punch_ids.filtered(lambda p: p.state == 'unmatched')
        if still_waiting:
            raise UserError(_(
                "%(count)s punches could not be attached to %(name)s. Their state is unchanged; "
                "nothing has been lost.",
                count=len(still_waiting), name=self.employee_id.display_name,
            ))

        return {'type': 'ir.actions.act_window_close'}
