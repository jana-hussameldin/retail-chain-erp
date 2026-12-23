from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from odoo.addons.ar_hr.tests.common import RetailHrCase

TEAM_LEADER = 'ar_hr.group_team_leader'


@tagged('post_install', '-at_install')
class TestHrEmployeeRecordRule(RetailHrCase):
    """Row-level security on hr.employee itself -- the model every view and every piece of code
    actually browses. hr ships a global rule here (hr_employee_comp_rule) that, in a single
    company, reduces to "always true" through its company_id branch; ir.rule combines global
    rules with AND against the OR of a user's group-scoped rules (odoo/addons/base/models/
    ir_rule.py `_compute_domain`), so that always-true global rule cannot drown out ours -- it
    simply drops out of the AND, leaving our rule as the real restriction.
    """

    def _user_with_employee(self, login, group, **employee_values):
        user = new_test_user(self.env, login=login, groups=group)
        employee = self._create_employee(name=login, user_id=user.id, **employee_values)
        return user, employee

    def _visible_to(self, user):
        return self.env['hr.employee'].with_user(user).search([], order='id')

    def test_team_leader_sees_direct_reports_only(self):
        leader_user, leader_employee = self._user_with_employee('rc_e_tl', TEAM_LEADER)
        report = self._create_employee(name="Report", parent_id=leader_employee.id)
        unrelated = self._create_employee(name="Unrelated")

        visible = self._visible_to(leader_user)

        self.assertIn(report, visible)
        self.assertNotIn(unrelated, visible)

    def test_team_leader_does_not_see_their_own_manager(self):
        """parent_id points up the chain, not down -- a Team Leader's own boss is not their
        report, and the rule must not accidentally make the relationship symmetric."""
        leader_user, leader_employee = self._user_with_employee('rc_e_tl_up', TEAM_LEADER)
        boss = self._create_employee(name="Boss")
        leader_employee.parent_id = boss.id
        self.env.flush_all()

        self.assertNotIn(boss, self._visible_to(leader_user))

    def test_plain_internal_user_reads_no_private_field(self):
        """Without one of the five roles, hr.employee's own _search override never raises for
        lack of model access -- it quietly falls back to hr.employee.public's ids instead (see
        hr/models/hr_employee.py `_search`), so search alone always "succeeds" for any internal
        user. The actual boundary shows up the moment a private field, ungranted to any of our
        groups, is read: hire_date lives only on hr.employee (hr.employee.public never got it),
        so it is unreachable through the public fallback and raises instead of returning None."""
        plain_user = new_test_user(self.env, login='rc_e_plain')
        employee = self._create_employee()

        found = self.env['hr.employee'].with_user(plain_user).search([('id', '=', employee.id)])
        self.assertEqual(found, employee, "the public fallback still finds the record by name/department")

        with self.assertRaises(AccessError):
            found.hire_date

    def test_hr_who_is_also_a_team_leader_still_sees_everyone(self):
        """The administrator holds every role and read no employee at all: a supervision
        rule narrowed him and HR's own group had no rule on the model to open it back."""
        user = new_test_user(self.env, login='rc_e_hr_dm',
                             groups=f'hr.group_hr_user,{TEAM_LEADER}')
        outsider = self._create_employee(name="Outsider")

        self.assertIn(outsider, self._visible_to(user))

    def test_ceo_and_finance_manager_who_also_supervise_still_see_everyone(self):
        outsider = self._create_employee(name="Outsider")
        for login, role in (('rc_e_ceo_dm', 'ar_hr.group_ceo'),
                            ('rc_e_fin_dm', 'ar_hr.group_finance_manager')):
            with self.subTest(role=role):
                user = new_test_user(self.env, login=login, groups=f'{role},{TEAM_LEADER}')
                self.assertIn(outsider, self._visible_to(user))
