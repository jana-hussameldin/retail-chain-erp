"""Who cannot be paid correctly yet: every gap named, the HR task and the
month's checklist count them, and a branch manager sees none of it (rule 10)."""
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestPayrollReadiness(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.hr_user = new_test_user(cls.env, login='rc_ready_hr',
                                    groups='base.group_user,hr.group_hr_user')
        cls.job = cls.env['hr.job'].create({'name': "Readiness Cashier"})
        cls.ready = cls.env['hr.employee'].create({
            'name': "Ready Employee", 'job_id': cls.job.id, 'wage': 7000,
            'contract_date_start': '2026-01-01', 'identification_id': '29901010112345'})
        cls.branch = cls.env['hr.department'].create({
            'name': "Readiness Branch", 'parent_id': cls.env.ref('ar_hr.branches_department').id})
        cls.bare = cls.env['hr.employee'].create({'name': "Bare Employee",
                                                  'department_id': cls.branch.id})

    def test_every_gap_is_named(self):
        bare = self.bare.with_user(self.hr_user)
        self.assertFalse(bare.retail_payroll_ready)
        for gap in ("No salary", "No contract start date", "No job position", "No national ID"):
            self.assertIn(gap, bare.retail_payroll_gaps)
        self.assertTrue(self.ready.with_user(self.hr_user).retail_payroll_ready)
        self.assertFalse(self.ready.with_user(self.hr_user).retail_payroll_gaps)

    def test_a_foreign_worker_needs_no_national_id(self):
        self.bare.write({'is_foreign_worker': True, 'wage': 6000, 'job_id': self.job.id,
                         'contract_date_start': '2026-02-01'})
        self.assertTrue(self.bare.retail_payroll_ready)

    def test_the_owner_and_senior_management_are_never_listed(self):
        """Not on the payroll run, so nothing is missing for it."""
        owner = self.env['hr.employee'].create({'name': "Readiness Owner",
                                                'retail_is_executive': True})
        self.assertTrue(owner.retail_payroll_ready)
        self.assertFalse(owner.retail_payroll_gaps)
        listed = self.env['hr.employee'].with_user(self.hr_user).search(
            [('retail_payroll_ready', '=', False)])
        self.assertNotIn(owner, listed)
        self.assertFalse(owner.national_id_reminder_activity_id)
        self.assertFalse(owner.phone_reminder_activity_id)

    def test_the_search_finds_the_same_people(self):
        Employee = self.env['hr.employee'].with_user(self.hr_user)
        not_ready = Employee.search([('retail_payroll_ready', '=', False)])
        ready = Employee.search([('retail_payroll_ready', '=', True)])
        self.assertIn(self.bare, not_ready)
        self.assertNotIn(self.ready, not_ready)
        self.assertIn(self.ready, ready)
        self.assertNotIn(self.bare, ready)
        for employee in not_ready:
            self.assertFalse(employee.retail_payroll_ready, employee.name)

    def test_hr_is_told_and_the_month_checklist_counts_them(self):
        tasks = self.env['retail.task.board'].with_user(self.hr_user).fetch_tasks()
        task = next(t for t in tasks if t['key'] == 'payroll_not_ready')
        self.assertGreaterEqual(task['count'], 1)

        close = self.env['retail.attendance.month.close'].create({
            'date_from': '2026-09-21', 'date_to': '2026-10-20', 'department_id': self.branch.id})
        labels = dict(close._retail_close_checks())
        self.assertEqual(labels["Employees not ready for payroll"], 1, "the branch's one, alone")

    def test_a_team_leader_reads_nothing_of_it(self):
        manager = new_test_user(self.env, login='rc_ready_bm',
                                groups='base.group_user,ar_hr.group_team_leader')
        self.assertNotIn('retail_payroll_gaps',
                         self.env['hr.employee'].with_user(manager).fields_get())
