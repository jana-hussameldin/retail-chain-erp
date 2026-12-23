from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from odoo.addons.ar_hr.tests.common import RetailHrCase

TEAM_LEADER = 'ar_hr.group_team_leader'
FINANCE_MANAGER = 'ar_hr.group_finance_manager'
CEO = 'ar_hr.group_ceo'
HR_MANAGER = 'hr.group_hr_manager'

SALARY_FIELDS = ('wage', 'contract_wage')


@tagged('post_install', '-at_install')
class TestSecurityGroups(RetailHrCase):
    """Model-level half of the security matrix. Record rules come next."""

    def _user(self, login, group):
        return new_test_user(self.env, login=login, groups=group)

    def _visible_fields(self, user):
        return self.env['hr.employee'].with_user(user).fields_get()

    def test_a_team_leader_is_not_an_hr_officer(self):
        """Reaching employee data must not smuggle in Odoo's blanket HR access."""
        self.assertFalse(self._user('rc_tl_hr', TEAM_LEADER).has_group('hr.group_hr_user'))

    def test_team_leader_can_read_an_employee(self):
        """The group carries model-level read access, which the record rule then narrows.

        The employee has to actually report to the leader for that rule to admit them. Reading
        one who does not is the hole closed by moving the rule to `parent_id in user.employee_id.ids`
        -- test_unlinked_user_leak.py guards that side, so asserting it here too would contradict it.
        """
        leader = self._user('rc_tl_read', TEAM_LEADER)
        leader_employee = self._create_employee(name="Reading Leader")
        leader_employee.user_id = leader
        employee = self._create_employee(parent_id=leader_employee.id)
        self.env.flush_all()

        self.assertTrue(employee.with_user(leader).name)

    def test_team_leader_cannot_see_salary(self):
        """The one line of the matrix that must never regress."""
        visible = self._visible_fields(self._user('rc_tl_wage', TEAM_LEADER))
        for fname in SALARY_FIELDS:
            with self.subTest(field=fname):
                self.assertNotIn(fname, visible)

    def test_ceo_sees_every_field_including_salary(self):
        """The CEO dashboard needs the full picture. Visibility is granted per field (see
        grant_ceo_read_access in hr_version.py), not by joining hr.group_hr_manager -- joining
        that group would also pull in its own write/unlink grant, which this role must never have."""
        visible = self._visible_fields(self._user('rc_ceo_full', CEO))
        for fname in SALARY_FIELDS + ('identification_id', 'ssnid', 'private_street', 'marital', 'grade_id'):
            with self.subTest(field=fname):
                self.assertIn(fname, visible)

    def test_ceo_reads_the_actual_salary_value(self):
        employee = self._create_employee()
        employee.sudo().wage = 15000
        value = employee.with_user(self._user('rc_ceo_value', CEO)).wage
        self.assertEqual(value, 15000)

    def test_ceo_is_not_a_member_of_either_hr_group(self):
        """The mechanism must never rely on group membership, since that would also grant
        hr.group_hr_manager's own write/unlink rows regardless of what group_ceo's ACL says."""
        ceo = self._user('rc_ceo_groups', CEO)
        self.assertFalse(ceo.has_group('hr.group_hr_user'))
        self.assertFalse(ceo.has_group('hr.group_hr_manager'))

    def test_ceo_cannot_unlink_employees(self):
        employee = self._create_employee()
        with self.assertRaises(AccessError):
            employee.with_user(self._user('rc_ceo_unlink', CEO)).unlink()

    def test_hr_manager_sees_salary(self):
        visible = self._visible_fields(self._user('rc_hrm_wage', HR_MANAGER))
        for fname in SALARY_FIELDS:
            with self.subTest(field=fname):
                self.assertIn(fname, visible)

    def test_read_only_roles_cannot_edit_employees(self):
        employee = self._create_employee()
        for login, group in (
            ('rc_tl_write', TEAM_LEADER),
            ('rc_fin_write', FINANCE_MANAGER),
            ('rc_ceo_write', CEO),
        ):
            with self.subTest(group=group):
                with self.assertRaises(AccessError):
                    employee.with_user(self._user(login, group)).write({'color': 3})

    def test_finance_manager_and_ceo_can_read_employees(self):
        employee = self._create_employee()
        for login, group in (('rc_fin_read', FINANCE_MANAGER), ('rc_ceo_read', CEO)):
            with self.subTest(group=group):
                self.assertTrue(employee.with_user(self._user(login, group)).name)

    def test_finance_manager_sees_salary_fields(self):
        """The whole point of the role: unlike Team Leader, Finance Manager
        must see wage and contract_wage."""
        visible = self._visible_fields(self._user('rc_fin_wage', FINANCE_MANAGER))
        for fname in SALARY_FIELDS:
            with self.subTest(field=fname):
                self.assertIn(fname, visible)

    def test_finance_manager_reads_the_actual_salary_value(self):
        employee = self._create_employee()
        employee.sudo().wage = 12500
        value = employee.with_user(self._user('rc_fin_value', FINANCE_MANAGER)).wage
        self.assertEqual(value, 12500)

    def test_finance_manager_does_not_see_personal_fields(self):
        """The grant is scoped to wage/contract_wage only (see grant_finance_manager_wage_access
        in hr_version.py) -- it must never widen into a second CEO-style blanket read grant."""
        visible = self._visible_fields(self._user('rc_fin_personal', FINANCE_MANAGER))
        for fname in ('identification_id', 'ssnid', 'private_street', 'grade_id', 'hire_date'):
            with self.subTest(field=fname):
                self.assertNotIn(fname, visible)

    def test_finance_manager_is_not_a_member_of_either_hr_group(self):
        """Same requirement as the CEO: the grant must never come with hr.group_hr_manager's own
        write/unlink rows attached."""
        finance = self._user('rc_fin_groups', FINANCE_MANAGER)
        self.assertFalse(finance.has_group('hr.group_hr_user'))
        self.assertFalse(finance.has_group('hr.group_hr_manager'))

    def test_finance_manager_cannot_read_foreign_documents(self):
        employee = self._create_employee(is_foreign_worker=True)
        document = self.env['retail.foreign.document'].create({
            'employee_id': employee.id,
            'doc_type': 'residence',
        })
        with self.assertRaises(AccessError):
            document.with_user(self._user('rc_fin_doc', FINANCE_MANAGER)).read(['doc_type'])

    def test_grades_are_readable_by_every_role(self):
        grade = self.env.ref('ar_hr.grade_g7')
        for login, group in (
            ('rc_tl_grade', TEAM_LEADER),
            ('rc_fin_grade', FINANCE_MANAGER),
            ('rc_ceo_grade', CEO),
        ):
            with self.subTest(group=group):
                self.assertEqual(grade.with_user(self._user(login, group)).name, "G7")

    def test_only_hr_edits_grades(self):
        grade = self.env.ref('ar_hr.grade_g7')
        for login, group in (('rc_tl_gw', TEAM_LEADER), ('rc_ceo_gw', CEO)):
            with self.subTest(group=group):
                with self.assertRaises(AccessError):
                    grade.with_user(self._user(login, group)).write({'sequence': 99})

    def test_foreign_documents_stay_with_hr_and_the_ceo(self):
        employee = self._create_employee(is_foreign_worker=True)
        document = self.env['retail.foreign.document'].create({
            'employee_id': employee.id,
            'doc_type': 'residence',
        })
        self.assertTrue(document.with_user(self._user('rc_ceo_doc', CEO)).doc_type)
        with self.assertRaises(AccessError):
            document.with_user(self._user('rc_tl_doc', TEAM_LEADER)).read(['doc_type'])
