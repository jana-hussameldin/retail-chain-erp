"""One way to make an act wait for the General Manager.

"Any change from HR that has an effect reaches Hany Fouad, who confirms or refuses it." A model
that inherits this keeps its own buttons and its own meaning; it only says, through three hooks,
what the act is, what doing it means and what refusing it means:

    _retail_gm_summary -> the line the General Manager reads in his chat
    _retail_gm_apply -> what happens once he confirms
    _retail_gm_on_refuse(note)-> anything besides being marked refused (optional)

and calls _retail_gm_request where it used to act. The system itself (env.su) and the
approver pressing it himself act at once, as everywhere else in this project. Nothing in the
context counts as approval: a client sets any context it likes on any call, so the only ways past
the gate are env.su and the approver's own groups (res.users._retail_is_gm_approver).

_retail_gm_level decides who approves: the General Manager unless a model says otherwise
(a branch's staffing request is the operations manager's). Since HR approves its own
work, so those
models say 'hr': an HR officer's own act then happens at once, and only somebody who does not
decide HR's work (res.users._retail_decides_hr_work) still asks, and HR is asked.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError

APPROVER_GROUPS = {'gm': 'ar_hr.group_ceo', 'operations': 'ar_hr.group_operations_manager'}
GM_APPLYING_KEY = 'retail_gm_applying'


class RetailGmApprovalMixin(models.AbstractModel):
    _name = 'retail.gm.approval.mixin'
    _description = "Waits for the General Manager"

    gm_state = fields.Selection(
        [('pending', "Waiting for approval"), ('approved', "Approved"), ('refused', "Refused")],
        string="Management approval", copy=False, readonly=True, index=True)
    gm_requested_by_id = fields.Many2one('res.users', string="Sent for approval by",
                                         copy=False, readonly=True)
    gm_note = fields.Text(string="Approver's note", copy=False, readonly=True)
    gm_approver = fields.Selection([('gm', "General Manager"),
                                    ('operations', "Operations Manager"),
                                    ('hr', "HR Officer")],
                                   string="Approved by", copy=False, readonly=True)

    # Written only by the steps below, through sudo. Read-only on the form is not enough: anyone
    # who may edit the record could otherwise put it in the approver's list over RPC, naming any
    # HR officer as the one who asked and so the one the approval then acts as.
    _GM_FIELDS = ('gm_state', 'gm_requested_by_id', 'gm_note', 'gm_approver')

    def _retail_gm_refuse_fields(self, names):
        raise UserError(_(
            "%(fields)s change only through the approval buttons, never by editing the record.",
            fields=", ".join(self._fields[name].string for name in names)))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                touched = [name for name in self._GM_FIELDS if vals.get(name)]
                if touched:
                    self._retail_gm_refuse_fields(touched)
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            touched = [name for name in self._GM_FIELDS if name in vals]
            if touched:
                self._retail_gm_refuse_fields(touched)
        return super().write(vals)

    # ------------------------------------------------------------------ the model's own answers

    def _retail_gm_summary(self):
        return self.display_name

    def _retail_gm_apply(self):
        raise NotImplementedError

    def _retail_gm_on_refuse(self, note):
        """Nothing by default: the record is marked refused and the sender told."""

    def _retail_gm_level(self):
        return 'gm'

    # ------------------------------------------------------------------ asking

    def _retail_gm_user_approves(self, level):
        """Whether the current user signs at this level. The watch-only owner holds the CEO group
        to read, not to approve, so no level is his."""
        user = self.env.user
        if self.env.su or user._is_system():
            return True
        if level == 'gm':
            return user._retail_is_gm_approver()
        if level == 'hr':
            return user._retail_decides_hr_work()
        return user.has_group(APPROVER_GROUPS[level]) and not user._retail_is_watch_only()

    def _retail_gm_approver_users(self, level):
        """Who is asked at this level: the General Manager, the operations manager, or every HR
        officer who decides HR's work -- not one holding the group only to watch, who could not
        approve it, nor the person whose own pay or file it is, who may not."""
        Users = self.env['res.users']
        if level == 'gm':
            return Users._retail_general_managers()
        if level == 'operations':
            return Users._retail_operations_managers()
        about = self.sudo().employee_id if 'employee_id' in self._fields else None
        return self.env['retail.task.board']._retail_hr_deciders(about)

    def _retail_gm_applying(self):
        """Whether these records are being applied by action_retail_gm_approve right now.

        Kept on the cursor, which no RPC call can reach, rather than in the context, which any
        client sets at will; and it survives with_user, which an act that runs as the HR
        officer who asked (a violation's deduction) needs.
        """
        applying = self.env.cr.cache.get(GM_APPLYING_KEY)
        return bool(self) and bool(applying) and all(
            (record._name, record.id) in applying for record in self)

    def _retail_gm_decides_now(self):
        """The system, the approver himself, or his approval being applied."""
        if self.env.su or self._retail_gm_applying():
            return True
        return all(self._retail_gm_user_approves(record._retail_gm_level())
                   for record in self)

    def _retail_gm_request(self, action=None, key=None):
        """Mark these as waiting and tell whoever approves them, at once."""
        Board = self.env['retail.task.board'].sudo()
        for record in self:
            level = record._retail_gm_level()
            record.sudo().write({'gm_state': 'pending', 'gm_note': False, 'gm_approver': level,
                                 'gm_requested_by_id': self.env.uid})
            # Never the person asking: at HR's level he may be an HR officer himself.
            approvers = record._retail_gm_approver_users(level) - self.env.user
            body = _("%(who)s asks for your approval: %(what)s", who=self.env.user.name,
                     what=record._retail_gm_summary())
            for approver in approvers:
                Board._retail_chat(approver, body, push={
                    'title': _("Retail Chain · waiting for your approval"), 'body': body,
                    'action': action})
                if key:
                    Board._retail_task_told(approver, key)
        return True

    # ------------------------------------------------------------------ deciding

    def _retail_gm_check_approver(self):
        for record in self:
            if not self._retail_gm_user_approves(
                    record.gm_approver or record._retail_gm_level()):
                raise UserError(_("Only the %(who)s approves this.", who=dict(
                    self._fields['gm_approver']._description_selection(self.env)).get(
                    record.gm_approver or record._retail_gm_level())))

    def action_retail_gm_approve(self):
        waiting = self.filtered(lambda r: r.gm_state == 'pending')
        waiting._retail_gm_check_approver()
        # sudo for the act itself: who may approve was just checked, and the approver reads these
        # records without holding write on them. The user stays the approver (sudo keeps it).
        # The context key is only a marker for the models that still read it; it is never
        # authority here (see _retail_gm_applying).
        cache = self.env.cr.cache
        before = cache.get(GM_APPLYING_KEY) or frozenset()
        cache[GM_APPLYING_KEY] = before | {(r._name, r.id) for r in waiting}
        try:
            waiting.sudo().with_context(retail_gm_approving=True)._retail_gm_apply()
        finally:
            cache[GM_APPLYING_KEY] = before
        waiting.sudo().write({'gm_state': 'approved'})
        return True

    def action_retail_gm_refuse(self):
        waiting = self.filtered(lambda r: r.gm_state == 'pending')
        waiting._retail_gm_check_approver()
        return self.env['retail.gm.refuse.wizard'].sudo(False)._open_for_approver(waiting)

    def _retail_gm_refuse(self, note):
        waiting = self.filtered(lambda r: r.gm_state == 'pending')
        waiting._retail_gm_check_approver()
        waiting.sudo().write({'gm_state': 'refused', 'gm_note': note or False})
        waiting.sudo()._retail_gm_on_refuse(note)
        Wizard = self.env['retail.gm.refuse.wizard']
        for record in waiting:
            Wizard._tell_requester(record.gm_requested_by_id, record._retail_gm_summary(),
                                   note)
