"""The menus merged and opened (owner's approved merges 2 and 3)."""
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestMenusMerged(TransactionCase):

    def _visible(self, user):
        return self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()

    def _roots(self, user):
        return set(self.env['ir.ui.menu'].with_user(user).load_menus(False)['root']['children'])

    # ------------------------------------------------------------------ the Employees bar

    def test_the_employees_bar_groups_its_entries_in_two_dropdowns(self):
        root = self.env.ref('hr.menu_hr_root')
        employment = self.env.ref('ar_hr.menu_hr_employment')
        hiring = self.env.ref('ar_hr.menu_hr_hiring')
        self.assertEqual(employment.parent_id, root)
        self.assertEqual(hiring.parent_id, root)
        for header in (employment, hiring):
            with self.subTest(header=header.name):
                self.assertFalse(header.action, "a dropdown, not a screen")
                self.assertFalse(header.group_ids, "shown only through a visible entry")

        placed = {
            'ar_hr.menu_resignation': employment,
            'ar_hr.menu_retail_departure': employment,
            'ar_payroll.menu_retail_directive': employment,
            'ar_recruitment.menu_staffing_request': hiring,
            'ar_recruitment.menu_applicant_evaluation': hiring,
            'ar_recruitment.menu_applicant_decision': hiring,
            'ar_recruitment.menu_probation_review': hiring,
        }
        for xmlid, header in placed.items():
            menu = self.env.ref(xmlid, raise_if_not_found=False)
            if menu:
                with self.subTest(menu=xmlid):
                    self.assertEqual(menu.parent_id, header)

    def test_the_roles_screen_moved_to_settings_and_stays_hidden(self):
        menu = self.env.ref('ar_hr.menu_retail_roles')
        self.assertEqual(menu.parent_id, self.env.ref('base.menu_users'))
        self.assertFalse(menu.active, "the owner hid it on 2026-09-22")

    def test_a_dropdown_shows_only_through_an_entry_the_user_sees(self):
        officer = new_test_user(self.env, login='rc_merged_hr',
                                groups='base.group_user,hr.group_hr_user')
        plain = new_test_user(self.env, login='rc_merged_plain', groups='base.group_user')
        employment = self.env.ref('ar_hr.menu_hr_employment')

        self.assertIn(employment.id, self._visible(officer), "HR reads resignations")
        self.assertNotIn(employment.id, self._visible(plain))
        self.assertNotIn(self.env.ref('ar_hr.menu_hr_hiring').id, self._visible(plain))

    # ------------------------------------------------------------------ the skills dropdown

    def test_learning_is_folded_into_one_skills_and_training_dropdown(self):
        learning = self.env.ref('hr_skills.hr_skill_learning_menu', raise_if_not_found=False)
        if not learning:
            self.skipTest("hr_skills is not installed")
        reporting = self.env.ref('hr.hr_menu_hr_reports')

        self.assertEqual(reporting.name, "Skills and Training")
        self.assertFalse(learning.active)
        for xmlid in ('hr_skills.hr_certification_menu',
                      'hr_skills.menu_learnings_training_attendances',
                      'hr_skills.hr_employee_skill_report_menu'):
            with self.subTest(menu=xmlid):
                self.assertEqual(self.env.ref(xmlid).parent_id, reporting)

    def test_the_skills_and_training_dropdown_is_off_the_bar(self):
        """the administrator's bar included."""
        reporting = self.env.ref('hr.hr_menu_hr_reports')
        reporting.active = True

        self.env['ir.ui.menu']._retail_fold_learning_into_reporting()

        self.assertFalse(reporting.active)

    def test_hr_skills_upgrade_putting_them_back_is_undone_on_the_next_run(self):
        learning = self.env.ref('hr_skills.hr_skill_learning_menu', raise_if_not_found=False)
        if not learning:
            self.skipTest("hr_skills is not installed")
        certifications = self.env.ref('hr_skills.hr_certification_menu')
        certifications.parent_id = learning

        self.env['ir.ui.menu']._retail_fold_learning_into_reporting()

        self.assertEqual(certifications.parent_id, self.env.ref('hr.hr_menu_hr_reports'))

    def test_the_arabic_label_follows_the_rename_but_not_a_hand_choice(self):
        """The core Arabic "إعداد التقارير" stayed over a dropdown of skills: an English rename
        never reached it."""
        self.env['res.lang']._activate_lang('ar_001')
        menu = self.env.ref('hr.hr_menu_hr_reports')
        menu.update_field_translations('name', {'ar_001': "إعداد التقارير"})

        self.env['ir.ui.menu']._retail_apply_menu_renames()
        self.assertEqual(menu.with_context(lang='ar_001').name, "المهارات والتدريب")

        menu.update_field_translations('name', {'ar_001': "اسم اختاره قسم الموارد البشرية"})
        self.env['ir.ui.menu']._retail_apply_menu_renames()
        self.assertEqual(menu.with_context(lang='ar_001').name, "اسم اختاره قسم الموارد البشرية")

    def test_a_core_menu_left_in_english_gets_odoos_arabic(self):
        """stood in English on the Arabic Recruitment menu."""
        self.env['res.lang']._activate_lang('ar_001')
        Menu = self.env['ir.ui.menu']
        departments = self.env.ref('hr.menu_hr_department_kanban')
        self.env.flush_all()
        # Never received the Arabic at all.
        self.env.cr.execute("UPDATE ir_ui_menu SET name = name - 'ar_001' WHERE id = %s",
                            (departments.id,))
        departments.invalidate_recordset(['name'])
        self.assertEqual(departments.with_context(lang='ar_001').name, "Departments")

        Menu._retail_fill_missing_arabic()
        self.assertEqual(departments.with_context(lang='ar_001').name, "الأقسام")

        # The English stored under the Arabic key is replaced the same way.
        departments.update_field_translations('name', {'ar_001': "Departments"})
        Menu._retail_fill_missing_arabic()
        self.assertEqual(departments.with_context(lang='ar_001').name, "الأقسام")

        # A name HR chose is theirs.
        departments.update_field_translations('name', {'ar_001': "الفروع والإدارات"})
        Menu._retail_fill_missing_arabic()
        self.assertEqual(departments.with_context(lang='ar_001').name, "الفروع والإدارات")

    # ------------------------------------------------------------------ apps for the administrator

    def test_apps_and_website_are_the_administrators_alone(self):
        apps = self.env.ref('base.menu_management')
        website = self.env.ref('website.menu_website_configuration', raise_if_not_found=False)
        apps.group_ids = False            # visible to everybody, so only our rule can hide it
        officer = new_test_user(self.env, login='rc_merged_hr',
                                groups='base.group_user,hr.group_hr_user')
        admin = self.env.ref('base.user_admin')
        self.env.registry.clear_cache()

        self.assertNotIn(apps.id, self._roots(officer))
        self.assertIn(apps.id, self._roots(admin))
        if website:
            self.assertNotIn(website.id, self._roots(officer))
            self.assertIn(website.id, self._roots(admin))

    # ------------------------------------------------------------------ the full employee file

    def test_the_general_manager_and_senior_management_open_the_full_employee_file(self):
        menu = self.env.ref('hr.menu_hr_employee_payroll')
        for group in ('ar_hr.group_ceo', 'ar_hr.group_executive_viewer'):
            user = new_test_user(self.env, login='rc_merged_%s' % group.split('.')[1],
                                 groups='base.group_user,%s' % group)
            with self.subTest(group=group):
                self.assertIn(menu.id, self._visible(user))
        plain = new_test_user(self.env, login='rc_merged_staff', groups='base.group_user')
        self.assertNotIn(menu.id, self._visible(plain))
        self.assertIn(self.env.ref('hr.group_hr_user'), menu.group_ids, "HR keeps it")


