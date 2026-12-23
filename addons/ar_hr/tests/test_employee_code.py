import re

from psycopg2 import IntegrityError

from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.ar_hr.tests.common import RetailHrCase

CODE_PATTERN = re.compile(r'^GH-\d{4,}$')


@tagged('post_install', '-at_install')
class TestEmployeeCode(RetailHrCase):
    """Every employee carries a unique Retail Chain staff number, assigned without HR typing it."""

    def test_code_is_assigned_automatically(self):
        employee = self._create_employee()
        self.assertTrue(CODE_PATTERN.match(employee.employee_code), employee.employee_code)

    def test_codes_are_sequential(self):
        first = self._create_employee(name="First")
        second = self._create_employee(name="Second")
        self.assertNotEqual(first.employee_code, second.employee_code)
        self.assertEqual(
            int(second.employee_code.removeprefix('GH-')),
            int(first.employee_code.removeprefix('GH-')) + 1,
        )

    def test_code_is_padded_to_four_digits(self):
        """GH-0001 rather than GH-1, so codes sort and line up in a column."""
        employee = self._create_employee()
        self.assertGreaterEqual(len(employee.employee_code.removeprefix('GH-')), 4)

    def test_batch_creation_gives_each_employee_its_own_code(self):
        employees = self.env['hr.employee'].create([
            {'name': "Batch A", 'private_phone': '01012345671'},
            {'name': "Batch B", 'private_phone': '01012345672'},
            {'name': "Batch C", 'private_phone': '01012345673'},
        ])
        codes = employees.mapped('employee_code')
        self.assertEqual(len(set(codes)), 3, codes)

    def test_explicit_code_is_kept(self):
        """Codes carried over from a previous system must survive the import untouched."""
        employee = self._create_employee(employee_code='LEGACY-77')
        self.assertEqual(employee.employee_code, 'LEGACY-77')

    def test_blank_code_still_gets_a_sequence_value(self):
        """An empty string must not be stored as-is: '' repeats, and the unique index would let it."""
        employee = self._create_employee(employee_code='')
        self.assertTrue(CODE_PATTERN.match(employee.employee_code), employee.employee_code)

    @mute_logger('odoo.sql_db')
    def test_duplicate_code_is_rejected(self):
        self._create_employee(name="Original", employee_code='GH-9001')
        with self.assertRaises(IntegrityError):
            self._create_employee(name="Impostor", employee_code='GH-9001')

    def test_duplicating_an_employee_does_not_copy_the_code(self):
        """copy=False on the field: a duplicate is a different person and earns its own number.

        Asserted on copy_data rather than by calling copy: duplicating an hr.employee also
        duplicates its hr.version, and two versions sharing one date_version trip a unique
        constraint in hr itself, which has nothing to do with the code being carried over.
        """
        employee = self._create_employee()
        [values] = employee.copy_data()
        self.assertNotIn('employee_code', values)

    def test_backfill_fills_only_the_empty_codes(self):
        already_coded = self._create_employee(name="Has a code")
        original = already_coded.employee_code

        uncoded = self._create_employee(name="Lost its code")
        uncoded.employee_code = False
        self.env.flush_all()

        self.env['hr.employee']._retail_backfill_employee_codes()

        self.assertEqual(already_coded.employee_code, original)
        self.assertTrue(CODE_PATTERN.match(uncoded.employee_code), uncoded.employee_code)

    def test_backfill_reaches_archived_employees(self):
        """An archived employee skipped by the backfill would collide the day HR restores them."""
        employee = self._create_employee(name="Archived")
        employee.employee_code = False
        employee.active = False
        self.env.flush_all()

        self.env['hr.employee']._retail_backfill_employee_codes()

        self.assertTrue(CODE_PATTERN.match(employee.employee_code), employee.employee_code)

    def test_code_is_readable_by_a_plain_internal_user(self):
        """A staff number is not confidential: everyone quotes it, so nobody should be blocked.

        Read through hr.employee.public, which is where a user with no HR rights lands.
        """
        user = self.env['res.users'].create({
            'name': "Plain User",
            'login': 'retail_plain_user',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id])],
        })
        employee = self._create_employee(name="Visible To All")
        self.env.flush_all()

        public = self.env['hr.employee.public'].with_user(user).browse(employee.id)
        self.assertEqual(public.employee_code, employee.employee_code)

    def test_code_is_not_gated_by_a_group(self):
        """Guards the decision itself: re-adding `groups` here would silently hide the code again
        from every role outside HR, which is the bug this test exists to catch."""
        self.assertFalse(self.env['hr.employee']._fields['employee_code'].groups)

    def test_code_survives_a_new_contract_version(self):
        """The code identifies the person, so a promotion must never renumber them."""
        employee = self._create_employee()
        original = employee.employee_code
        employee.create_version({'date_version': '2027-01-01'})
        self.env.flush_all()
        self.assertEqual(employee.employee_code, original)

    def test_a_quick_create_is_refused_rather_than_given_a_stray_ghcode(self):
        """A bare name-only create -- the Many2one dropdown's "Create ..." shortcut -- carries no
        department, so the code would fall to the old company-wide GH- series instead of a
        branch's own numbering. Refusing it is what the New Employee form exists to route around."""
        with self.assertRaises(UserError):
            self.env['hr.employee'].name_create("Quick Create Attempt")
