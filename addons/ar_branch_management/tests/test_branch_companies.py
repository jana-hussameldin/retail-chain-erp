"""One company per branch, and a user sees the branches they hold.

Every test builds its own branches and its own users. Nothing asserts against the seeded branches
or the real users, because those are data the company is entitled to change: a test that reads
production goes red for a reason that has nothing to do with the code, which has already happened
twice in this repository.
"""
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestBranchCompanies(TransactionCase):

    def setUp(self):
        super().setUp()
        self.root = self.env.ref('ar_hr.branches_department')
        self.branch_a = self.env['hr.department'].create(
            {'name': "Test Branch A", 'parent_id': self.root.id})
        self.branch_b = self.env['hr.department'].create(
            {'name': "Test Branch B", 'parent_id': self.root.id})
        (self.branch_a | self.branch_b).action_create_branch_company()

    def _employee(self, name, department):
        # Walk up for the company rather than reading branch_company_id off the department we
        # were handed. A section has no company of its own -- that is the whole point of the
        # placement reaching through it -- so reading it directly gave False and the create
        # failed on hr_employee.company_id being not-null, before the placement hook could run.
        values = {
            'name': name,
            'private_phone': '01012345678',
            'department_id': department.id,
        }
        company = department._retail_owning_branch_company()
        if company:
            values['company_id'] = company.id
        return self.env['hr.employee'].create(values)

    def _user(self, login, branches):
        # An HR officer is given every branch when created; narrowing one is a deliberate edit
        # afterwards, which is the edit this file is about.
        user = self.env['res.users'].create({
            'name': login, 'login': login,
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('hr.group_hr_user').id])],
        })
        user.write({
            'company_ids': [(6, 0, branches.mapped('branch_company_id').ids)],
            'company_id': branches[0].branch_company_id.id,
        })
        return user

    # ------------------------------------------------------------------ the companies

    def test_each_branch_gets_its_own_company(self):
        self.assertTrue(self.branch_a.branch_company_id)
        self.assertTrue(self.branch_b.branch_company_id)
        self.assertNotEqual(self.branch_a.branch_company_id, self.branch_b.branch_company_id,
                            "two branches must not share one company")

    def test_the_branch_company_sits_under_the_parent_company(self):
        self.assertEqual(self.branch_a.branch_company_id.parent_id,
                         self.env.ref('base.main_company'),
                         "branches are companies inside the group, not free-standing ones")

    def test_the_branch_company_is_in_egypt_so_its_contract_types_show(self):
        """With no country, hr's record rule showed the branch none of the contract types."""
        company = self.branch_a.branch_company_id
        self.assertEqual(company.country_id,
                         self.env.ref('base.main_company').country_id or self.env.ref('base.eg'))
        annual = self.env.ref('ar_hr.contract_type_annual')
        officer = new_test_user(self.env, login='rc_branch_types_hr',
                                groups='base.group_user,hr.group_hr_user',
                                company_id=company.id, company_ids=[(6, 0, company.ids)])
        types = self.env['hr.contract.type'].with_user(officer).with_company(company).search([])
        self.assertIn(annual, types)

    def test_creating_the_company_twice_does_not_make_a_second_one(self):
        first = self.branch_a.branch_company_id
        self.branch_a.action_create_branch_company()
        self.assertEqual(self.branch_a.branch_company_id, first)

    def test_the_department_now_belongs_to_its_own_company(self):
        self.assertEqual(self.branch_a.company_id, self.branch_a.branch_company_id)

    def test_a_sub_department_of_a_branch_gets_no_company_of_its_own(self):
        """A branch split into Cashiers/Fresh/Aisles must stay ONE company, or its own staff end
        up in different companies and stop seeing each other."""
        aisle = self.env['hr.department'].create(
            {'name': "Test Aisles", 'parent_id': self.branch_a.id})
        aisle.action_create_branch_company()
        self.assertFalse(aisle.branch_company_id)

    # ------------------------------------------------------------------ what a user sees

    def _punch_in(self, department, number):
        device = self.env['retail.biometric.device'].create({
            'name': "Terminal %s" % department.name,
            'serial_number': 'BRC%s' % number,
            'department_id': department.id,
        })
        return self.env['retail.attendance.punch'].create({
            'device_id': device.id,
            'device_user_id': number,
            'punch_time': '2026-08-24 06:05:00',
        })

    def test_a_user_allowed_one_branch_sees_only_that_branch(self):
        punch_a = self._punch_in(self.branch_a, '901')
        punch_b = self._punch_in(self.branch_b, '902')

        user = self._user('branch.a.only', self.branch_a)
        visible = self.env['retail.attendance.punch'].with_user(user).search([])

        self.assertIn(punch_a, visible)
        self.assertNotIn(punch_b, visible, "the other branch's punches must not be visible")

    def test_a_user_allowed_one_branch_sees_only_its_unknown_numbers(self):
        self._punch_in(self.branch_a, '921')
        self._punch_in(self.branch_b, '922')

        user = self._user('branch.a.unknown', self.branch_a)
        numbers = self.env['retail.unknown.number'].with_user(user).search([
            ('device_user_id', 'in', ['921', '922'])]).mapped('device_user_id')

        self.assertEqual(numbers, ['921'], "another branch's unknown numbers must not be listed")

    def test_a_user_allowed_one_branch_sees_only_its_split_numbers(self):
        """The numbers whose scans sit on two people are a view over the scans too, so the punch
        rule does not reach them either."""
        Punch = self.env['retail.attendance.punch']
        for department, number in ((self.branch_a, '931'), (self.branch_b, '932')):
            device = self.env['retail.biometric.device'].create({
                'name': "Split Terminal %s" % number, 'serial_number': 'SPL%s' % number,
                'department_id': department.id})
            for n, when in ((1, '2026-08-24 06:05:00'), (2, '2026-08-25 06:05:00')):
                holder = self._employee("Split %s %s" % (number, n), department)
                Punch.create({'device_id': device.id, 'device_user_id': number,
                              'punch_time': when}).write({'employee_id': holder.id})
        Split = self.env['retail.split.number']
        self.assertEqual(len(Split.search([('device_user_id', 'in', ['931', '932'])])), 4)

        user = self._user('branch.a.split', self.branch_a)
        numbers = Split.with_user(user).search([
            ('device_user_id', 'in', ['931', '932'])]).mapped('device_user_id')

        self.assertEqual(numbers, ['931', '931'], "another branch's numbers must not be listed")

    def test_a_user_allowed_both_branches_sees_both(self):
        punch_a = self._punch_in(self.branch_a, '903')
        punch_b = self._punch_in(self.branch_b, '904')

        user = self._user('branch.both', self.branch_a | self.branch_b)
        visible = self.env['retail.attendance.punch'].with_user(user).search([])

        self.assertIn(punch_a, visible)
        self.assertIn(punch_b, visible, "choosing both branches has to show both")

    def test_the_other_user_sees_the_mirror_image(self):
        """Stated as its own test because 'A sees only A' passes just as well when nobody sees
        anything at all."""
        punch_a = self._punch_in(self.branch_a, '905')
        punch_b = self._punch_in(self.branch_b, '906')

        user = self._user('branch.b.only', self.branch_b)
        visible = self.env['retail.attendance.punch'].with_user(user).search([])

        self.assertIn(punch_b, visible)
        self.assertNotIn(punch_a, visible)

    def test_a_record_whose_branch_has_no_company_yet_stays_visible(self):
        """A branch created this morning, before anybody pressed the button. Hiding its data from
        everybody at once reads as data loss rather than as configuration."""
        unlinked = self.env['hr.department'].create(
            {'name': "Test Branch Unlinked", 'parent_id': self.root.id})
        unlinked.branch_company_id = False
        punch = self._punch_in(unlinked, '907')

        user = self._user('branch.a.sees.orphan', self.branch_a)
        self.assertIn(punch, self.env['retail.attendance.punch'].with_user(user).search([]))

    # -------------------------------------------------- the branch as a place of work

    def test_a_new_hire_is_posted_to_their_branch_work_location_and_address(self):
        """"Added inside the branch" means the work location and address are the branch's, not
        left empty for the person to read RETAIL as where they work."""
        self.branch_a._retail_sync_work_location()
        location = self.branch_a.work_location_id
        self.assertTrue(location, "the branch must have a work location to post people to")

        employee = self._employee("Placed Hire", self.branch_a)

        self.assertEqual(employee.work_location_id, location)
        # The work address follows the company, not the location: the branch as a legal entity.
        self.assertEqual(employee.address_id, self.branch_a.branch_company_id.partner_id)

    def test_the_placement_reaches_through_a_section(self):
        """Staff sit in a section, and the location lives on the branch above it."""
        self.branch_a._retail_sync_work_location()
        section = self.env['hr.department'].create(
            {'name': "Test Branch A Aisles", 'parent_id': self.branch_a.id})

        employee = self._employee("Section Hire", section)

        self.assertEqual(employee.work_location_id, self.branch_a.work_location_id)

    def test_a_transfer_moves_the_work_location_too(self):
        self.branch_a._retail_sync_work_location()
        self.branch_b._retail_sync_work_location()
        employee = self._employee("Transferred Hire", self.branch_a)
        self.assertEqual(employee.work_location_id, self.branch_a.work_location_id)

        employee.department_id = self.branch_b

        self.assertEqual(employee.work_location_id, self.branch_b.work_location_id)
        self.assertEqual(employee.address_id, self.branch_b.branch_company_id.partner_id)

    # ---------------------------------------------------- the sections inside a branch

    def test_a_section_of_a_branch_belongs_to_that_branchs_company(self):
        """The derived answer, which is the one the record rules ask."""
        section = self.env['hr.department'].create(
            {'name': "Test Branch A Cashiers", 'parent_id': self.branch_a.id})

        self.assertFalse(section.branch_company_id, "a section owns no company of its own")
        self.assertEqual(section.branch_company_owner_id, self.branch_a.branch_company_id)

    def test_a_record_filed_under_a_section_is_scoped_to_its_branch(self):
        """The case every real record is in, and the one that was leaking.

        Employees sit in sections, not on the branch department itself, so every punch, day and
        deduction carries a section. The rules used to ask the section for a company it never has,
        read the empty answer as "no company yet, show everybody", and put all nine branches on
        one screen while each branch, rule and user was individually correct.
        """
        section_a = self.env['hr.department'].create(
            {'name': "Test Branch A Floor", 'parent_id': self.branch_a.id})
        punch = self._punch_in(section_a, '911')

        outsider = self._user('branch.b.only.sections', self.branch_b)
        insider = self._user('branch.a.only.sections', self.branch_a)

        self.assertNotIn(punch, self.env['retail.attendance.punch'].with_user(outsider).search([]),
                         "a section's punch must not appear under another branch")
        self.assertIn(punch, self.env['retail.attendance.punch'].with_user(insider).search([]))

    def test_a_deduction_under_a_section_follows_the_same_scope(self):
        """Stated on the lateness model too, because that is the screen it was noticed on and it
        reaches its department through the employee rather than through a terminal."""
        section_a = self.env['hr.department'].create(
            {'name': "Test Branch A Tills", 'parent_id': self.branch_a.id})
        # Built inline rather than through the helper: the helper reads branch_company_id off the
        # department it is given, and a section has none -- which is the whole point here.
        employee = self.env['hr.employee'].create({
            'name': "Section Subject",
            'private_phone': '01012345678',
            'department_id': section_a.id,
            'company_id': self.branch_a.branch_company_id.id,
        })
        day = self.env['retail.attendance.day'].create(
            {'employee_id': employee.id, 'date': '2026-08-24'})

        self.assertEqual(day.department_id, section_a)

        outsider = self._user('branch.b.only.days', self.branch_b)
        insider = self._user('branch.a.only.days', self.branch_a)

        self.assertNotIn(day, self.env['retail.attendance.day'].with_user(outsider).search([]))
        self.assertIn(day, self.env['retail.attendance.day'].with_user(insider).search([]))

    # ------------------------------------------------------------------ the picker on the user

    def test_choosing_branches_sets_the_allowed_companies(self):
        """The field IS company_ids, said in branches. Adding a branch grants its company."""
        user = self._user('branch.picker', self.branch_a)
        self.assertNotIn(self.branch_b.branch_company_id, user.company_ids)

        user.branch_ids = [(6, 0, (self.branch_a | self.branch_b).ids)]

        self.assertIn(self.branch_a.branch_company_id, user.company_ids)
        self.assertIn(self.branch_b.branch_company_id, user.company_ids)

    def test_removing_a_branch_takes_its_company_away(self):
        user = self._user('branch.narrow', self.branch_a | self.branch_b)
        user.branch_ids = [(6, 0, self.branch_a.ids)]
        self.assertNotIn(self.branch_b.branch_company_id, user.company_ids,
                         "narrowing the branches has to actually narrow what is allowed")

    def test_reading_the_branches_back_gives_what_was_chosen(self):
        user = self._user('branch.roundtrip', self.branch_a | self.branch_b)
        self.assertEqual(set(user.branch_ids.ids), set((self.branch_a | self.branch_b).ids))

    def test_an_administrator_standing_in_one_branch_opens_and_saves_any_user(self):
        """the users list, with one branch ticked in the switcher, answered a
        click on a user allowed several branches with "Access Error"."""
        user = self._user('branch.admin.target', self.branch_a | self.branch_b)
        here = self.branch_a.branch_company_id
        admin = self._user('branch.admin', self.branch_a | self.branch_b)
        admin.group_ids += self.env.ref('base.group_system')
        spec = {'name': {}, 'branch_ids': {'fields': {'display_name': {}}}}
        self.env.flush_all()
        self.env.invalidate_all()
        target = user.with_user(admin).with_context(allowed_company_ids=here.ids)

        shown = target.web_read(spec)[0]['branch_ids']
        self.assertEqual({branch['id'] for branch in shown}, set((self.branch_a | self.branch_b).ids))
        self.assertTrue(all(branch['display_name'] for branch in shown))

        target.web_save({'branch_ids': [(3, self.branch_b.id)]}, spec)
        self.assertNotIn(self.branch_b.branch_company_id, user.company_ids)
        target.web_save({'branch_ids': [(4, self.branch_b.id)]}, spec)
        self.assertIn(self.branch_b.branch_company_id, user.company_ids)

    def test_a_user_cannot_be_left_with_no_branch_at_all(self):
        """An account allowed nothing sees nothing, which reads as broken rather than restricted."""
        user = self._user('branch.empty', self.branch_a)
        with self.assertRaises(ValidationError):
            user.branch_ids = [(5, 0, 0)]

    def test_the_active_company_follows_when_it_is_taken_away(self):
        user = self._user('branch.active', self.branch_a | self.branch_b)
        user.company_id = self.branch_b.branch_company_id
        user.branch_ids = [(6, 0, self.branch_a.ids)]
        self.assertIn(user.company_id, user.company_ids,
                      "the active company has to stay one of the allowed ones")

    # ------------------------------------------------- a new hire lands in their own branch

    def test_a_new_hire_lands_in_the_branch_company_not_the_active_one(self):
        """Created while standing in the parent, as an administrator always is."""
        parent = self.env.ref('base.main_company')
        person = self.env['hr.employee'].with_company(parent).create({
            'name': "New Hire", 'private_phone': '01012345678',
            'department_id': self.branch_a.id,
        })
        self.assertEqual(
            person.company_id, self.branch_a.branch_company_id,
            "a new hire left on the active company is invisible to their own branch, because "
            "every branch rule filters on company -- and nothing raises to say so")

    def test_a_new_hire_in_a_section_of_a_branch_lands_in_that_branch(self):
        section = self.env['hr.department'].create(
            {'name': "Test Section", 'parent_id': self.branch_a.id})
        self.assertFalse(section.branch_company_id,
                         "a section must not own a company of its own, or one branch's staff "
                         "would be split across two companies")
        person = self.env['hr.employee'].with_company(self.env.ref('base.main_company')).create({
            'name': "Section Hire", 'private_phone': '01012345678',
            'department_id': section.id,
        })
        self.assertEqual(person.company_id, self.branch_a.branch_company_id)

    def test_a_transfer_moves_the_person_to_the_new_branch_company(self):
        person = self._employee("Transferred", self.branch_a)
        person.department_id = self.branch_b
        self.assertEqual(
            person.company_id, self.branch_b.branch_company_id,
            "keeping the old company after a transfer hides the person from both branches: the "
            "old rule no longer matches the department, the new one no longer matches the company")

    def test_an_employee_outside_the_branch_tree_is_left_alone(self):
        outside = self.env['hr.department'].create({'name': "Not A Branch"})
        person = self.env['hr.employee'].create({
            'name': "Outsider", 'private_phone': '01012345678',
            'department_id': outside.id,
        })
        self.assertNotIn(person.company_id,
                         (self.branch_a | self.branch_b).mapped('branch_company_id'))

    def test_the_walk_answers_for_a_section_and_stops_at_the_branch(self):
        section = self.env['hr.department'].create(
            {'name': "Deep Section", 'parent_id': self.branch_a.id})
        nested = self.env['hr.department'].create(
            {'name': "Deeper Still", 'parent_id': section.id})
        self.assertEqual(nested._retail_owning_branch_company(),
                         self.branch_a.branch_company_id)
