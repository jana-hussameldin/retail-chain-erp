from odoo import _, api, models


class RetailTaskBoardTravel(models.AbstractModel):
    _inherit = 'retail.task.board'

    @api.model
    def _retail_tasks(self):
        tasks = super()._retail_tasks()
        Request = self.env['retail.travel.allowance.request']
        user = self.env.user
        # HR decides them, never its own: the ones it may not decide wait on another HR officer.
        if Request._may_approve():
            mine = Request.search([('state', '=', 'submitted')]).filtered(
                lambda r: not (r.sudo().employee_id.user_id == user
                               or r.sudo().submitted_by == user))
            tasks.append(self._task(
                'travel', _("Travel requests to approve"), 'retail.travel.allowance.request',
                [('id', 'in', mine.ids)], 'fa-bus', sequence=35,
                action='ar_travel.action_travel_pending'))
        return tasks

    @api.model
    def _retail_task_guides(self):
        guides = super()._retail_task_guides()
        guides['travel'] = self._guide(
            _("Travel allowance requests, waiting for your approval before they are paid."),
            [_("Open each one: who, where to, which days and the amount."),
             _("Press “Approve”, or “Refuse” with the reason.")])
        return guides
