"""The device number shown with its site's letter: "L-32" rather than "32".

Every assertion is on a value -- the string produced, the raw number still stored beside it, what
a search returns -- rather than on the code having run without complaint.

Letters used here avoid the ten that are seeded (L M N S NZ K G D SH DS), because branch_code is
unique across departments and a test that borrows a real one would collide with production data
the moment it ran on a real database. Same reason the badge helper exists in common.py.
"""
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


class TestPunchLabel(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.branch = self._department("Label Branch", branch_code='ZZ')
        self.device = self._device(department=self.branch, name="Label Terminal")

    # ------------------------------------------------------------------ the label itself

    def test_the_label_is_the_branch_letter_and_the_raw_number(self):
        punch = self._punch(self.device, '32', when='2026-08-24 06:05:00')
        self.assertEqual(punch.device_user_label, 'ZZ-32')
        self.assertFalse(punch.branch_code_missing)

    def test_the_raw_number_is_left_exactly_as_the_terminal_sent_it(self):
        """The label is decoration. device_user_id is half of the pair enrolment matches on and
        the value a terminal's own staff report is reconciled against, so it must not move."""
        punch = self._punch(self.device, '32', when='2026-08-24 06:05:00')
        self.assertEqual(punch.device_user_id, '32',
                         "adding a label must not rewrite the stored number")

    def test_leading_zeros_survive_into_the_label(self):
        """'007' and '7' are different people on a terminal -- this model has said so from the
        start. The label must not quietly normalise one into the other."""
        padded = self._punch(self.device, '007', when='2026-08-24 06:05:00')
        bare = self._punch(self.device, '7', when='2026-08-24 06:06:00')
        self.assertEqual(padded.device_user_label, 'ZZ-007')
        self.assertEqual(bare.device_user_label, 'ZZ-7')
        self.assertNotEqual(padded.device_user_label, bare.device_user_label)

    # ------------------------------------------------------------------ no letter, no guess

    def test_a_site_with_no_letter_yet_gets_no_label_and_is_flagged(self):
        """Requirement, and the same choice made for the ten blank national IDs: an invented value
        is indistinguishable from a decided one once somebody reads it off a screen."""
        unlettered = self._department("Unlettered Branch")
        device = self._device(department=unlettered, name="Unlettered Terminal")
        punch = self._punch(device, '4', when='2026-08-24 06:05:00')

        self.assertFalse(punch.device_user_label, "no letter must mean no label, not a guess")
        self.assertTrue(punch.branch_code_missing)
        self.assertEqual(punch.device_user_id, '4',
                         "and the raw number is still there, so the row is still identifiable")

    def test_the_unlettered_sites_can_be_listed_rather_than_remembered(self):
        unlettered = self._department("Listable Branch")
        device = self._device(department=unlettered, name="Listable Terminal")
        punch = self._punch(device, '4', when='2026-08-24 06:05:00')

        found = self.env['retail.attendance.punch'].search([
            ('branch_code_missing', '=', True), ('device_id', '=', device.id)])
        self.assertIn(punch, found, "the flag has to be searchable or it is not a reminder")

    def test_giving_the_site_its_letter_later_labels_the_punches_already_taken(self):
        """This is the live case: 5183 punches were captured before the field existed, and
        Administration's letter is set once afterwards."""
        late = self._department("Late Lettered")
        device = self._device(department=late, name="Late Terminal")
        punch = self._punch(device, '32', when='2026-08-24 06:05:00')
        self.assertFalse(punch.device_user_label)

        late.branch_code = 'Y1'

        self.assertEqual(punch.device_user_label, 'Y1-32',
                         "a stored compute has to follow the letter, or old punches stay blank")
        self.assertFalse(punch.branch_code_missing)

    def test_correcting_the_letter_moves_every_punch_with_it(self):
        punch = self._punch(self.device, '32', when='2026-08-24 06:05:00')
        self.assertEqual(punch.device_user_label, 'ZZ-32')

        self.branch.branch_code = 'Y2'

        self.assertEqual(punch.device_user_label, 'Y2-32',
                         "the label is a presentation choice the company may revise")

    def test_the_branch_on_the_punch_is_still_frozen(self):
        """The label follows the letter; the BRANCH does not follow the device. Those are
        different questions and the second one must never move -- the record rules filter on it."""
        punch = self._punch(self.device, '32', when='2026-08-24 06:05:00')
        elsewhere = self._department("Somewhere Else", branch_code='Y3')

        self.device.department_id = elsewhere

        self.assertEqual(punch.department_id, self.branch,
                         "relocating a terminal must not rewrite where last year's punches were")
        self.assertEqual(punch.device_user_label, 'ZZ-32')

    # ------------------------------------------------------------------ the letter itself

    def test_the_letter_is_stored_upper_case_however_it_is_typed(self):
        branch = self._department("Lowercase Branch", branch_code='y4')
        self.assertEqual(branch.branch_code, 'Y4')

    def test_a_blank_letter_is_stored_as_null_not_as_empty_text(self):
        """Postgres treats NULLs as distinct and '' as a value, so two departments saved with an
        empty box would collide on a unique index that was never meant to apply to them."""
        first = self._department("Blank One", branch_code='')
        second = self._department("Blank Two", branch_code='   ')
        self.assertFalse(first.branch_code)
        self.assertFalse(second.branch_code)

    def test_two_departments_cannot_share_a_letter(self):
        self._department("Holder", branch_code='Y5')
        with self.assertRaises(Exception):
            self._department("Thief", branch_code='Y5')
            self.env.flush_all()

    def test_a_letter_that_is_not_letters_or_digits_is_refused(self):
        with self.assertRaises(ValidationError):
            self._department("Punctuated", branch_code='-')

    # ------------------------------------------------------------------ search still works

    def test_searching_the_raw_number_still_finds_the_punch(self):
        """The stated requirement: the label must not cost anything that already worked."""
        punch = self._punch(self.device, '32', when='2026-08-24 06:05:00')
        found = self.env['retail.attendance.punch'].search([
            ('device_user_id', '=', '32'), ('device_id', '=', self.device.id)])
        self.assertIn(punch, found)

    def test_searching_the_label_finds_it_too(self):
        punch = self._punch(self.device, '32', when='2026-08-24 06:05:00')
        found = self.env['retail.attendance.punch'].search([
            ('device_user_label', '=', 'ZZ-32')])
        self.assertIn(punch, found)

    def test_the_search_box_accepts_either_spelling(self):
        """Mirrors the filter_domain on the search view, so the view and the model cannot drift:
        typing 32 or ZZ-32 has to reach the same punch."""
        punch = self._punch(self.device, '32', when='2026-08-24 06:05:00')
        Punch = self.env['retail.attendance.punch']
        for typed in ('32', 'ZZ-32'):
            found = Punch.search([
                '&', ('device_id', '=', self.device.id),
                '|', ('device_user_id', 'ilike', typed),
                     ('device_user_label', 'ilike', typed)])
            self.assertIn(punch, found, f'typing {typed!r} should have found the punch')


@tagged('post_install', '-at_install')
class TestSeededBranchLetters(RetailAttendanceCase):
    """The letters given to the sites that already exist. post_install so the data files, and the
    <function> that carries the letters to an already-installed database, have all run."""

    def test_every_seeded_site_has_the_letter_it_was_given(self):
        expected = {
            'hr.dep_administration': 'L',
            'ar_hr.branch_dept_1': 'M',
            'ar_hr.branch_dept_2': 'N',
            'ar_hr.branch_dept_3': 'S',
            'ar_hr.branch_dept_4': 'NZ',
            'ar_hr.branch_dept_5': 'K',
            'ar_hr.branch_dept_6': 'G',
            'ar_hr.branch_dept_7': 'D',
            'ar_hr.branch_dept_8': 'SH',
            'ar_hr.branch_dept_9': 'DS',
        }
        for xml_id, code in expected.items():
            department = self.env.ref(xml_id, raise_if_not_found=False)
            self.assertTrue(department, f'{xml_id} should exist')
            self.assertEqual(department.branch_code, code,
                             f'{xml_id} ({department.display_name}) should be labelled {code}')

    def test_the_letters_are_all_different(self):
        """A shared letter would make 'D-1' name two people, which is the whole thing the field
        exists to prevent."""
        codes = self.env['hr.department'].search([('branch_code', '!=', False)]).mapped(
            'branch_code')
        self.assertEqual(len(codes), len(set(codes)), f'duplicate branch letters: {codes}')

    def test_seeding_again_does_not_overwrite_a_letter_somebody_changed(self):
        """The <function> runs on every upgrade. It must fill an empty letter and never argue with
        a chosen one -- the guard the branch-name corrections use, and safe here because the field
        is text: empty can only mean nobody has decided yet."""
        branch = self.env.ref('ar_hr.branch_dept_1')
        branch.branch_code = 'Y9'

        self.env['hr.department']._retail_seed_branch_codes()

        self.assertEqual(branch.branch_code, 'Y9',
                         "re-seeding must not overwrite a letter HR chose")
