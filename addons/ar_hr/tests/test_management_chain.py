from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestSeniorManagementFlag(TransactionCase):
    """senior management is left out of the lists and counts, found by name."""

    def setUp(self):
        super().setUp()
        self.Users = self.env['res.users']
        self.Employee = self.env['hr.employee'].with_context(active_test=False)
        self.env['ir.config_parameter'].sudo().set_param(self.Users.EXECUTIVES_MARKED, '')
        self.env['ir.config_parameter'].sudo().set_param(self.Users.EXECUTIVES_FOUND, '')
        # The real people may be on this database, spelled with ى or ي: renamed out of the way by
        # the same key the code matches on, so only this test's records answer to the names.
        keys = {self.Users._retail_name_key(n) for n in self.Users.EXECUTIVE_NAMES}
        for employee in self.Employee.search([]):
            if self.Users._retail_name_key(employee.name) in keys:
                employee.name = employee.name + ' (old)'
        self.hesham = self._employee("هشام نبيل")
        self.hany = self._employee("هانى فؤاد")

    def _employee(self, name, **values):
        return self.Employee.create({'name': name, 'private_phone': '01012345678', **values})

    def test_a_new_hire_with_a_senior_name_is_not_made_senior_management(self):
        """(ARCH-01): the flagged people dropped out of the unflagged search, so
        on the next upgrade a new hire with the same name was its only match, and left the
        lists, the counts and payroll."""
        self.Users._retail_mark_executives()
        self.assertTrue(self.hesham.retail_is_executive)
        self.assertTrue(self.hany.retail_is_executive)

        namesake = self._employee("هاني فؤاد")
        self.Users._retail_mark_executives()                 # the next upgrade

        self.assertFalse(namesake.retail_is_executive)

    def test_a_name_that_found_its_person_is_never_searched_again(self):
        """Review (HR-R1): with one name never resolving, the marker was never set,
        and HR correcting the other person's spelling sent that name looking for a new hire."""
        self.hany.name = "Somebody Else"                     # this name never resolves
        self.Users._retail_mark_executives()
        self.assertTrue(self.hesham.retail_is_executive)

        self.hesham.name = "هشام نبيل محمد"                       # HR completes the name
        namesake = self._employee("هشام نبيل")
        self.Users._retail_mark_executives()

        self.assertFalse(namesake.retail_is_executive)


@tagged('post_install', '-at_install')
class TestManagementChain(TransactionCase):
    """owner -> هشام نبيل -> هاني فؤاد -> وائل منير -> HR, made once."""

    def setUp(self):
        super().setUp()
        self.Users = self.env['res.users']
        self.Employee = self.env['hr.employee'].with_context(active_test=False)
        self.env['ir.config_parameter'].sudo().set_param(self.Users.MANAGEMENT_CHAIN_DONE, '')
        for name in self.Users.MANAGEMENT_CHAIN:
            self.Employee.search([('name', '=', name)]).write({'name': name + ' (old)'})
        self.hesham = self._employee("هشام نبيل")
        self.hany = self._employee("هانى فؤاد")     # spelled with ى, as HR's sheets do
        self.wael = self._employee("وائل منير")
        hr_user = new_test_user(self.env, login='chain.hr', groups='hr.group_hr_user')
        self.hr = self._employee("Chain HR Officer", user_id=hr_user.id)
        self.Users._retail_create_owner_account()
        self.owner = self.Employee.search(
            [('user_id.login', 'in', self.Users.OWNER_LOGINS)], limit=1)

    def _employee(self, name, **values):
        return self.Employee.create({'name': name, 'private_phone': '01012345678', **values})

    def test_each_reports_to_the_one_above_and_hr_to_wael(self):
        self.Users._retail_wire_management_chain()

        self.assertEqual(self.hesham.parent_id, self.owner)
        self.assertEqual(self.hany.parent_id, self.hesham)
        self.assertEqual(self.wael.parent_id, self.hany)
        self.assertEqual(self.hr.parent_id, self.wael)

    def test_made_once_so_a_later_change_by_hr_stands(self):
        self.Users._retail_wire_management_chain()
        self.hr.parent_id = self.hany

        self.Users._retail_wire_management_chain()

        self.assertEqual(self.hr.parent_id, self.hany)
