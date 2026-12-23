"""The attendance report lists the people of the branches it reads the days of.

UX review, HR printed the month with the head-office company alone ticked. The
people were listed whatever was ticked, the days only of what was ticked, and every person of
the other branches printed present 0 at a rate of 0.0% -- إبراهيم among them, nine days at work.
"""
from datetime import date, datetime

from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestReportFollowsTickedBranches(TransactionCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        Department = self.env['hr.department']
        self.branch_a = Department.create({'name': "Ticked Report Branch A", 'parent_id': root.id})
        self.branch_b = Department.create({'name': "Ticked Report Branch B", 'parent_id': root.id})
        (self.branch_a | self.branch_b).action_create_branch_company()
        self.company_a = self.branch_a.branch_company_id
        self.company_b = self.branch_b.branch_company_id
        self.person_a = self._came_three_days(self.branch_a, 'TRA931')
        self.person_b = self._came_three_days(self.branch_b, 'TRB932')
        self.officer = new_test_user(self.env, login='rc_ticked_report_hr',
                                     groups='base.group_user,hr.group_hr_user')

    def _came_three_days(self, branch, serial):
        person = self.env['hr.employee'].create({
            'name': "Ticked Report Person %s" % branch.name[-1], 'department_id': branch.id,
            'company_id': branch.branch_company_id.id, 'private_phone': '01012345678'})
        device = self.env['retail.biometric.device'].create({
            'name': "Ticked Report Terminal %s" % serial, 'serial_number': serial,
            'department_id': branch.id})
        self.env['retail.device.enrolment'].create({
            'device_id': device.id, 'device_user_id': serial[-3:], 'employee_id': person.id})
        for day in (6, 7, 8):
            self.env['retail.attendance.day'].create({
                'employee_id': person.id, 'department_id': branch.id,
                'date': date(2025, 1, day), 'state': 'ok',
                'actual_check_in': datetime(2025, 1, day, 6, 0)})
        return person

    def _values(self, companies):
        Report = self.env['retail.attendance.report'].with_user(self.officer) \
            .with_context(allowed_company_ids=companies.ids)
        report = Report.create({'date_from': date(2025, 1, 1), 'date_to': date(2025, 1, 20)})
        return report._report_values()

    def _sheet(self, companies):
        return {person['name']: person for branch in self._values(companies)['branches']
                for person in branch['people']}

    def test_a_branch_left_unticked_is_left_out_not_printed_as_never_there(self):
        people = self._sheet(self.officer.company_id | self.company_a)
        self.assertEqual(people[self.person_a.name]['present'], 3)
        self.assertNotIn(self.person_b.name, people)

    def test_every_branch_ticked_prints_every_branch_with_its_days(self):
        people = self._sheet(self.officer.company_id | self.company_a | self.company_b)
        self.assertEqual(people[self.person_a.name]['present'], 3)
        self.assertEqual(people[self.person_b.name]['present'], 3)

    def test_nobody_printed_is_there_with_no_day_read(self):
        """Whatever is ticked: a person on the sheet who came reads the days they came."""
        for companies in (self.officer.company_id, self.officer.company_id | self.company_b,
                          self.officer.company_id | self.company_a | self.company_b):
            for name, person in self._sheet(companies).items():
                if name in (self.person_a.name, self.person_b.name):
                    self.assertEqual(person['present'], 3, (name, companies.mapped('name')))

    def test_the_scope_names_the_ticked_branches(self):
        """HR staging tests, two branches ticked, and the sheet said "All branches"."""
        scope = self._values(self.officer.company_id | self.company_a)['scope']
        self.assertIn(self.branch_a.name, scope)
        self.assertNotIn(self.branch_b.name, scope)
        self.assertNotEqual(scope, "All branches")