@tagged('post_install', '-at_install')
class TestCompaniesInEgypt(TransactionCase):

    def test_a_company_with_no_country_is_given_egypt_and_one_with_a_country_is_not(self):
        Company = self.env['res.company']
        bare = Company.create({'name': "Egypt Test Bare Company"})
        bare.country_id = False
        france = Company.create({'name': "Egypt Test French Company",
                                 'country_id': self.env.ref('base.fr').id})

        self.env['hr.contract.type']._retail_companies_in_egypt()

        self.assertEqual(bare.country_id, self.env.ref('base.eg'))
        self.assertEqual(france.country_id, self.env.ref('base.fr'))

    def test_hr_sees_the_employment_types_once_the_company_is_in_egypt(self):
        """hr's record rule shows a contract type inside its own country only: with no country
        on the company, the list and the picker were empty for HR."""
        company = self.env.company
        company.country_id = False
        officer = new_test_user(self.env, login='rc_egypt_hr',
                                groups='base.group_user,hr.group_hr_user',
                                company_id=company.id, company_ids=[company.id])
        annual = self.env.ref('ar_hr.contract_type_annual')
        Types = self.env['hr.contract.type'].with_user(officer).with_company(company)
        self.assertNotIn(annual, Types.search([]))

        self.env['hr.contract.type']._retail_companies_in_egypt()
        self.env.invalidate_all()

        self.assertIn(annual, Types.search([]))


@tagged('post_install', '-at_install')
class TestUnusedMenusHidden(TransactionCase):
    """Odoo screens nothing here uses, taken off everybody's menus but the administrator's
."""

    def _menus(self, user):
        return self.env['ir.ui.menu'].with_user(user).load_menus(False)

    def test_hr_no_longer_sees_them_and_the_administrator_still_does(self):
        hr = new_test_user(self.env, login='rc_unused_hr', groups=(
            'base.group_user,hr.group_hr_user,hr_recruitment.group_hr_recruitment_manager,'
            'hr_attendance.group_hr_attendance_manager'))
        seen = self._menus(hr)
        admin_seen = self._menus(self.env.ref('base.user_admin'))
        # Not the stages: Odoo shows those in debug mode only, to anybody.
        for xmlid in ('hr_recruitment.menu_hr_recruitment_degree',
                      'hr.menu_config_plan_plan'):
            menu = self.env.ref(xmlid, raise_if_not_found=False)
            if not menu:
                continue
            with self.subTest(menu=xmlid):
                self.assertNotIn(menu.id, seen)
                self.assertIn(menu.id, admin_seen)
        # A child of a hidden dropdown goes with it.
        skills = self.env.ref('hr_skills.hr_certification_menu', raise_if_not_found=False)
        if skills:
            self.assertNotIn(skills.id, seen)
        # What HR does use stays.
        for xmlid in ('hr_recruitment.menu_hr_recruitment_root',
                      'hr_recruitment.menu_hr_applicant_refuse_reason'):
            with self.subTest(kept=xmlid):
                self.assertIn(self.env.ref(xmlid).id, seen)

    def test_utms_says_what_it_is(self):
        menu = self.env.ref('hr_recruitment.menu_hr_recruitment_utm')
        menu.update_field_translations('name', {'en_US': "UTMs"})
        menu.with_context(lang='en_US').name = "UTMs"
        self.env['ir.ui.menu']._retail_apply_menu_renames()
        self.assertEqual(menu.with_context(lang='en_US').name, "Applicant Sources")
