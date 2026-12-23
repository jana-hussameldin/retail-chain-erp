"""Names the owner changed: that branch is فرع شبرا everywhere, and
head office's company is الإدارة on the company switcher."""
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestBranchNames(TransactionCase):

    def setUp(self):
        super().setUp()
        self.env['res.lang']._activate_lang('ar_001')
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self.env['hr.department'].create(
            {'name': "فرع شارع التحرير تجربة", 'parent_id': root.id})
        self.branch.with_context(lang='ar_001').name = "فرع 3 - شارع التحرير تجربة"
        self.branch.action_create_branch_company()
        self.device = self.env['retail.biometric.device'].create({
            'name': "شارع التحرير - الباب الرئيسي", 'serial_number': 'RENAMETEST01',
            'department_id': self.branch.id})
        # As a database installed before the rename holds them.
        self.branch.work_location_id.name = "فرع شارع التحرير تجربة"
        self.branch.work_location_id.address_id.name = "فرع شارع التحرير تجربة"

    def _names(self):
        branch = self.branch.with_context(lang='en_US')
        return [
            branch.name,
            self.branch.with_context(lang='ar_001').name,
            branch.branch_company_id.name,
            branch.work_location_id.name,
            branch.work_location_id.address_id.name,
            self.device.name,
        ]

    def test_every_name_moves_to_the_new_one_in_both_languages(self):
        self.env['hr.department']._retail_rename_branch_everywhere()
        self.env.invalidate_all()

        for name in self._names():
            self.assertNotIn("شارع التحرير", name)
            self.assertIn("شبرا", name)
        self.assertEqual(self.branch.with_context(lang='ar_001').name,
                         "فرع 3 - شبرا تجربة")

    def test_a_second_run_changes_nothing(self):
        Department = self.env['hr.department']
        Department._retail_rename_branch_everywhere()
        self.env.invalidate_all()
        before = self._names()

        self.assertEqual(Department._retail_rename_branch_everywhere(), 0)
        self.env.invalidate_all()
        self.assertEqual(self._names(), before)

    def test_the_street_address_still_names_the_street(self):
        self.branch.branch_address = "١٥. شارع التحرير"
        self.env['hr.department']._retail_rename_branch_everywhere()
        self.assertEqual(self.branch.branch_address, "١٥. شارع التحرير")

    def test_head_office_company_reads_in_arabic(self):
        company = self.env.ref('hr.dep_administration').branch_company_id
        if not company:
            self.skipTest("head office has no company on this database")
        company.name = "Administration"

        self.assertTrue(self.env['hr.department']._retail_name_head_office_company())
        self.assertEqual(company.name, "الإدارة")

    def test_a_head_office_name_hr_chose_is_kept(self):
        company = self.env.ref('hr.dep_administration').branch_company_id
        if not company:
            self.skipTest("head office has no company on this database")
        company.name = "المكتب الرئيسي"

        self.assertFalse(self.env['hr.department']._retail_name_head_office_company())
        self.assertEqual(company.name, "المكتب الرئيسي")
