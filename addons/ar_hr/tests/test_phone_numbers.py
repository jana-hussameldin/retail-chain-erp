from odoo.exceptions import ValidationError
from odoo.tests import tagged

from odoo.addons.ar_hr.tests.common import VALID_PHONE, RetailHrCase


@tagged('post_install', '-at_install')
class TestPhoneNumbers(RetailHrCase):
    """The primary phone is mandatory and must be an 11-digit Egyptian mobile.

    The secondary phone is optional and shorter, so landlines fit.
    """

    def test_valid_primary_phone_is_accepted(self):
        employee = self._create_employee(private_phone=VALID_PHONE)
        self.assertEqual(employee.private_phone, VALID_PHONE)

    def test_an_employee_may_be_created_without_a_phone(self):
        """Odoo's own "Create Employee" button on a user writes the record before any details
        exist. Refusing that was the reason this stopped being required=True."""
        employee = self.env['hr.employee'].create({'name': "From A User Account"})
        self.env.flush_all()
        self.assertFalse(employee.private_phone)

    def test_a_missing_phone_raises_a_reminder(self):
        """The guarantee moved rather than went: no number means visible unfinished work."""
        employee = self.env['hr.employee'].create({'name': "No Number Yet"})
        self.env.flush_all()
        self.assertTrue(employee.phone_reminder_activity_id)
        self.assertIn(employee.name, employee.phone_reminder_activity_id.summary)

    def test_filling_the_phone_in_withdraws_the_reminder(self):
        employee = self.env['hr.employee'].create({'name': "Will Get A Number"})
        self.env.flush_all()
        reminder = employee.phone_reminder_activity_id
        self.assertTrue(reminder)

        employee.private_phone = VALID_PHONE
        self.env.flush_all()

        self.assertFalse(employee.phone_reminder_activity_id)
        self.assertFalse(reminder.exists())

    def test_an_employee_with_a_phone_gets_no_reminder(self):
        employee = self._create_employee()
        self.assertFalse(employee.phone_reminder_activity_id)

    def test_the_reminder_is_never_duplicated(self):
        """Three callers can see the same employee: create, write, and the nightly sweep. A second
        reminder on someone already flagged would teach HR to ignore them."""
        employee = self.env['hr.employee'].create({'name': "Swept Repeatedly"})
        self.env.flush_all()
        first = employee.phone_reminder_activity_id

        for _ in range(3):
            self.env['hr.employee']._cron_remind_missing_phone_numbers()
            self.env.flush_all()

        self.assertEqual(employee.phone_reminder_activity_id, first)

    def test_the_nightly_sweep_catches_an_imported_employee(self):
        """An import bypasses the form, so the sweep is what notices."""
        employee = self.env['hr.employee'].create({'name': "Imported"})
        employee.phone_reminder_activity_id.unlink()
        self.env.flush_all()
        self.assertFalse(employee.phone_reminder_activity_id)

        self.env['hr.employee']._cron_remind_missing_phone_numbers()
        self.env.flush_all()

        self.assertTrue(employee.phone_reminder_activity_id)

    def test_blanking_a_phone_raises_a_reminder_rather_than_an_error(self):
        employee = self._create_employee()
        employee.private_phone = False
        self.env.flush_all()
        self.assertTrue(employee.phone_reminder_activity_id)

    def test_ten_digit_primary_phone_is_rejected(self):
        with self.assertRaises(ValidationError):
            self._create_employee(private_phone=VALID_PHONE[:-1])

    def test_twelve_digit_primary_phone_is_rejected(self):
        with self.assertRaises(ValidationError):
            self._create_employee(private_phone=VALID_PHONE + '9')

    def test_primary_phone_must_start_with_01(self):
        """11 digits alone is not enough: every Egyptian mobile prefix starts with 01."""
        with self.assertRaises(ValidationError):
            self._create_employee(private_phone='02012345678')

    def test_every_operator_prefix_is_accepted(self):
        for prefix in ('010', '011', '012', '015'):
            with self.subTest(prefix=prefix):
                employee = self._create_employee(private_phone=f'{prefix}12345678')
                self.assertTrue(employee.private_phone)

    def test_primary_phone_spacing_is_tolerated(self):
        """HR types numbers the way they read them; spacing should not be a validation error."""
        employee = self._create_employee(private_phone='010 1234 5678')
        self.assertTrue(employee.private_phone)

    def test_primary_phone_dashes_are_tolerated(self):
        employee = self._create_employee(private_phone='010-1234-5678')
        self.assertTrue(employee.private_phone)

    def test_secondary_phone_is_optional(self):
        employee = self._create_employee()
        self.assertFalse(employee.secondary_phone)

    def test_short_landline_secondary_phone_is_accepted(self):
        """An Egyptian landline with its area code is shorter than a mobile."""
        employee = self._create_employee(secondary_phone='0223456789')
        self.assertEqual(employee.secondary_phone, '0223456789')

    def test_seven_digit_secondary_phone_is_accepted(self):
        employee = self._create_employee(secondary_phone='2345678')
        self.assertEqual(employee.secondary_phone, '2345678')

    def test_too_short_secondary_phone_is_rejected(self):
        with self.assertRaises(ValidationError):
            self._create_employee(secondary_phone='12345')

    def test_too_long_secondary_phone_is_rejected(self):
        with self.assertRaises(ValidationError):
            self._create_employee(secondary_phone='012345678901')

    def test_a_bad_secondary_phone_is_refused_even_without_a_primary(self):
        with self.assertRaises(ValidationError):
            self._create_employee(private_phone=False, secondary_phone='12345')

    def test_archiving_withdraws_the_reminders_and_the_sweep_leaves_leavers_alone(self):
        employee = self._create_employee(private_phone=False, identification_id=False)
        phone, card = employee.phone_reminder_activity_id, employee.national_id_reminder_activity_id
        self.assertTrue(phone and card)

        employee.action_archive()
        self.assertFalse(phone.exists())
        self.assertFalse(card.exists())

        self.env['hr.employee']._cron_remind_missing_phone_numbers()
        self.env['hr.employee']._cron_remind_missing_national_ids()
        self.assertFalse(employee.phone_reminder_activity_id)
        self.assertFalse(employee.national_id_reminder_activity_id)

        employee.action_unarchive()
        self.assertTrue(employee.phone_reminder_activity_id)
        self.assertTrue(employee.national_id_reminder_activity_id)
