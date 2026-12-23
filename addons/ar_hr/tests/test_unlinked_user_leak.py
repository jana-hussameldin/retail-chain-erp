import re

from odoo.tests import tagged

from odoo.addons.ar_hr.tests.common import RetailHrCase


@tagged('post_install', '-at_install')
class TestUnlinkedSupervisorSeesNobody(RetailHrCase):
    """A supervision group held by a user with no employee record must grant nothing.

    This is not hypothetical. The team leader rules read `parent_id = user.employee_id.id`, which
    for an unlinked user evaluates to `parent_id = False` and matched every employee who has no
    manager -- nine of them on the staging database, which is the opposite of "no team, no access".
    """

    def _user_in(self, group, login):
        return self.env['res.users'].create({
            'name': login,
            'login': login,
            'group_ids': [(6, 0, [
                self.env.ref('base.group_user').id,
                self.env.ref(group).id,
            ])],
        })

    def test_an_unlinked_team_leader_sees_no_employees(self):
        user = self._user_in('ar_hr.group_team_leader', 'rc_unlinked_tl')
        self.assertFalse(user.employee_id, "the point of the test is that there is no employee")
        self._create_employee(name="Has No Manager")
        self.env.flush_all()

        self.assertFalse(self.env['hr.employee'].with_user(user).search([]))

    def test_an_unlinked_team_leader_sees_no_versions(self):
        """hr.version carries the wage, so the same hole there would be worse."""
        user = self._user_in('ar_hr.group_team_leader', 'rc_unlinked_tl_v')
        self._create_employee(name="Also No Manager")
        self.env.flush_all()

        self.assertFalse(self.env['hr.version'].with_user(user).search([], order='id'))

    def test_a_linked_team_leader_still_sees_their_reports(self):
        """The fix must not cost the rule its purpose."""
        leader = self._create_employee(name="Real Leader")
        user = self._user_in('ar_hr.group_team_leader', 'rc_linked_tl')
        leader.user_id = user
        report = self._create_employee(name="Their Report", parent_id=leader.id)
        outsider = self._create_employee(name="Somebody Else")
        self.env.flush_all()

        visible = self.env['hr.employee'].with_user(user).search([])
        self.assertIn(report, visible)
        self.assertNotIn(outsider, visible)


@tagged('post_install', '-at_install')
class TestCeoCanReachWhatItMayRead(RetailHrCase):
    """Reading a field and being able to see it are separate permissions in Odoo.

    grant_ceo_read_access widens the CEO group at field level, but every one of those fields sits
    inside a page hr gates on hr.group_hr_user, so the role could read the whole employee record
    and be shown an almost empty form. The Overview tab exists to close that.
    """

    def setUp(self):
        super().setUp()
        self.ceo = self.env['res.users'].create({
            'name': "Overview CEO",
            'login': 'rc_overview_ceo',
            'group_ids': [(6, 0, [
                self.env.ref('base.group_user').id,
                self.env.ref('ar_hr.group_ceo').id,
            ])],
        })

    def _fields_on_the_ceo_form(self):
        arch = self.env['hr.employee'].with_user(self.ceo).get_view(view_type='form')['arch']
        return set(re.findall(r'name="([a-z_0-9]+)"', arch))

    def test_every_field_the_ceo_may_read_is_somewhere_on_the_form(self):
        employee = self._create_employee(name="Read By The CEO")
        self.env.flush_all()
        on_form = self._fields_on_the_ceo_form()

        readable_but_hidden = []
        for name in ('wage', 'identification_id', 'private_phone',
                     'grade_id', 'hire_date', 'employee_code'):
            try:
                employee.with_user(self.ceo)[name]
            except Exception:
                continue  # not readable, so not expected on the form either
            if name not in on_form:
                readable_but_hidden.append(name)

        self.assertFalse(
            readable_but_hidden,
            f"the CEO may read these but has nowhere to see them: {readable_but_hidden}",
        )

    def test_the_overview_tab_is_not_offered_to_everyone(self):
        """It carries the wage, so it has to be as narrow as the group that earned it."""
        leader = self.env['res.users'].create({
            'name': "Not A CEO",
            'login': 'rc_not_a_ceo',
            'group_ids': [(6, 0, [
                self.env.ref('base.group_user').id,
                self.env.ref('ar_hr.group_team_leader').id,
            ])],
        })
        arch = self.env['hr.employee'].with_user(leader).get_view(view_type='form')['arch']
        self.assertNotIn('retail_ceo_overview', arch)

    def test_the_overview_stays_read_only(self):
        """The CEO group carries no write access, so an editable widget would only fail on save."""
        arch = self.env['hr.employee'].with_user(self.ceo).get_view(view_type='form')['arch']
        overview = arch.split('retail_ceo_overview', 1)[1].split('</page>', 1)[0]
        editable = [
            field for field in re.findall(r'<field [^>]*name="([a-z_0-9]+)"[^>]*/>', overview)
            if f'name="{field}"' in overview and 'readonly="1"' not in
            overview.split(f'name="{field}"', 1)[1].split('/>', 1)[0] + f'name="{field}"'
        ]
        # currency_id is a hidden helper for the monetary widget, not something anyone edits
        self.assertFalse([f for f in editable if f != 'currency_id'], editable)
