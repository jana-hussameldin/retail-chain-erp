"""Employee numbers issued per branch, from that branch's label.

Every test builds its own branches and its own labels. None of them reads the seeded branches or
the codes already in use, because those are live data the company changes: a test that asserts
against production goes red for reasons that have nothing to do with the code, which this
repository has already been bitten by twice.

Labels here are deliberately outside the range a real branch would use, for the same reason the
attendance tests use a badge prefix no terminal can produce: branch_code is unique across
departments, so borrowing a real label would collide with production data.
"""
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from odoo.addons.ar_hr.tests.common import RetailHrCase


@tagged('post_install', '-at_install')
class TestBranchEmployeeCode(RetailHrCase):

    def setUp(self):
        super().setUp()
        self.root = self.env.ref('ar_hr.branches_department')
        self.one = self.env['hr.department'].create(
            {'name': "Seq Branch One", 'parent_id': self.root.id, 'branch_code': 'ZZ1'})
        self.two = self.env['hr.department'].create(
            {'name': "Seq Branch Two", 'parent_id': self.root.id, 'branch_code': 'ZZ2'})

    def _hire(self, name, department):
        return self.env['hr.employee'].create({
            'name': name,
            'private_phone': '01012345678',
            'identification_id': self._next_national_id(),
            'department_id': department.id,
        })

    # ------------------------------------------------------------------ the series itself

    def test_a_branch_issues_numbers_from_its_own_label(self):
        employee = self._hire("Seq First", self.one)
        self.assertTrue(employee.employee_code.startswith('ZZ1-'),
                        f"expected a ZZ1- number, got {employee.employee_code!r}")

    def test_the_series_counts_up_within_the_branch(self):
        first = self._hire("Seq A", self.one)
        second = self._hire("Seq B", self.one)
        self.assertNotEqual(first.employee_code, second.employee_code)
        self.assertEqual(int(second.employee_code.split('-')[1]),
                         int(first.employee_code.split('-')[1]) + 1)

    def test_each_branch_counts_from_one_independently(self):
        """The whole reason for a sequence per branch. One shared counter with a different prefix
        would make the branch that opened second start at 43 because forty-two numbers had been
        handed out somewhere else."""
        first_of_one = self._hire("Seq One First", self.one)
        first_of_two = self._hire("Seq Two First", self.two)

        self.assertEqual(first_of_one.employee_code, 'ZZ1-0001')
        self.assertEqual(first_of_two.employee_code, 'ZZ2-0001',
                         "a second branch must start its own count at one")

    def test_the_number_is_padded(self):
        employee = self._hire("Seq Padded", self.one)
        self.assertEqual(employee.employee_code, 'ZZ1-0001',
                         "four digits, so the numbers sort and read consistently")

    # ------------------------------------------------------------------ where the label comes from

    def test_somebody_in_a_sub_department_still_gets_the_branch_series(self):
        """A branch split into Cashiers / Fresh / Aisles keeps its label on the branch, and a
        cashier is still hired by that branch."""
        aisles = self.env['hr.department'].create(
            {'name': "Seq Aisles", 'parent_id': self.one.id})
        employee = self._hire("Seq Cashier", aisles)
        self.assertTrue(employee.employee_code.startswith('ZZ1-'),
                        f"expected the branch's series, got {employee.employee_code!r}")

    def test_a_branch_with_no_label_falls_back_rather_than_inventing_one(self):
        """A branch opened this morning has no label until somebody chooses one, and a made-up
        prefix is indistinguishable from a chosen one once it is printed on a contract."""
        unlabelled = self.env['hr.department'].create(
            {'name': "Seq Unlabelled", 'parent_id': self.root.id})
        employee = self._hire("Seq Fallback", unlabelled)
        self.assertTrue(employee.employee_code.startswith('GH-'),
                        f"expected the company-wide series, got {employee.employee_code!r}")

    def test_an_employee_with_no_department_still_gets_a_number(self):
        employee = self.env['hr.employee'].create({
            'name': "Seq No Department",
            'private_phone': '01012345678',
            'identification_id': self._next_national_id(),
        })
        self.assertTrue(employee.employee_code,
                        "nobody should be left without a staff number")

    # ------------------------------------------------------------------ what it must not do

    def test_numbers_already_issued_are_not_reused(self):
        """An employee code lives on signed contracts and issued payslips. The series must step
        over anything already taken rather than hand it out twice."""
        taken = self._hire("Seq Taken", self.one)
        self.assertEqual(taken.employee_code, 'ZZ1-0001')

        planted = self._hire("Seq Planted", self.two)
        planted.employee_code = 'ZZ1-0002'

        following = self._hire("Seq Following", self.one)
        self.assertNotEqual(following.employee_code, 'ZZ1-0002')
        self.assertTrue(following.employee_code.startswith('ZZ1-'))

    def test_a_code_given_explicitly_is_kept(self):
        employee = self.env['hr.employee'].create({
            'name': "Seq Explicit",
            'private_phone': '01012345678',
            'identification_id': self._next_national_id(),
            'department_id': self.one.id,
            'employee_code': 'ZZ1-9999',
        })
        self.assertEqual(employee.employee_code, 'ZZ1-9999',
                         "a number carried over from an older system must survive")

    # ------------------------------------------------------------------ the label itself

    def test_a_label_of_three_characters_is_accepted(self):
        """LM1 is three, and the field used to hold two."""
        branch = self.env['hr.department'].create(
            {'name': "Seq Three", 'parent_id': self.root.id, 'branch_code': 'ZZ9'})
        self.assertEqual(branch.branch_code, 'ZZ9')

    def test_a_label_longer_than_five_is_refused(self):
        with self.assertRaises(Exception):
            self.env['hr.department'].create(
                {'name': "Seq Long", 'parent_id': self.root.id, 'branch_code': 'ZZTOOLONG'})

    def test_a_label_with_punctuation_is_refused(self):
        with self.assertRaises(ValidationError):
            self.env['hr.department'].create(
                {'name': "Seq Punct", 'parent_id': self.root.id, 'branch_code': 'Z-1'})

    def test_two_branches_still_cannot_share_a_label(self):
        with self.assertRaises(Exception):
            self.env['hr.department'].create(
                {'name': "Seq Clash", 'parent_id': self.root.id, 'branch_code': 'ZZ1'})
            self.env.flush_all()


