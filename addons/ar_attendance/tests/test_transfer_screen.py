"""The one transfer screen: moved or covering, with the number on the other
branch's terminal in the same step, and the person's branches and fingerprints told in one tab."""
from datetime import date

from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestTransferScreen(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.old = self._department(name="Screen Old Branch")
        self.new = self._department(name="Screen New Branch")
        self.old_device = self._device(department=self.old, serial_number='SCREEN0001')
        self.new_device = self._device(department=self.new, serial_number='SCREEN0002')
        self.employee = self._employee(name="Screen Subject", badge=False)
        self.employee.write({'department_id': self.old.id, 'hire_date': date(2025, 3, 1)})
        self.prefix = self._unique_badge_prefix()
        self._enrol(self.old_device, self.prefix + '12', self.employee)

    def _wizard(self, **values):
        Wizard = self.env['retail.employee.transfer.wizard'].with_context(
            default_employee_id=self.employee.id)
        return Wizard.create(dict({'to_department_id': self.new.id, 'date': date(2026, 10, 1),
                                   'reason': "Needed there"}, **values))

    def test_a_transfer_with_the_new_number_records_the_second_fingerprint(self):
        wizard = self._wizard(device_user_id=self.prefix + '9012')
        self.assertEqual(wizard.device_id, self.new_device, "the branch's only terminal")
        self.assertIn("Second", wizard.fingerprint_note)
        self.assertIn("Screen New Branch", wizard.summary)
        wizard.action_confirm()
        self.assertEqual(self.employee.department_id, self.new)
        second = self.employee.enrolment_ids.filtered(lambda e: e.device_id == self.new_device)
        self.assertEqual((second.device_user_id, second.fingerprint_order),
                         (self.prefix + '9012', 2))

    def test_covering_leaves_the_person_and_their_days_where_they_are(self):
        day = self.env['retail.attendance.day'].create({
            'employee_id': self.employee.id, 'date': date(2026, 10, 5), 'state': 'ok'})
        self._wizard(kind='cover', date_end=date(2026, 10, 20),
                     device_user_id=self.prefix + '340').action_confirm()
        self.assertEqual(self.employee.department_id, self.old)
        self.assertEqual(self.employee._retail_department_on(date(2026, 10, 10)), self.old)
        self.assertEqual(day.department_id, self.old)
        cover = self.employee.retail_transfer_ids
        self.assertEqual((cover.kind, cover.date_end), ('cover', date(2026, 10, 20)))
        self.assertTrue(self.employee.enrolment_ids.filtered(
            lambda e: e.device_id == self.new_device))

    def test_the_tab_tells_the_story_with_each_fingerprint(self):
        self._wizard(kind='cover', date=date(2026, 8, 5), date_end=date(2026, 8, 20),
                     device_user_id=self.prefix + '340').action_confirm()
        self._wizard(date=date(2026, 10, 1)).action_confirm()
        story = str(self.employee.retail_branch_history)
        for text in ("Joined at Screen Old Branch", "First fingerprint", self.prefix + '12',
                     "Covered Screen New Branch", "Second fingerprint", self.prefix + '340',
                     "Moved to Screen New Branch"):
            self.assertIn(text, story)
        self.assertLess(story.index("Joined"), story.index("Covered"))
        self.assertLess(story.index("Covered"), story.index("Moved"))

    def test_a_correction_is_behind_the_small_link(self):
        wizard = self._wizard()
        wizard.action_correction()
        self.assertEqual(wizard.kind, 'correction')
        wizard.action_confirm()
        self.assertEqual(self.employee.department_id, self.new)
        self.assertFalse(self.employee.retail_transfer_ids)

    def test_the_branch_is_picked_from_branches_and_the_section_follows(self):
        """-- every section of every branch
        was in the list. The person keeps their section where the new branch has one."""
        root = self.env.ref('ar_hr.branches_department')
        first = self._department(name="Screen Branch A", parent_id=root.id)
        second = self._department(name="Screen Branch B", parent_id=root.id)
        receiving = self._department(name="Screen Receiving", parent_id=first.id)
        theirs = self._department(name="Screen Receiving", parent_id=second.id)
        self.employee.department_id = receiving

        wizard = self.env['retail.employee.transfer.wizard'].with_context(
            default_employee_id=self.employee.id).create({
                'to_branch_id': second.id, 'date': date(2026, 10, 1), 'reason': "Needed there"})

        self.assertIn(second, wizard.site_ids)
        self.assertNotIn(receiving, wizard.site_ids)
        self.assertNotIn(theirs, wizard.site_ids)
        self.assertEqual(wizard.to_department_id, theirs)

        bare = self._department(name="Screen Branch C", parent_id=root.id)
        wizard.to_branch_id = bare
        self.assertEqual(wizard.to_department_id, bare, "no such section there: the branch")

    def test_working_in_both_branches_keeps_the_branch_and_ends_with_its_button(self):
        """somebody working in more than one branch, said as such."""
        wizard = self._wizard(move='both', date_end=date(2026, 12, 31),
                              device_user_id=self.prefix + '777')
        self.assertEqual(wizard.kind, 'cover')
        self.assertIn("as well", wizard.summary)
        wizard.action_confirm()

        both = self.employee.retail_transfer_ids
        self.assertEqual(self.employee.department_id, self.old)
        self.assertFalse(both.date_end, "working in both has no end date")
        self.assertEqual(both.situation, 'both')

        both.action_retail_end()
        self.assertTrue(both.date_end)
        self.assertEqual(both.situation, 'cover')

    def test_the_list_opens_the_screen_for_any_employee(self):
        action = self.env['retail.employee.transfer'].action_retail_new()
        self.assertEqual(action['res_model'], 'retail.employee.transfer.wizard')
        self.assertFalse(action['context'].get('default_employee_id'))
        wizard = self.env['retail.employee.transfer.wizard'].create({
            'employee_id': self.employee.id, 'to_department_id': self.new.id,
            'date': date(2026, 10, 1), 'reason': "Picked on the screen"})
        wizard.action_confirm()
        self.assertEqual(self.employee.department_id, self.new)
