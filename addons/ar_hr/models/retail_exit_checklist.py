"""The leaving checklist on a resignation.

Clause 27 asks for the custody back; leaving well asks for more, and every item of it already lives
somewhere in the system: shifts rostered after the last day, an advance not yet recovered, the
leave balance the final settlement pays. The resignation lists them, each read from its own
record, so HR clears a person with the whole picture in one place. Each module adds its own line
by extending _retail_exit_checks.
"""
from markupsafe import Markup

from odoo import _, api, fields, models


class RetailResignationExit(models.Model):
    _inherit = 'retail.resignation'

    exit_html = fields.Html(compute='_compute_exit_checks', sanitize=False,
                            string="Leaving checklist")
    exit_open = fields.Integer(compute='_compute_exit_checks', string="Still to settle")

    def _retail_exit_checks(self):
        """[(label, done, detail)] -- done None for a line that is information only."""
        self.ensure_one()
        outstanding = self.custody_ids.filtered(lambda c: not c.returned)
        return [(_("Custody handed back (clause 27)"), not outstanding,
                 ", ".join(outstanding.mapped('name')))]

    @api.depends('custody_ids.returned', 'employee_id', 'last_working_day', 'state')
    def _compute_exit_checks(self):
        icons = {True: ('fa-check-circle', '#2f9e63'), False: ('fa-circle-o', '#c98a1e'),
                 None: ('fa-info-circle', '#6b7385')}
        for record in self:
            if not record.employee_id:
                record.exit_html = False
                record.exit_open = 0
                continue
            checks = record._retail_exit_checks()
            record.exit_open = sum(1 for _label, done, _detail in checks if done is False)
            record.exit_html = Markup('<ul style="padding: 0; margin: 0">%s</ul>') % Markup('').join(
                Markup('<li style="list-style: none; margin: 3px 0">'
                       '<i class="fa %s me-2" style="color: %s"></i>%s%s</li>') % (
                    icons[done][0], icons[done][1], label,
                    Markup(' <span class="text-muted">- %s</span>') % detail if detail else '')
                for label, done, detail in checks)


class RetailTaskBoardExit(models.AbstractModel):
    _inherit = 'retail.task.board'

    @api.model
    def _retail_tasks(self):
        tasks = super()._retail_tasks()
        if self.env.user.has_group('hr.group_hr_user'):
            tasks.append(self._task(
                'resignations_new', _("Resignations to accept"), 'retail.resignation',
                [('state', '=', 'submitted')], 'fa-sign-out', sequence=35))
            tasks.append(self._task(
                'resignations_clear', _("Leavers to clear"), 'retail.resignation',
                [('state', '=', 'accepted'),
                 ('last_working_day', '<=', fields.Date.context_today(self))],
                'fa-check-square-o', sequence=36, tone='danger'))
        return tasks

    @api.model
    def _retail_task_guides(self):
        guides = super()._retail_task_guides()
        guides['resignations_new'] = self._guide(
            _("Resignations employees handed in, waiting for HR to accept them."),
            [_("Open each one and check the last working day."),
             _("Press “Accept”: the leaver then waits for the clearance from their last day.")],
            _("It leaves this list once it is accepted or withdrawn."))
        guides['resignations_clear'] = self._guide(
            _("Leavers whose last working day has come, not yet cleared."),
            [_("Open each one and go through its checklist: the custody and the advances."),
             _("Once everything is handed back, press “Clear custody and close”.")],
            _("It leaves this list once the clearance is closed."))
        return guides
