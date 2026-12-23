"""Who decides a person's requests: HR for the branches, the direct manager for head office, the
General Manager for whoever runs a branch."""
from unittest.mock import patch

from odoo.tests import new_test_user, tagged

from odoo.addons.ar_hr.tests.common import RetailHrCase


@tagged('post_install', '-at_install')
class TestRequestDecider(RetailHrCase):

    def setUp(self):
        super().setUp()
        self.branch = self.env['hr.department'].create({
            'name': "Decider Branch", 'parent_id': self.env.ref('ar_hr.branches_department').id})
        self.section = self.env['hr.department'].create(
            {'name': "Decider Tills", 'parent_id': self.branch.id})
        self.head_office = self.env['hr.department'].create({'name': "Decider Head Office"})
        self.manager = self._create_employee(name="Decider Manager", department_id=self.branch.id)
        self.branch.manager_id = self.manager

    def _assert_hr_decides(self, employee):
        self.assertTrue(employee._retail_requests_go_to_hr(), employee.name)
        self.assertFalse(employee._retail_request_decider(), employee.name)

    def test_branch_staff_are_decided_by_hr(self):
        job = self.env['hr.job'].create({'name': "مشرف صاله decider"})
        self._assert_hr_decides(self._create_employee(
            name="Decider Cashier", department_id=self.section.id, parent_id=self.manager.id))
        self._assert_hr_decides(self._create_employee(
            name="Decider Clerk", department_id=self.branch.id))
        self._assert_hr_decides(self._create_employee(
            name="Decider Supervisor", department_id=self.section.id, job_id=job.id))

    def test_a_branch_with_no_manager_is_no_different(self):
        self.branch.manager_id = False
        self._assert_hr_decides(self._create_employee(
            name="Decider Unmanaged", department_id=self.branch.id))

    def test_head_office_keeps_the_direct_manager(self):
        boss = self._create_employee(name="Decider Boss", department_id=self.head_office.id)
        person = self._create_employee(
            name="Decider Office Person", department_id=self.head_office.id, parent_id=boss.id)
        self.assertFalse(person._retail_requests_go_to_hr())
        self.assertEqual(person._retail_request_decider(), boss)

        person.retail_requests_to_hr = True
        self._assert_hr_decides(person)

    def test_a_branch_managers_own_request_goes_to_the_general_manager(self):
        """"""
        gm_user = new_test_user(self.env, login='rc_decider_gm',
                                groups='base.group_user,ar_hr.group_ceo')
        gm = self._create_employee(name="Decider GM", department_id=self.head_office.id,
                                   user_id=gm_user.id)
        with patch.object(type(self.env['res.users']), '_retail_general_managers',
                          lambda users: gm_user):
            self.assertFalse(self.manager._retail_requests_go_to_hr())
            self.assertEqual(self.manager._retail_request_decider(), gm)

    def test_with_no_general_manager_yet_it_goes_to_his_own_manager(self):
        above = self._create_employee(name="Decider Above", department_id=self.head_office.id)
        self.manager.parent_id = above
        with patch.object(type(self.env['res.users']), '_retail_general_managers',
                          lambda users: self.env['res.users']):
            self.assertEqual(self.manager._retail_request_decider(), above)
