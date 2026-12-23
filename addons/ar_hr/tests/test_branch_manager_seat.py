"""Whoever HR makes a branch manager becomes the manager of that branch."""
from odoo.tests import TransactionCase, tagged
from odoo.tools import is_html_empty

from odoo.addons.ar_hr.models.retail_job_descriptions import job_level


@tagged('post_install', '-at_install')
class TestBranchManagerSeat(TransactionCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self.env['hr.department'].create(
            {'name': "فرع مقعد المدير", 'parent_id': root.id})
        # The people of a branch sit in its sections, which is where a manager is often filed too.
        self.section = self.env['hr.department'].create(
            {'name': "تشغيل مقعد المدير", 'parent_id': self.branch.id})
        Job = self.env['hr.job']
        self.manager_job = Job.create({'name': "مدير فرع"})
        self.deputy_job = Job.create({'name': "نائب مدير الفرع"})
        self.cashier_job = Job.create({'name': "كاشير"})

    def _employee(self, name, job, department=None, **values):
        return self.env['hr.employee'].create(dict(
            {'name': name, 'job_id': job.id, 'department_id': (department or self.section).id},
            **values))

    def test_a_new_branch_manager_takes_the_seat_from_a_section(self):
        manager = self._employee("مدير جديد", self.manager_job)

        self.assertEqual(self.branch.manager_id, manager,
                         "the branch's seat, not the section he is filed under")
        self.assertFalse(self.section.manager_id)

    def test_making_someone_branch_manager_later_takes_the_seat_from_the_one_before(self):
        before = self._employee("المدير القديم", self.manager_job)
        promoted = self._employee("كاشير بيترقى", self.cashier_job)
        self.assertEqual(self.branch.manager_id, before)

        promoted.job_id = self.manager_job

        self.assertEqual(self.branch.manager_id, promoted)

    def test_typing_the_title_by_hand_counts_too(self):
        employee = self._employee("بعنوان مكتوب", self.cashier_job)

        employee.job_title = "مدير الفرع"

        self.assertEqual(self.branch.manager_id, employee)

    def test_the_deputy_stays_a_deputy(self):
        manager = self._employee("المدير", self.manager_job)
        self._employee("النائب", self.deputy_job)

        self.assertEqual(self.branch.manager_id, manager)

    def test_a_title_changed_away_leaves_the_seat_filled(self):
        # Emptied, the branch would name nobody until HR noticed.
        manager = self._employee("المدير", self.manager_job)

        manager.job_id = self.cashier_job

        self.assertEqual(self.branch.manager_id, manager)

    def test_moving_a_manager_to_another_branch_seats_him_there(self):
        root = self.env.ref('ar_hr.branches_department')
        other = self.env['hr.department'].create(
            {'name': "فرع تاني لمقعد المدير", 'parent_id': root.id})
        manager = self._employee("مدير بيتنقل", self.manager_job)

        manager.department_id = other

        self.assertEqual(other.manager_id, manager)

    def test_head_office_and_departments_outside_the_branches_are_left_alone(self):
        outside = self.env['hr.department'].create({'name': "قسم برة الفروع"})

        self._employee("مدير برة الفروع", self.manager_job, department=outside)

        self.assertFalse(outside.manager_id)

    def test_staff_of_the_branch_itself_follow_the_new_manager(self):
        before = self._employee("المدير القديم", self.manager_job, department=self.branch)
        clerk = self._employee("موظف في الفرع نفسه", self.cashier_job, department=self.branch,
                               parent_id=before.id)

        self._employee("المدير الجديد", self.manager_job, department=self.branch)

        self.assertEqual(clerk.parent_id, self.branch.manager_id)

    # ------------------------------------------------------------------

    def _other_branch(self, name):
        root = self.env.ref('ar_hr.branches_department')
        return self.env['hr.department'].create({'name': name, 'parent_id': root.id})

    def _notes(self, department):
        # What was written for HR to read; field tracking carries no body of its own.
        return department.message_ids.filtered(lambda m: not is_html_empty(m.body))

    def test_moving_a_manager_away_empties_the_seat_he_left(self):
        """He kept it, and was still named as the manager of the branch he had left."""
        other = self._other_branch("فرع بيستقبل المدير")
        manager = self._employee("مدير بيتنقل ويسيب", self.manager_job)
        self.assertEqual(self.branch.manager_id, manager)

        manager.department_id = other

        self.assertEqual(other.manager_id, manager)
        self.assertFalse(self.branch.manager_id)
        self.assertTrue(self._notes(self.branch), "the branch he left is told it needs a manager")

    def test_a_seat_set_by_hand_is_emptied_too_when_its_holder_moves(self):
        other = self._other_branch("فرع لكاشير كان ماسك")
        cashier = self._employee("كاشير ماسك الفرع", self.cashier_job)
        self.branch.manager_id = cashier

        cashier.department_id = other

        self.assertFalse(self.branch.manager_id)
        self.assertFalse(other.manager_id, "a cashier takes no seat where he arrives")

    def test_moving_between_sections_of_the_same_branch_keeps_the_seat(self):
        manager = self._employee("مدير بين الأقسام", self.manager_job)
        section = self.env['hr.department'].create(
            {'name': "قسم تاني في نفس الفرع", 'parent_id': self.branch.id})

        manager.department_id = section

        self.assertEqual(self.branch.manager_id, manager)

    def test_taking_the_seat_from_a_working_manager_is_said_on_the_branch(self):
        before = self._employee("المدير اللي اتشال", self.manager_job)
        notes_before = self._notes(self.branch)

        after = self._employee("المدير اللي جه", self.manager_job)

        self.assertEqual(self.branch.manager_id, after)
        new_notes = self._notes(self.branch) - notes_before
        self.assertTrue(new_notes)
        self.assertIn(before.name, new_notes[0].body)

    def test_an_assistant_or_secretary_of_the_manager_is_not_the_manager(self):
        """«مساعد مدير فرع» was read as the branch manager and took the real one's seat."""
        manager = self._employee("المدير الحقيقي", self.manager_job)
        Job = self.env['hr.job']
        for title in ("مساعد مدير فرع", "سكرتير مدير الفرع", "سكرتيرة مدير الفرع",
                      "Assistant Branch Manager", "Branch Manager Secretary"):
            self._employee("مساعد %s" % title, Job.create({'name': title}))
            self.assertEqual(self.branch.manager_id, manager, title)
            self.assertEqual(job_level(title), 'operations', title)
        self.assertEqual(job_level("مدير فرع"), 'gm')
        self.assertEqual(job_level("Branch Manager"), 'gm')

    def test_a_former_manager_back_from_the_archive_leaves_the_current_one_seated(self):
        former = self._employee("المدير السابق", self.manager_job)
        former.active = False
        current = self._employee("المدير الحالي", self.manager_job)
        self.assertEqual(self.branch.manager_id, current)
        notes_before = self._notes(self.branch)

        former.active = True

        self.assertEqual(self.branch.manager_id, current)
        self.assertTrue(self._notes(self.branch) - notes_before, "HR is told to decide")

    def test_a_former_manager_back_from_the_archive_fills_an_empty_seat(self):
        former = self._employee("المدير اللي رجع", self.manager_job)
        former.active = False
        self.branch.manager_id = False

        former.active = True

        self.assertEqual(self.branch.manager_id, former)
