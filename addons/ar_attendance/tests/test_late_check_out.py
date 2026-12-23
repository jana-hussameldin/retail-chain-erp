"""A check-out the branch PC sent a day late still pairs with its check-in."""
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase
from odoo.addons.ar_attendance.tests.test_absence import AbsenceSetup


@tagged('post_install', '-at_install')
class TestLateCheckOut(AbsenceSetup, RetailAttendanceCase):

    def test_a_check_out_that_arrives_a_day_late_pairs_with_the_parked_check_in(self):
        self._roster()
        check_in = self._punch(self.device, 'D1', when='%s 06:00:00' % self.day)
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self.assertEqual(check_in.state, 'review', "no check-out yet, and its grace has run out")

        check_out = self._punch(self.device, 'D1', when='%s 14:00:00' % self.day)
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)

        self.assertTrue(check_in.attendance_id)
        self.assertEqual(check_in.attendance_id, check_out.attendance_id)

    def test_the_repair_asks_why_the_scan_was_parked_not_how_it_was_worded(self):
        """The engine found the parked check-in by its own Arabic sentence, so any rewording of
        the sentence switched the repair off without a sound."""
        self._roster()
        check_in = self._punch(self.device, 'D1', when='%s 06:00:00' % self.day)
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self.assertEqual(check_in.review_reason, 'no_check_out')
        check_in.sudo().error_message = "Reworded for the screen"

        check_out = self._punch(self.device, 'D1', when='%s 14:00:00' % self.day)
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)

        self.assertEqual(check_in.attendance_id, check_out.attendance_id)
        self.assertFalse(check_in.review_reason, "a paired scan is parked for no reason")

    def test_the_scans_parked_before_the_reason_existed_get_it_from_their_sentence(self):
        import importlib.util
        from odoo.modules.module import get_module_path
        path = '%s/migrations/19.0.1.39.0/post-review_reason_from_the_sentence.py' % (
            get_module_path('ar_attendance'))
        spec = importlib.util.spec_from_file_location('review_reason_migration', path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        parked = self._punch(self.device, 'D1', when='%s 06:00:00' % self.day)
        rest = self._punch(self.device, 'D1', when='%s 09:00:00' % self.day)
        self.env.cr.execute("""
            UPDATE retail_attendance_punch SET state = 'review', review_reason = NULL,
                   error_message = CASE WHEN id = %s THEN %s ELSE %s END
             WHERE id IN %s""", (parked.id, "لا يوجد انصراف بعد هذه البصمة",
                                 "يوم راحة (2026-08-05) وسُجّلت بصمة", (parked.id, rest.id)))

        migration.migrate(self.env.cr, '19.0.1.38.0')

        (parked | rest).invalidate_recordset()
        self.assertEqual((parked.review_reason, rest.review_reason), ('no_check_out', 'rest_day'))
