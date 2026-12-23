from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestNoDemoData(RetailAttendanceCase):
    """Odoo's sample attendance scenario must never run against this database.

    Not a hypothetical: the Attendances list is empty until pairing is built, so the onboarding
    helper shows, and its "Load sample data" button was clicked. It cannot succeed here -- the
    demo employees carry non-Egyptian phone numbers that ar_hr rejects -- so it dies
    part-way through a multi-file scenario load.
    """

    def test_the_sample_data_offer_is_never_shown(self):
        """The template gates the whole button on this, so True removes it from the screen."""
        self.assertTrue(self.env['hr.attendance'].has_demo_data())

    def test_loading_the_sample_data_is_refused_with_a_reason(self):
        """The action stays reachable by URL and in developer mode, so refusing it explicably
        matters more than hiding the button."""
        with self.assertRaises(UserError) as caught:
            self.env['hr.attendance']._load_demo_data()
        self.assertIn("Sample attendance data is disabled", str(caught.exception))

    def test_the_refusal_happens_before_any_scenario_file_is_touched(self):
        """The original failure left a half-applied scenario behind. Refusing first means the
        database is never partially seeded with fictional employees."""
        before = self.env['hr.employee'].with_context(active_test=False).search_count([])
        with self.assertRaises(UserError):
            self.env['hr.attendance']._load_demo_data()
        after = self.env['hr.employee'].with_context(active_test=False).search_count([])
        self.assertEqual(before, after)

    def test_our_real_punches_are_not_attendance_records(self):
        """A guard on the assumption the whole design rests on: raw punches live in their own
        table, so nothing that touches hr.attendance can reach them."""
        device = self._device(serial_number='NODEMO0001')
        punch = self._punch(device, '1', when='2026-08-24 08:00:00')
        self.assertEqual(punch._name, 'retail.attendance.punch')
        self.assertFalse(punch.attendance_id)
