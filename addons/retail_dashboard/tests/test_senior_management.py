"""Senior management.

The CCO follows the market and controls nothing: out of the General Manager's group, still reading
every branch's attendance, the board and the analytics, and never a wage or a national ID. The
owner, the CCO and the GM are not staff to count: out of the employee lists, the headcounts and the
payroll run, while HR still keeps their records on an entry of their own.
"""
from datetime import date
from unittest.mock import patch

from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools.safe_eval import safe_eval


@tagged('post_install', '-at_install')
class TestSeniorManagement(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Board = self.env['retail.task.board']
        self.Employee = self.env['hr.employee']
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self.env['hr.department'].create({'name': "Senior Mgmt Branch",
                                                        'parent_id': root.id})
        self.cashier = self.Employee.create({'name': "Senior Mgmt Cashier",
                                             'department_id': self.branch.id})
        self.cco_user = new_test_user(
            self.env, login='rc_senior_cco',
            groups='base.group_user,ar_hr.group_ceo,retail_dashboard.group_watch_only')
        self.cco = self.Employee.create({'name': "مدير  تجريبي للمتابعة", 'user_id': self.cco_user.id,
                                         'department_id': self.branch.id})

    # ------------------------------------------------------------------ the CCO

    def test_the_cco_leaves_the_gm_group_once_and_is_not_put_back(self):
        ceo = self.env.ref('ar_hr.group_ceo')
        gm_approver = self.env.ref('ar_expense_approval.group_expense_approver_gm')
        Board = type(self.Board)
        with patch.object(Board, 'NOT_GENERAL_MANAGER_NAMES', ("مدير تجريبي للمتابعه",)):
            self.Board._retail_assign_watch_only()
            self.assertNotIn(ceo, self.cco_user.all_group_ids)
            self.assertNotIn(gm_approver, self.cco_user.all_group_ids)
            self.assertIn(self.env.ref('ar_hr.group_executive_viewer'),
                          self.cco_user.all_group_ids, "watch-only still reads every branch")
            self.cco_user.group_ids |= ceo
            self.Board._retail_assign_watch_only()
        self.assertIn(ceo, self.cco_user.group_ids, "HR putting him back is not undone")

    def test_the_cco_drops_his_hr_role_and_my_tasks_go_with_it(self):
        """no details and no My Tasks for the CCO, once."""
        hr = self.env.ref('hr.group_hr_user')
        self.cco_user.group_ids |= hr
        Board = type(self.Board)
        self.assertFalse(self.Board._retail_is_watch_only(self.cco_user),
                         "an HR role keeps HR's tasks on his screen")
        with patch.object(Board, 'NO_OPERATIONAL_ROLE_NAMES', ("مدير تجريبي للمتابعه",)):
            self.Board._retail_drop_operational_roles()
            self.assertNotIn(hr, self.cco_user.all_group_ids)
            self.assertTrue(self.Board._retail_is_watch_only(self.cco_user))
            self.cco_user.group_ids |= hr
            self.Board._retail_drop_operational_roles()
        self.assertIn(hr, self.cco_user.group_ids, "giving it back later is not undone")

    def _viewer(self):
        return new_test_user(self.env, login='rc_senior_viewer',
                             groups='base.group_user,retail_dashboard.group_watch_only')

    def test_the_viewer_reads_every_detail_and_approves_nothing(self):
        """the owner and the CCO see every detail, wages and IDs included,
        and hold none of the General Manager's approvals."""
        viewer = self._viewer()
        Day = self.env['retail.attendance.day']
        day = Day.create({'employee_id': self.cashier.id, 'date': date(2026, 9, 10),
                          'state': 'absent', 'deduction_days': 1.5})

        self.assertIn(day, Day.with_user(viewer).search([('id', '=', day.id)]))
        self.assertTrue(self.Employee.with_user(viewer).search([('id', '=', self.cashier.id)]))
        readable = self.Employee.with_user(viewer).fields_get()
        for field in ('wage', 'identification_id', 'private_phone'):
            self.assertIn(field, readable, field)
        self.assertTrue(self.env['hr.payslip'].with_user(viewer).has_access('read'))
        cards = self.env['retail.dashboard'].with_user(viewer)._retail_overview({})['cards']
        self.assertIn('deductions', [card['key'] for card in cards])
        self.assertFalse(self.env['hr.payslip'].with_user(viewer).has_access('write'))
        self.assertFalse(viewer.has_group('ar_hr.group_ceo'), "no GM approval reaches him")

    def test_the_viewer_opens_the_board_and_the_analytics(self):
        Menu = self.env['ir.ui.menu']
        visible = Menu.with_user(self._viewer())._visible_menu_ids()
        self.assertIn(self.env.ref('retail_dashboard.menu_retail_dashboard_root').id,
                      visible)
        analytics = self.env.ref('retail_attendance_analytics.menu_analytics_overview',
                                 raise_if_not_found=False)
        if analytics:
            self.assertIn(analytics.id, visible)

    # ------------------------------------------------------------------ out of lists and counts

    def _mark(self, *names):
        # A copy of production has marked its real people already, and a name that found its person
        # is not searched again: this test's names start fresh.
        Users = self.env['res.users']
        params = self.env['ir.config_parameter'].sudo()
        params.set_param(Users.EXECUTIVES_MARKED, '')
        params.set_param(Users.EXECUTIVES_FOUND, '')
        with patch.object(type(self.env['res.users']), 'EXECUTIVE_NAMES', names):
            self.env['res.users']._retail_mark_executives()

    def test_senior_management_is_found_by_name_and_two_namesakes_are_not_guessed(self):
        twin_a = self.Employee.create({'name': "توأم الإدارة"})
        twin_b = self.Employee.create({'name': "توام الاداره"})
        self._mark("مدير تجريبي للمتابعه", "توأم الإدارة")
        self.assertTrue(self.cco.retail_is_executive)
        self.assertFalse((twin_a | twin_b).filtered('retail_is_executive'))

    def test_senior_management_is_out_of_the_lists_and_the_headcount(self):
        self._mark("مدير تجريبي للمتابعه")
        for xmlid, model in (('hr.open_view_employee_list_my', 'hr.employee'),
                             ('hr.hr_employee_public_action', 'hr.employee.public')):
            action = self.env.ref(xmlid)
            domain = safe_eval(action.domain, {'allowed_company_ids': [self.cco.company_id.id]})
            found = self.env[model].search(domain + [('id', 'in', (self.cco | self.cashier).ids)])
            self.assertEqual(found.ids, [self.cashier.id], xmlid)
        hr_list = self.env.ref('ar_hr.action_retail_executives')
        self.assertIn(self.cco, self.Employee.search(safe_eval(hr_list.domain)))

        counts = self.env['retail.dashboard']._branch_headcount(self.branch)
        self.assertEqual(counts[self.branch.id], 1)

    def test_senior_management_is_not_in_the_payroll_run(self):
        self._mark("مدير تجريبي للمتابعه")
        run = self.env['hr.payslip.run'].create({
            'name': "Senior Mgmt Run", 'date_start': date(2026, 8, 21),
            'date_end': date(2026, 9, 20),
            'retail_department_ids': [(6, 0, self.branch.ids)]})
        people = run._retail_employees()
        self.assertIn(self.cashier, people)
        self.assertNotIn(self.cco, people)
