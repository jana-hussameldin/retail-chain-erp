"""Several people leaving at once, each with a reason of their own.

Turnover here is high, and Odoo's own departure wizard takes one reason for the whole selection:
HR either archived people one at a time or recorded the wrong reason for most of them. Each line
here runs that same wizard for its one person, so everything Odoo does on a departure (the
contract end date, the archive, the login) still happens exactly as it would by hand.

Nobody leaves without a reason: the archive is refused for anyone whose file has none.
"""
from odoo import _, fields, models
from odoo.exceptions import UserError


class RetailDeparture(models.TransientModel):
    _name = 'retail.departure'
    _description = "People leaving"

    line_ids = fields.One2many('retail.departure.line', 'departure_id', string="Leaving")

    def action_confirm(self):
        self.ensure_one()
        if not self.line_ids:
            raise UserError(_("Add the people who left."))
        # Asked here rather than by a required field: the screen saves itself before any of its
        # buttons runs, so a line still waiting for its reason refused "Add who stopped coming" with
        # Odoo's own "required field" error.
        missing = self.line_ids.filtered(lambda line: not line.reason_id)
        if missing:
            raise UserError(_("Choose why each person left: %(names)s",
                              names=", ".join(missing.employee_id.sudo().mapped('name'))))
        # sudo, keeping the user as the author: Odoo's wizard reads the contract dates, which HR
        # officers here may not see. Who may record a departure is this screen's own access.
        Wizard = self.env['hr.departure.wizard'].sudo()
        for line in self.line_ids:
            # employee_termination: what Odoo's own archive button passes; without it the wizard
            # records the reason and leaves the person active.
            Wizard.with_context(active_ids=line.employee_id.ids,
                                employee_termination=True).create({
                'employee_ids': [(6, 0, line.employee_id.ids)],
                'departure_reason_id': line.reason_id.id,
                'departure_date': line.departure_date,
                'departure_description': line.note or False,
            }).action_register_departure()
        # The General Manager is told, not asked.
        self.env['res.users']._retail_tell_general_manager(
            _("Retail Chain · people left"),
            _("%(who)s recorded %(count)s departure(s): %(names)s",
              who=self.env.user.name, count=len(self.line_ids),
              names=", ".join(self.line_ids.employee_id.sudo().mapped('name'))))
        return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
            'title': _("Recorded"),
            'message': _("%(count)s people archived, each with their reason.",
                         count=len(self.line_ids)),
            'type': 'success', 'next': {'type': 'ir.actions.act_window_close'}}}


class RetailDepartureLine(models.TransientModel):
    _name = 'retail.departure.line'
    _description = "One person leaving"

    departure_id = fields.Many2one('retail.departure', required=True, ondelete='cascade')
    employee_id = fields.Many2one('hr.employee', string="Employee", required=True,
                                  domain=[('active', '=', True)])
    departure_date = fields.Date(string="Last day", required=True,
                                 default=fields.Date.context_today)
    # Required on "Record the departures" (action_confirm), not on save: see there.
    reason_id = fields.Many2one('hr.departure.reason', string="Reason")
    note = fields.Text(string="Details")


class HrEmployeeDepartureReason(models.Model):
    _inherit = 'hr.employee'

    def action_retail_departures(self):
        """The Departures screen with these people on it, each line waiting for its reason."""
        if not self.env.user.has_group('hr.group_hr_user'):
            raise UserError(_("A departure is recorded by HR."))
        action = self.env['ir.actions.act_window']._for_xml_id('ar_hr.action_retail_departure')
        action['context'] = {'default_line_ids': [
            (0, 0, {'employee_id': employee.id}) for employee in self.filtered('active')]}
        return action

    def write(self, vals):
        # The one door around both wizards is archiving straight from a list or over RPC. The
        # wizards archive first and write the reason just after (no_wizard marks their call).
        if vals.get('active') is False and not self.env.su \
                and not self.env.context.get('no_wizard'):
            missing = self.filtered(lambda e: e.active and not e.departure_reason_id)
            if missing:
                raise UserError(_(
                    "%(name)s has no reason for leaving. Use Departures (or the archive button, "
                    "which asks for one) so every departure says why.",
                    name=missing[0].name))
        return super().write(vals)
