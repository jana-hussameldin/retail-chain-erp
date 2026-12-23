"""Opening a position went to management after HR, and is HR's own since
. A request management was asked about before then is still theirs to confirm."""
from odoo import _, models
from odoo.exceptions import UserError


class RetailStaffingRequestGm(models.Model):
    _name = 'retail.staffing.request'
    _inherit = ['retail.staffing.request', 'retail.gm.approval.mixin']
    _retail_guarded_fields = ('state', 'decided_by', 'decided_on', 'requested_by',
                                  'gm_state', 'gm_approver', 'gm_requested_by_id', 'gm_note')

    def write(self, vals):
        # HR may send a draft straight to management, so a waiting request can still be a draft:
        # what the approver was asked to confirm is fixed from the moment he was asked.
        if not self.env.su and set(self._retail_locked_after_draft) & set(vals) \
                and any(request.gm_state == 'pending' for request in self):
            raise UserError(_("The job, branch and number asked for cannot change while "
                              "management is asked to approve them."))
        return super().write(vals)

    def _is_hr(self):
        # The approver's confirmation applies under sudo after the mixin checked who he is.
        return super()._is_hr() or self.env.su or self._retail_gm_applying()

    def _retail_gm_level(self):
        # HR approves a staffing request. A branch's went to the operations manager, who has left,
        # and waited on nobody.
        return 'hr'

    def _retail_gm_summary(self):
        return _("opening %(name)s", name=self.display_name)

    def action_approve(self):
        if self._retail_gm_decides_now():
            return super().action_approve()
        self._check_hr()
        waiting = self.filtered(lambda r: r.state == 'draft')
        # The told key has to be the My Tasks key, or the reminder announces it a second time.
        for level in set(waiting.mapped(lambda r: r._retail_gm_level())):
            waiting.filtered(lambda r: r._retail_gm_level() == level)._retail_gm_request(
                key='gm_staffing_%s' % level)
        return True

    def _retail_gm_apply(self):
        self.action_approve()

    def action_reset(self):
        # Back to draft withdraws the question too: otherwise the approver's button stays live on
        # a request that can now change, and confirms numbers HR never reviewed.
        withdrawn = self.filtered(
            lambda r: r.state == 'refused' and r.gm_state == 'pending')
        result = super().action_reset()
        withdrawn.sudo().write({'gm_state': False, 'gm_approver': False,
                                'gm_requested_by_id': False, 'gm_note': False})
        return result
