"""A task one person gives another.

Management and HR give tasks; a branch receives them and marks them done, and gives none itself
. The person given one must be somebody the giver may chat with. The task reaches the person in
their chat and stays on their My Tasks until they mark it done; the one who gave it sees it close.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class RetailAssignedTask(models.Model):
    _name = 'retail.assigned.task'
    _description = "Assigned Task"
    _inherit = ['mail.thread']
    _order = 'state_rank, date_deadline, id desc'

    name = fields.Char(string="Task", required=True, tracking=True)
    description = fields.Text(string="Details")
    user_id = fields.Many2one('res.users', string="Assigned to", required=True, index=True,
                              tracking=True, domain=[('share', '=', False)])
    assigned_by_id = fields.Many2one('res.users', string="Assigned by", readonly=True, index=True,
                                     default=lambda self: self.env.user)
    date_deadline = fields.Date(string="Due", tracking=True)
    state = fields.Selection([('open', "Open"), ('done', "Done"), ('cancelled', "Cancelled")],
                             default='open', required=True, tracking=True, index=True)
    state_rank = fields.Integer(compute='_compute_state_rank', store=True)
    done_on = fields.Datetime(string="Done on", readonly=True)

    @api.depends('state')
    def _compute_state_rank(self):
        for task in self:
            task.state_rank = 0 if task.state == 'open' else 1

    @api.model_create_multi
    def create(self, vals_list):
        Users = self.env['res.users']
        if not (Users._retail_chat_trusted() or self.env.user._retail_chat_everywhere()):
            raise UserError(_("Tasks are given by management and HR. Whoever receives one marks "
                              "it done in My Tasks."))
        for vals in vals_list:
            if not self.env.su:
                vals['assigned_by_id'] = self.env.uid
            Users._retail_check_chat_partners(
                Users.browse(vals.get('user_id')).partner_id)
        tasks = super().create(vals_list)
        Board = self.env['retail.task.board'].sudo()
        for task in tasks:
            task.message_subscribe(partner_ids=(task.user_id | task.assigned_by_id).partner_id.ids)
            body = _("%(by)s gave you a task: %(name)s", by=task.assigned_by_id.name,
                     name=task.name)
            task.message_post(body=body, partner_ids=task.user_id.partner_id.ids,
                              message_type='comment', subtype_xmlid='mail.mt_comment')
            # At once, in the chat, with a phone notification: a task is news the moment it is
            # given, not at the next reminder run.
            Board._retail_chat(task.user_id, body, push={
                'title': _("Retail Chain · a new task"), 'body': task.name,
                'action': 'ar_hr.action_retail_assigned_task'})
            Board._retail_task_told(task.user_id, 'assigned_tasks')
        return tasks

    def write(self, vals):
        # Who gave it and where it stands change through the buttons; what it asks for, by whoever
        # gave it. The person given a task rewrote its giver, its name and cancelled it.
        if not self.env.su:
            if {'assigned_by_id', 'state', 'done_on'} & set(vals):
                raise UserError(_("A task is closed or cancelled with its own buttons."))
            if {'name', 'description', 'user_id', 'date_deadline'} & set(vals) and any(
                    task.assigned_by_id != self.env.user for task in self) \
                    and not self.env['res.users']._retail_chat_trusted():
                raise UserError(_("Only whoever gave the task changes what it asks for."))
        if 'user_id' in vals:
            Users = self.env['res.users']
            Users._retail_check_chat_partners(Users.browse(vals['user_id']).partner_id)
        return super().write(vals)

    def action_done(self):
        for task in self:
            if self.env.user not in (task.user_id | task.assigned_by_id) \
                    and not self.env['res.users']._retail_chat_trusted():
                raise UserError(_("Only the person given the task, or whoever gave it, closes it."))
        self.filtered(lambda t: t.state == 'open').sudo().write(
            {'state': 'done', 'done_on': fields.Datetime.now()})
        return True

    def action_cancel(self):
        for task in self:
            if self.env.user != task.assigned_by_id \
                    and not self.env['res.users']._retail_chat_trusted():
                raise UserError(_("Only whoever gave the task can cancel it."))
        self.filtered(lambda t: t.state == 'open').sudo().write({'state': 'cancelled'})
        return True


class RetailTaskBoardAssigned(models.AbstractModel):
    _inherit = 'retail.task.board'

    @api.model
    def _retail_tasks(self):
        tasks = super()._retail_tasks()
        tasks.append(self._task(
            'assigned_tasks', _("Tasks given to you"), 'retail.assigned.task',
            [('user_id', '=', self.env.uid), ('state', '=', 'open')], 'fa-tasks', sequence=3,
            action='ar_hr.action_retail_assigned_task', context={'search_default_mine': 1}))
        return tasks

    @api.model
    def _retail_task_guides(self):
        guides = super()._retail_task_guides()
        guides['assigned_tasks'] = self._guide(
            _("Work management or HR gave you by name, with what it asks for."),
            [_("Open each task and read what it asks for and by when."),
             _("Do it, then press “Mark Done”.")],
            _("It leaves this list once you mark it done, or whoever gave it cancels it."))
        return guides
