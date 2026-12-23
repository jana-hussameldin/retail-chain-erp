from psycopg2 import IntegrityError

from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.ar_hr.tests.common import RetailHrCase


@tagged('post_install', '-at_install')
class TestGrade(RetailHrCase):

    def test_ten_grades_are_seeded(self):
        grades = self.env['retail.grade'].search([])
        self.assertEqual(len(grades), 10)
        self.assertEqual(grades.mapped('name'), [f'G{number}' for number in range(1, 11)])

    def test_senior_grades_are_appraised_on_kpis(self):
        for name in ('G1', 'G2', 'G3', 'G4'):
            with self.subTest(grade=name):
                grade = self.env.ref(f'ar_hr.grade_{name.lower()}')
                self.assertEqual(grade.evaluation_type, 'kpi')

    def test_remaining_grades_are_appraised_on_100_points(self):
        for number in range(5, 11):
            with self.subTest(grade=f'G{number}'):
                grade = self.env.ref(f'ar_hr.grade_g{number}')
                self.assertEqual(grade.evaluation_type, 'points_100')

    def test_hr_can_add_a_grade_beyond_the_seeded_ten(self):
        """The list is data, not code: HR must be able to extend it without a developer."""
        grade = self.env['retail.grade'].create({'name': "G11", 'evaluation_type': 'points_100'})
        self.assertIn(grade, self.env['retail.grade'].search([]))

    @mute_logger('odoo.sql_db')
    def test_grade_names_are_unique(self):
        with self.assertRaises(IntegrityError):
            self.env['retail.grade'].create({'name': "G7", 'evaluation_type': 'kpi'})
            self.env.flush_all()

    def test_grade_is_assigned_manually_and_read_back(self):
        grade = self.env.ref('ar_hr.grade_g7')
        employee = self._create_employee(grade_id=grade.id)
        self.assertEqual(employee.grade_id, grade)

    def test_grade_is_empty_until_hr_sets_it(self):
        """Nothing derives the grade from the job position or the manager hierarchy."""
        employee = self._create_employee()
        self.assertFalse(employee.grade_id)

    def test_two_employees_in_the_same_job_can_hold_different_grades(self):
        job = self.env['hr.job'].create({'name': "Cashier"})
        senior = self._create_employee(job_id=job.id, grade_id=self.env.ref('ar_hr.grade_g6').id)
        junior = self._create_employee(job_id=job.id, grade_id=self.env.ref('ar_hr.grade_g8').id)
        self.assertEqual(senior.job_id, junior.job_id)
        self.assertNotEqual(senior.grade_id, junior.grade_id)

    def test_grade_history_survives_a_new_version(self):
        """The point of storing the grade on hr.version: a promotion must not erase the past."""
        employee = self._create_employee(grade_id=self.env.ref('ar_hr.grade_g8').id)
        original_version = employee.version_id

        promoted_version = employee.create_version({'date_version': '2027-01-01'})
        promoted_version.grade_id = self.env.ref('ar_hr.grade_g6')
        self.env.flush_all()

        self.assertEqual(original_version.grade_id, self.env.ref('ar_hr.grade_g8'))
        self.assertEqual(promoted_version.grade_id, self.env.ref('ar_hr.grade_g6'))
