from odoo.tests import tagged

from odoo.addons.ar_hr.tests.common import RetailHrCase


@tagged('post_install', '-at_install')
class TestRolePrivileges(RetailHrCase):
    """Roles that a person may hold together must not share a res.groups.privilege.

    WHY THIS IS NOT A TEST ABOUT write
    ------------------------------------
    The model keeps whatever groups it is given; a write of three groups stores three. The loss
    happens in the user form: res_user_group_ids_field.js builds ONE selection field per
    privilege, listing that privilege's groups as its options. A selection holds one value, so
    opening a user who holds two groups of the same privilege and pressing save writes one and
    drops the other -- with no warning, because as far as the widget is concerned the field had
    one value all along.

    So what is asserted here is the condition the widget imposes: a user's roles have to be
    representable in that form. Two groups of one privilege are representable only if one implies
    the other: a ladder, where holding the higher one already grants the lower. Anything else
    sharing a privilege is a role silently deleted the first time somebody edits that user in
    Settings.
    """

    ORTHOGONAL_ROLES = [
        'ar_hr.group_operations_manager',
        'ar_payroll.group_branch_accountant',
        'ar_attendance.group_device_administrator',
    ]

    def _groups(self, xmlids):
        found = self.env['res.groups'].browse()
        for xmlid in xmlids:
            group = self.env.ref(xmlid, raise_if_not_found=False)
            if group:
                found |= group
        return found

    def _unrepresentable(self, user):
        """The groups this user holds that the Settings form would have to drop to save them.

        One selection per privilege, one value per selection: everything beyond the first group
        of a privilege is lost, unless the groups form an implication chain and the widget is
        therefore showing the one that grants the others.
        """
        lost = self.env['res.groups'].browse()
        held = user.group_ids.filtered('privilege_id')
        for privilege in held.privilege_id:
            sharing = held.filtered(lambda g, p=privilege: g.privilege_id == p)
            if len(sharing) < 2:
                continue
            # A group that already grants every other one of this privilege is what the widget
            # would show, and saving it gives the rest back by implication. Nothing is lost then.
            covering = sharing.filtered(lambda g, s=sharing: not (s - g.all_implied_ids))
            if covering:
                lost |= sharing - covering - covering.all_implied_ids
            else:
                # No group covers the others, so the selection keeps one and the rest go. Which
                # one survives is the widget's choice, so all of them are reported as at risk.
                lost |= sharing
        return lost

    def test_roles_a_person_may_hold_together_survive_the_user_form(self):
        """The real case: one person is the operations manager, the branch accountant and the
        device administrator, which is how this system is staffed today. None of the three
        implies another, so a shared privilege means the form can keep exactly one."""
        roles = self._groups(self.ORTHOGONAL_ROLES)
        user = self.env['res.users'].create({
            'name': "Three Hats", 'login': 'privilege.three.hats',
            'group_ids': [(6, 0, roles.ids)],
        })

        lost = self._unrepresentable(user)

        self.assertFalse(
            lost,
            "%s share one privilege and none of them implies another, so the user form shows "
            "them as a single selection: saving this user keeps one of %s and silently drops "
            "the rest." % (roles.mapped('name'), lost.mapped('name')))

    def test_no_privilege_anywhere_holds_roles_that_do_not_imply_each_other(self):
        """The same fault, looked for everywhere rather than in the five groups that exposed it.

        Any privilege of ours holding two groups where neither grants the other has the same
        silent deletion waiting in it.
        """
        ours = self.env['res.groups'].search([('privilege_id', '!=', False)]).filtered(
            lambda g: any(xmlid.startswith(('ar_hr.', 'ar_attendance.', 'ar_payroll.',
                                            'ar_travel.', 'ar_expense_approval.',
                                            'ar_branch_management.'))
                          for xmlid in g.get_external_id().values() if xmlid))

        clashing = {}
        for privilege in ours.privilege_id:
            sharing = ours.filtered(lambda g, p=privilege: g.privilege_id == p)
            if len(sharing) < 2:
                continue
            if not sharing.filtered(lambda g, s=sharing: not (s - g - g.all_implied_ids)):
                clashing[privilege.name] = sharing.mapped('name')

        self.assertFalse(clashing, "privileges holding roles that do not imply one another: %s"
                                   % clashing)
