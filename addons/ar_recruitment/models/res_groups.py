from odoo import api, models


class ResGroups(models.Model):
    """Backfills the recruitment groups onto whoever already held HR's own groups.

    THE TRAP, PAID FOR ONCE ALREADY IN THIS PROJECT
    ------------------------------------------------
    Adding a group to implied_ids (security/retail_recruitment_security.xml) only cascades
    onto a user the moment their OWN group_ids is next written to -- Odoo does not walk back over
    every existing member of the implying group and add the newly-implied one. That is exactly
    backwards from what a "confirmed with the user" HR-access fix needs: every real HR account
    here was created long before ar_recruitment existed, so the implied_ids record alone reached
    nobody who was already logged in, including the owner's own account. The four tests this
    module shipped with all created a FRESH user with the group already in the create call,
    which exercises the one path that already worked and never the one that did not.
    """
    _inherit = 'res.groups'

    @api.model
    def _retail_backfill_recruitment_access(self):
        pairs = (
            ('hr.group_hr_manager', 'hr_recruitment.group_hr_recruitment_manager'),
            ('hr.group_hr_user', 'hr_recruitment.group_hr_recruitment_user'),
            # The operations manager, by the owner's decision of his dashboard said "the recruitment
            # figures are not available to you" because the cards are built with the viewer's own
            # rights, and he held none of hr_recruitment's groups.
            ('ar_hr.group_operations_manager', 'hr_recruitment.group_hr_recruitment_user'),
        )
        for hr_group_ref, recruitment_group_ref in pairs:
            hr_group = self.env.ref(hr_group_ref, raise_if_not_found=False)
            recruitment_group = self.env.ref(recruitment_group_ref, raise_if_not_found=False)
            if hr_group and recruitment_group:
                hr_group.sudo().user_ids.write({'group_ids': [(4, recruitment_group.id)]})
