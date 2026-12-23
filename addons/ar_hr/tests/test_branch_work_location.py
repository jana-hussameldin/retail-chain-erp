from odoo.tests import tagged

from odoo.addons.ar_hr.tests.common import RetailHrCase


@tagged('post_install', '-at_install')
class TestBranchWorkLocation(RetailHrCase):
    """Each branch is also a physical place an employee can be posted to."""

    def _branch(self, number):
        return self.env.ref(f'ar_hr.branch_dept_{number}')

    def _location_for(self, department):
        return department.work_location_id

    def test_every_branch_has_a_work_location(self):
        for number in range(1, 8):
            department = self._branch(number)
            self.assertTrue(
                self._location_for(department),
                f"branch {number} ({department.name}) has no work location",
            )

    def test_location_carries_the_branch_address_and_phone(self):
        department = self._branch(1)
        address = self._location_for(department).address_id
        self.assertEqual(address.street, department.branch_address)
        self.assertEqual(address.phone, department.branch_phone_1)

    def test_rerunning_does_not_duplicate_locations(self):
        """The data file calls this on every upgrade, not just on install."""
        before = self.env['hr.work.location'].search_count([])

        self.env['hr.department']._retail_create_branch_work_locations()

        self.assertEqual(self.env['hr.work.location'].search_count([]), before)

    def test_a_newly_opened_branch_gets_its_own_work_location(self):
        """Two more branches open within a couple of months, and HR adds them from the interface.
        The first version of this keyed off a hardcoded list of the original seven, so a new branch
        silently never got one."""
        branch = self.env['hr.department'].create({
            'name': "فرع اختبار",
            'parent_id': self.env.ref('ar_hr.branches_department').id,
            'branch_address': "شارع الاختبار",
            'branch_phone_1': '01099990000',
        })
        self.assertTrue(branch.work_location_id)
        self.assertEqual(branch.work_location_id.address_id.street, "شارع الاختبار")

    def test_a_branch_with_no_address_yet_still_gets_a_location(self):
        """The two branches being opened have no address on file yet, and still need somewhere to
        post staff to."""
        branch = self.env['hr.department'].create({
            'name': "فرع لسه مفتحش",
            'parent_id': self.env.ref('ar_hr.branches_department').id,
        })
        self.assertTrue(branch.work_location_id)

    def test_filling_in_the_address_later_reaches_the_location(self):
        branch = self.env['hr.department'].create({
            'name': "فرع هيفتح",
            'parent_id': self.env.ref('ar_hr.branches_department').id,
        })
        branch.write({'branch_address': "العنوان وصل", 'branch_phone_1': '01055554444'})
        self.assertEqual(branch.work_location_id.address_id.street, "العنوان وصل")
        self.assertEqual(branch.work_location_id.address_id.phone, '01055554444')

    def test_renaming_a_branch_renames_its_location(self):
        branch = self.env.ref('ar_hr.branch_dept_1')
        branch.name = "فرع باسم جديد"
        self.assertEqual(branch.work_location_id.name, "فرع باسم جديد")

    def test_an_ordinary_department_gets_no_location(self):
        """Only branches are physical places. A functional department is not one."""
        before = self.env['hr.work.location'].search_count([])
        department = self.env['hr.department'].create({'name': "الشؤون القانونية"})
        self.assertFalse(department.work_location_id)
        self.assertEqual(self.env['hr.work.location'].search_count([]), before)

    def test_the_two_branches_being_opened_are_present(self):
        for xml_id in ('branch_dept_8', 'branch_dept_9'):
            branch = self.env.ref(f'ar_hr.{xml_id}')
            self.assertTrue(branch.work_location_id, f'{branch.name} has no work location')

    def test_an_employee_can_be_posted_to_a_branch(self):
        """The point of the whole thing: attendance will read this to know which branch a punch
        belongs to."""
        department = self._branch(2)
        employee = self._create_employee(work_location_id=self._location_for(department).id)
        self.assertEqual(employee.work_location_id.name, department.name)