@tagged('post_install', '-at_install')
class TestNumberedBranchEmployeeCode(RetailHrCase):
    """A numbered branch issues branch number + file number, never the label series. Numbers 98 and 99 are outside the range any real branch uses."""

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        Department = self.env['hr.department']
        self.numbered = Department.create({'name': "Numbered Branch", 'parent_id': root.id,
                                           'branch_code': 'ZZN', 'branch_number': '98'})
        self.section = Department.create({'name': "Numbered Tills", 'parent_id': self.numbered.id})
        self.labelled = Department.create({'name': "Labelled Branch", 'parent_id': root.id,
                                           'branch_code': 'ZZL'})

    def _hire(self, department, **values):
        return self._create_employee(name="Numbered Hire", department_id=department.id, **values)

    def test_two_new_employees_get_consecutive_codes(self):
        first = self._hire(self.section)
        second = self._hire(self.section)

        self.assertEqual((first.retail_legacy_job_number, first.employee_code), ('1', '980001'))
        self.assertEqual((second.retail_legacy_job_number, second.employee_code),
                         ('2', '980002'))

    def test_two_in_one_batch_do_not_collide(self):
        employees = self.env['hr.employee'].create([
            {'name': "Batch A", 'department_id': self.numbered.id},
            {'name': "Batch B", 'department_id': self.numbered.id},
        ])
        self.assertEqual(sorted(employees.mapped('employee_code')), ['980001', '980002'])

    def test_the_next_file_number_follows_the_highest_in_use(self):
        self._hire(self.numbered, retail_legacy_job_number='40')
        newcomer = self._hire(self.numbered)
        self.assertEqual(newcomer.employee_code, '980041')

    def test_a_given_file_number_builds_the_scheme_code(self):
        employee = self._hire(self.numbered, retail_legacy_job_number='12')
        self.assertEqual(employee.employee_code, '980012')

    def test_a_taken_code_is_skipped(self):
        self._create_employee(name="Squatter", employee_code='980001')
        newcomer = self._hire(self.numbered)
        self.assertEqual(newcomer.employee_code, '980002')

    def test_a_given_file_number_whose_code_is_taken_is_refused(self):
        self._create_employee(name="Squatter", employee_code='980012')
        with self.assertRaises(UserError):
            self._hire(self.numbered, retail_legacy_job_number='12')

    def test_a_branch_without_a_number_keeps_its_label_series(self):
        employee = self._hire(self.labelled)
        self.assertEqual(employee.employee_code, 'ZZL-0001')

    def test_an_existing_employee_is_never_renumbered(self):
        employee = self._hire(self.labelled)
        employee.department_id = self.numbered
        self.assertEqual(employee.employee_code, 'ZZL-0001')

    def test_the_audit_names_codes_off_the_scheme(self):
        on_scheme = self._hire(self.numbered)
        moved = self._hire(self.labelled)
        moved.department_id = self.numbered

        found = {employee for _branch, employee, _code
                 in self.env['hr.employee']._retail_codes_off_the_scheme()}
        self.assertIn(moved, found)
        self.assertNotIn(on_scheme, found)

    # ------------------------------------------------------------------ the owner's numbers

    def test_dar_el_salam_file_twelve_is_80012(self):
        dar_el_salam = self.env.ref('ar_hr.branch_dept_9', raise_if_not_found=False)
        if not dar_el_salam or dar_el_salam.branch_number != '8':
            self.skipTest("Dar Es-Saada is not numbered 8 on this database")
        employee = self._hire(dar_el_salam, retail_legacy_job_number='12')
        self.assertEqual(employee.employee_code, '80012')

    def test_the_seed_numbers_the_three_branches_and_keeps_what_hr_set(self):
        maadi = self.env.ref('ar_hr.branch_dept_1', raise_if_not_found=False)
        sheraton = self.env.ref('ar_hr.branch_dept_8', raise_if_not_found=False)
        if not (maadi and sheraton):
            self.skipTest("the seeded branches are not on this database")
        maadi.branch_number = False
        sheraton.branch_number = '97'

        self.env['hr.department']._retail_seed_branch_numbers()

        self.assertEqual(maadi.branch_number, '1')
        self.assertEqual(sheraton.branch_number, '97', "a number HR set is never overwritten")
