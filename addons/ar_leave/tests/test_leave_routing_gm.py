"""A branch manager's own leave is the General Manager's, and the GM's own is HR's -- whoever the GM is at the time, not whoever he was at install."""
from datetime import date, timedelta

from lxml import etree

from odoo.tests import new_test_user, tagged

from .common import RetailLeaveCase


@tagged('post_install', '-at_install')
class TestLeaveRoutingGeneralManager(RetailLeaveCase):

    def setUp(self):
        super().setUp()
        # Nobody in the database stands in for the GM these tests appoint.
        ceo = self.env.ref('ar_hr.group_ceo')
        sitting = self.env['res.users']._retail_general_managers()
        if sitting:
            ceo.write({'user_ids': [(3, user.id) for user in sitting]})
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("GM Route Branch", parent_id=root.id)
        self.office = self._department("GM Route Office")
        self.manager = self._employee("GM Route Manager", department_id=self.branch.id)
        self.manager.user_id = new_test_user(self.env, login='rc_gmroute_bm',
                                             groups='base.group_user')
        self.branch.manager_id = self.manager
        self.above = self._employee("GM Route Above", department_id=self.office.id)
        self.above.user_id = new_test_user(self.env, login='rc_gmroute_above',
                                           groups='base.group_user')
        self.manager.parent_id = self.above

    def _appoint_gm(self, login='rc_gmroute_gm'):
        return new_test_user(self.env, login=login, groups='ar_hr.group_ceo')

    def test_appointing_the_gm_later_reroutes_branch_managers(self):
        self.assertEqual(self.manager.leave_manager_id, self.above.user_id,
                         "with no GM it falls back to the person above")
        gm = self._appoint_gm()
        self.assertEqual(self.manager.leave_manager_id, gm)

    def test_a_gm_with_no_employee_record_is_still_the_approver(self):
        gm = self._appoint_gm()
        self.assertFalse(gm.employee_ids)
        self.assertEqual(self.manager.leave_manager_id, gm)

    def test_the_flag_does_not_take_a_branch_managers_leave_from_the_gm(self):
        gm = self._appoint_gm()
        self.manager.retail_requests_to_hr = True
        self.assertEqual(self.manager.leave_manager_id, gm)
        self.assertFalse(self.manager._retail_leave_goes_to_hr())

    def test_removing_the_gm_moves_it_back(self):
        gm = self._appoint_gm()
        self.env.ref('ar_hr.group_ceo').write({'user_ids': [(3, gm.id)]})
        self.assertEqual(self.manager.leave_manager_id, self.above.user_id)

    def test_the_watch_only_owner_is_never_the_leave_approver(self):
        watch = self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False)
        if not watch:
            self.skipTest("retail_dashboard is not installed")
        owner = new_test_user(self.env, login='rc_gmroute_owner', groups='ar_hr.group_ceo')
        owner.write({'group_ids': [(4, watch.id)]})
        self.env['hr.employee']._retail_reroute_leave()
        self.assertNotEqual(self.manager.leave_manager_id, owner)

    def test_the_gms_own_leave_goes_to_hr_whoever_is_above_him(self):
        gm = self._appoint_gm()
        gm_employee = self._employee("GM Route GM", department_id=self.office.id,
                                     parent_id=self.above.id,
                                     hire_date=date.today() - timedelta(days=800))
        gm_employee.user_id = gm
        self.assertFalse(gm_employee.leave_manager_id)
        self.assertTrue(gm_employee._retail_leave_goes_to_hr())

        hr = new_test_user(self.env, login='rc_gmroute_hr', groups='hr.group_hr_user')
        start = date.today() + timedelta(days=14)
        start += timedelta(days=(0 - start.weekday()) % 7)
        leave = self.env['hr.leave'].with_user(gm).create({
            'employee_id': gm_employee.id,
            'holiday_status_id': self.env.ref('ar_leave.leave_type_annual').id,
            'request_date_from': start, 'request_date_to': start})
        self.assertIn(hr, leave.activity_ids.user_id)
        self.assertNotIn(self.above.user_id, leave.activity_ids.user_id)
        self.assertTrue(leave.with_user(hr).can_validate)


@tagged('post_install', '-at_install')
class TestLeaveFormsForManagement(RetailLeaveCase):

    def _arch(self, model, user, view_type='form'):
        views = self.env[model].with_user(user).get_views([(False, view_type)])
        return etree.fromstring(views['views'][view_type]['arch'])

    def test_the_gm_and_senior_management_see_the_annual_leave_tab(self):
        for group in ('ar_hr.group_ceo', 'ar_hr.group_executive_viewer'):
            user = new_test_user(self.env, login='rc_tab_%s' % group.split('.')[1],
                                 groups='base.group_user,%s' % group)
            with self.subTest(group=group):
                arch = self._arch('hr.employee', user)
                self.assertTrue(arch.xpath("//page[@name='retail_annual_leave']"))

    def test_a_team_leader_does_not(self):
        user = new_test_user(self.env, login='rc_tab_leader',
                             groups='base.group_user,ar_hr.group_team_leader')
        arch = self._arch('hr.employee', user)
        self.assertFalse(arch.xpath("//page[@name='retail_annual_leave']"))

    def test_only_hr_is_offered_the_carryover_decision(self):
        gm = new_test_user(self.env, login='rc_carry_gm', groups='base.group_user,ar_hr.group_ceo')
        hr = new_test_user(self.env, login='rc_carry_hr', groups='hr.group_hr_user')
        decide = "//button[@name='action_decide']"
        self.assertFalse(self._arch('retail.leave.carryover', gm).xpath(decide))
        self.assertTrue(self._arch('retail.leave.carryover', hr).xpath(decide))
