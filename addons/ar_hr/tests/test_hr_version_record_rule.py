from odoo.tests import new_test_user, tagged

from odoo.addons.ar_hr.tests.common import RetailHrCase

TEAM_LEADER = 'ar_hr.group_team_leader'


@tagged('post_install', '-at_install')
class TestHrVersionRecordRule(RetailHrCase):
    """hr.employee delegates several fields (name, department, job...) from hr.version, but hr's
    own row-level rules on hr.version only filter by company -- a no-op in this single-company
    project -- and by hr.group_hr_manager. Without a matching rule here, a Team Leader
    could call env['hr.version'].search([]) directly and read every employee's
    contract-version record company-wide, sidestepping the hierarchy restriction entirely, no
    matter how tightly hr.employee itself ends up scoped.
    """

    def _user_with_employee(self, login, group):
        user = new_test_user(self.env, login=login, groups=group)
        employee = self._create_employee(name=login, user_id=user.id)
        return user, employee

    def _visible_versions(self, user):
        # hr.version orders by date_version, which carries groups="hr.group_hr_user" -- an implicit
        # ORDER BY on an unordered search would 500 for anyone outside that group before the
        # row-level rule even gets a say. Ordering by id sidesteps that unrelated trap so this test
        # actually exercises the record rule rather than hr's default sort field.
        return self.env['hr.version'].with_user(user).search([], order='id')

    def test_team_leader_sees_only_direct_reports_on_hr_version(self):
        leader_user, leader_employee = self._user_with_employee('rc_v_tl', TEAM_LEADER)
        report = self._create_employee(name="Report", parent_id=leader_employee.id)
        stranger = self._create_employee(name="Stranger")

        visible = self._visible_versions(leader_user)

        self.assertIn(report.version_id, visible)
        self.assertNotIn(stranger.version_id, visible)

    def test_team_leader_cannot_enumerate_the_whole_company_on_hr_version(self):
        leader_user, _leader_employee = self._user_with_employee('rc_v_tl_all', TEAM_LEADER)
        total_versions = self.env['hr.version'].search_count([])
        self.assertLess(
            self.env['hr.version'].with_user(leader_user).search_count([]),
            total_versions,
        )
