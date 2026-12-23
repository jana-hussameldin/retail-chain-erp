"""A fingerprint terminal that is off, in My Tasks for HR and the operations manager, who call
the branch."""
from odoo import _, api, models


class RetailTaskBoardSilentTerminal(models.AbstractModel):
    _inherit = 'retail.task.board'

    @api.model
    def _retail_tasks(self):
        tasks = super()._retail_tasks()
        user = self.env.user
        Device = self.env['retail.biometric.device']
        if user.has_group('hr.group_hr_user') or user.has_group('ar_hr.group_operations_manager'):
            silent = Device.sudo().search(Device._silent_domain())
            if silent:
                hours = int(Device._silent_hours())
                tasks.append({
                    'key': 'silent_terminals',
                    'label': _("Terminals silent for over %(hours)s hours", hours=hours),
                    'sub': _("Open the list and call each branch"),
                    'model': 'retail.biometric.device', 'domain': [('id', 'in', silent.ids)],
                    'icon': 'fa-plug', 'sequence': 3, 'tone': 'danger',
                    'action': 'ar_attendance.action_silent_terminals', 'context': {},
                    'count': len(silent)})
        return tasks

    @api.model
    def _retail_task_guides(self):
        guides = super()._retail_task_guides()
        guides['silent_terminals'] = self._guide(
            _("Fingerprint terminals nothing has reached the server from for hours: the punches "
              "of their branch are not arriving."),
            [_("Open the list: each terminal, and when it was last heard."),
             _("Call the branch: the terminal or the branch PC is off, or has lost its "
               "network.")],
            _("A terminal leaves this list once it is heard from again."))
        return guides
