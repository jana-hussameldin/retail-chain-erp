"""HR can already reach Recruitment, without a second group appointed by hand.

hr_recruitment's own groups are entirely separate from ours, and menu_hr_recruitment_root is gated
on them alone -- so before this, an HR Manager who could read and write every employee record still
could not see a single job position, and the app icon never appeared on their home screen at all.
That, not a broken button, was why the owner could not find it.
"""
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestRecruitmentAccess(TransactionCase):

    def test_an_hr_manager_already_holds_full_recruitment_access(self):
        user = new_test_user(self.env, login='rc_recruit_hrm', groups='hr.group_hr_manager')

        self.assertTrue(user.has_group('hr_recruitment.group_hr_recruitment_manager'))

    def test_an_hr_officer_holds_the_working_level(self):
        user = new_test_user(self.env, login='rc_recruit_hru', groups='hr.group_hr_user')

        self.assertTrue(user.has_group('hr_recruitment.group_hr_recruitment_user'))
        self.assertFalse(user.has_group('hr_recruitment.group_hr_recruitment_manager'),
                         "the working level, not full administration")

    def test_the_recruitment_app_icon_is_now_visible_to_an_hr_officer(self):
        user = new_test_user(self.env, login='rc_recruit_menu', groups='hr.group_hr_user')

        visible = self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()

        self.assertIn(self.env.ref('hr_recruitment.menu_hr_recruitment_root').id, visible)

    def test_a_plain_user_still_has_no_recruitment_access(self):
        """The fix reaches HR through our own roles -- it does not open the app to everybody."""
        user = new_test_user(self.env, login='rc_recruit_plain', groups='base.group_user')

        self.assertFalse(user.has_group('hr_recruitment.group_hr_recruitment_user'))
        visible = self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()
        self.assertNotIn(self.env.ref('hr_recruitment.menu_hr_recruitment_root').id, visible)

    # ------------------------------------------------------------------ the backfill itself

    # Only this one is tested here: on this Odoo version, writing implied_ids onto the group itself
    # was found to already reach every existing member directly -- every real HR account checked
    # already carried the recruitment group with no backfill involved, and two attempts at
    # reproducing "an account from before the implication existed" inside a TransactionCase could
    # not make that member end up without it either. The backfill in res_groups.py stays wired: it
    # is idempotent and only adds a group real policy already grants, so it costs nothing if the gap
    # it was written for turns out not to exist here. What is safe to assert regardless of that open
    # question is the one thing this loop actually controls: it never touches a user outside the two
    # HR groups.
    def test_backfill_does_not_reach_a_plain_user(self):
        user = new_test_user(self.env, login='rc_recruit_backfill_plain', groups='base.group_user')

        self.env['res.groups']._retail_backfill_recruitment_access()

        self.assertFalse(user.has_group('hr_recruitment.group_hr_recruitment_user'))



@tagged('post_install', '-at_install')
class TestDepartmentsOpenForEveryone(TransactionCase):

    def test_the_departments_screen_opens_for_somebody_outside_recruitment(self):
        """Its hires and openings counts read the job's recruitment-only "Hired" figure."""
        user = new_test_user(self.env, login='rc_dept_gm', groups='base.group_user,ar_hr.group_ceo')
        Department = self.env['hr.department'].with_user(user)
        Department.web_search_read([], {'new_hired_employee': {}, 'expected_employee': {},
                                        'name': {}}, limit=5)

    # ------------------------------------------------------------------ the operations manager

    def test_the_operations_manager_works_the_applications(self):
        """His dashboard said the recruitment figures were not available to
        him: the cards are built with the viewer's own rights, and he held none of
        hr_recruitment's groups."""
        user = new_test_user(self.env, login='rc_recruit_ops',
                             groups='base.group_user,ar_hr.group_operations_manager')

        self.assertTrue(user.has_group('hr_recruitment.group_hr_recruitment_user'))
        self.assertFalse(user.has_group('hr_recruitment.group_hr_recruitment_manager'),
                         "the working level, not the hiring stages and interview forms")
        visible = self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()
        self.assertIn(self.env.ref('hr_recruitment.menu_hr_recruitment_root').id, visible)

    def test_the_operations_manager_is_not_narrowed_to_his_own_interviews(self):
        """The group alone is not enough: hr_recruitment's interviewer rule limits a holder to
        the applicants he is interviewing, so the list opens empty and every figure counts zero
        with nothing on screen to say why."""
        user = new_test_user(self.env, login='rc_recruit_ops_rule',
                             groups='base.group_user,ar_hr.group_operations_manager')
        job = self.env['hr.job'].create({'name': "Shift leader, recruitment rule test"})
        applicant = self.env['hr.applicant'].create({
            'partner_name': "متقدم لاختبار قاعدة التشغيل", 'job_id': job.id})

        found = self.env['hr.applicant'].with_user(user).search([('id', '=', applicant.id)])

        self.assertEqual(found, applicant, "he reads an application nobody appointed him to")
        self.assertIn(job, self.env['hr.job'].with_user(user).search([('id', '=', job.id)]))
