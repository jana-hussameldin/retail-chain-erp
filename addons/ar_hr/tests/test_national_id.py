from odoo.exceptions import ValidationError
from odoo.tests import tagged

from odoo.addons.ar_hr.tests.common import VALID_NATIONAL_ID, RetailHrCase


@tagged('post_install', '-at_install')
class TestNationalId(RetailHrCase):
    """The card number is not required by the model, but must be exactly 14 digits once filled
    in, unique across employees, and its absence is tracked rather than ignored.

    The form still marks it required for anyone who is not a foreign worker. The model does not,
    because an employee can legitimately reach this database before anyone has collected it."""

    def test_valid_national_id_is_accepted(self):
        employee = self._create_employee(identification_id=VALID_NATIONAL_ID)
        self.assertEqual(employee.identification_id, VALID_NATIONAL_ID)

    def test_an_employee_may_be_created_without_a_card_number(self):
        """It used to raise, and that closed a legitimate route: staff imported from a biometric
        terminal are known by name and badge long before anyone has collected card numbers, and a
        model that refuses them cannot be given the punches those people have already made."""
        employee = self._create_employee(identification_id=False)
        self.assertFalse(employee.identification_id)

    def test_a_missing_card_number_raises_a_reminder(self):
        """The guarantee moved rather than went: a blank is visible unfinished work."""
        employee = self._create_employee(identification_id=False)
        self.assertTrue(employee.national_id_reminder_activity_id)

    def test_whitespace_counts_as_missing_not_as_a_number(self):
        employee = self._create_employee(identification_id='   ')
        self.assertTrue(employee.national_id_reminder_activity_id)

    def test_the_reminder_is_withdrawn_once_the_number_arrives(self):
        employee = self._create_employee(identification_id=False)
        self.assertTrue(employee.national_id_reminder_activity_id)

        employee.identification_id = VALID_NATIONAL_ID
        self.assertFalse(employee.national_id_reminder_activity_id)

    def test_an_employee_with_a_card_number_gets_no_reminder(self):
        employee = self._create_employee(identification_id=VALID_NATIONAL_ID)
        self.assertFalse(employee.national_id_reminder_activity_id)

    def test_a_foreign_worker_is_not_missing_anything(self):
        """They have no Egyptian card to give, so a reminder would be permanent noise."""
        employee = self._create_employee(is_foreign_worker=True, identification_id=False)
        self.assertFalse(employee.national_id_reminder_activity_id)

    def test_ticking_foreign_worker_withdraws_an_existing_reminder(self):
        employee = self._create_employee(identification_id=False)
        self.assertTrue(employee.national_id_reminder_activity_id)

        employee.is_foreign_worker = True
        self.assertFalse(employee.national_id_reminder_activity_id)

    def test_the_nightly_sweep_catches_what_no_form_touched(self):
        """An import never opens a form, so create/write hooks are not the whole story."""
        employee = self._create_employee(identification_id=False)
        employee.national_id_reminder_activity_id.sudo().unlink()
        self.assertFalse(employee.national_id_reminder_activity_id)

        self.env['hr.employee']._cron_remind_missing_national_ids()
        self.assertTrue(employee.national_id_reminder_activity_id)

    def test_only_one_reminder_is_ever_open(self):
        """A second reminder against the same person would train HR to ignore them."""
        employee = self._create_employee(identification_id=False)
        first = employee.national_id_reminder_activity_id

        self.env['hr.employee']._cron_remind_missing_national_ids()
        self.assertEqual(employee.national_id_reminder_activity_id, first)

    def test_foreign_worker_may_have_no_national_id(self):
        """The one exemption: a foreign worker has no Egyptian card to quote."""
        employee = self._create_employee(is_foreign_worker=True, identification_id=False)
        self.assertFalse(employee.identification_id)

    def test_thirteen_digits_are_rejected(self):
        with self.assertRaises(ValidationError):
            self._create_employee(identification_id=VALID_NATIONAL_ID[:-1])

    def test_fifteen_digits_are_rejected(self):
        with self.assertRaises(ValidationError):
            self._create_employee(identification_id=VALID_NATIONAL_ID + '8')

    def test_non_digits_are_rejected(self):
        with self.assertRaises(ValidationError):
            self._create_employee(identification_id='2980101123456A')

    def test_surrounding_whitespace_is_tolerated(self):
        employee = self._create_employee(identification_id=f'  {VALID_NATIONAL_ID}  ')
        self.assertTrue(employee.identification_id)

    def test_foreign_worker_is_exempt(self):
        """Foreign workers are identified by passport and work permit, not an Egyptian national ID."""
        employee = self._create_employee(is_foreign_worker=True, identification_id='X-4471-B')
        self.assertEqual(employee.identification_id, 'X-4471-B')

    def test_unticking_foreign_worker_revalidates(self):
        employee = self._create_employee(is_foreign_worker=True, identification_id='X-4471-B')
        with self.assertRaises(ValidationError):
            employee.is_foreign_worker = False
            self.env.flush_all()

    def test_later_edits_are_validated_too(self):
        employee = self._create_employee(identification_id=VALID_NATIONAL_ID)
        with self.assertRaises(ValidationError):
            employee.identification_id = '123'
            self.env.flush_all()

    def test_clearing_a_national_id_raises_a_reminder_rather_than_an_error(self):
        """Same trade as creating without one: the record stays usable and the gap stays visible."""
        employee = self._create_employee(identification_id=VALID_NATIONAL_ID)
        self.assertFalse(employee.national_id_reminder_activity_id)

        employee.identification_id = False
        self.env.flush_all()

        self.assertFalse(employee.identification_id)
        self.assertTrue(employee.national_id_reminder_activity_id)

    def test_clearing_is_allowed_once_marked_a_foreign_worker(self):
        employee = self._create_employee(identification_id=VALID_NATIONAL_ID)
        employee.write({'is_foreign_worker': True, 'identification_id': False})
        self.env.flush_all()
        self.assertFalse(employee.identification_id)

    def test_duplicate_national_id_between_employees_is_rejected(self):
        self._create_employee(identification_id=VALID_NATIONAL_ID)
        with self.assertRaises(ValidationError):
            self._create_employee(name="Second Employee", identification_id=VALID_NATIONAL_ID)

    def test_editing_to_a_duplicate_national_id_is_rejected(self):
        self._create_employee(identification_id=VALID_NATIONAL_ID)
        other = self._create_employee(name="Second Employee", identification_id='29801011234568')
        with self.assertRaises(ValidationError):
            other.identification_id = VALID_NATIONAL_ID
            self.env.flush_all()

    def test_two_employees_without_a_national_id_do_not_collide(self):
        self._create_employee()
        self._create_employee(name="Second Employee")

    def test_duplicate_check_ignores_surrounding_whitespace(self):
        """Without normalizing the stored value, ' 298...567 ' and '298...567' would both pass
        the format check yet compare unequal, letting a duplicate slip past the check below."""
        self._create_employee(identification_id=VALID_NATIONAL_ID)
        with self.assertRaises(ValidationError):
            self._create_employee(name="Second Employee", identification_id=f'  {VALID_NATIONAL_ID}  ')

    def test_national_id_is_stored_without_surrounding_whitespace(self):
        employee = self._create_employee(identification_id=f'  {VALID_NATIONAL_ID}  ')
        self.assertEqual(employee.identification_id, VALID_NATIONAL_ID)

    def test_a_promoted_employee_keeps_their_own_national_id(self):
        """create_version (called on every promotion) copies identification_id forward onto
        the new hr.version row -- that must never look like a duplicate against the employee's
        own earlier version."""
        employee = self._create_employee(identification_id=VALID_NATIONAL_ID)
        promoted_version = employee.create_version({'date_version': '2027-01-01'})
        self.env.flush_all()
        self.assertEqual(promoted_version.identification_id, VALID_NATIONAL_ID)
