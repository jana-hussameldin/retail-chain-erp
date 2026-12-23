"""The terminal codes shown on the employee record.

The point of most of these is the SECOND terminal. One enrolment makes almost any implementation
look right; the transfer case -- the same person enrolled at two sites under two numbers -- is
what separates reading the enrolment table from reading barcode, and reading barcode is the defect
that was removed.

Letters here avoid the ten that are seeded (L M N S NZ K G D SH DS): branch_code is unique across
departments, so a test borrowing a real one would collide with production data.
"""
from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


class TestEmployeeDeviceLabel(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.head_office = self._department("Label HO", branch_code='Y1')
        self.ho_device = self._device(department=self.head_office, name="HO Terminal")
        self.employee = self._employee("Coded Employee", department_id=self.head_office.id)

    # ------------------------------------------- adding a code from the employee's own screen

    def test_the_terminal_is_filled_in_when_the_employee_has_only_one(self):
        """Typing the number is the whole job. The terminal is looked up, not asked for."""
        values = self.env['retail.device.enrolment'].with_context(
            default_employee_id=self.employee.id).default_get(['device_id', 'device_user_id'])

        self.assertEqual(values.get('device_id'), self.ho_device.id)

    def test_the_terminal_is_found_through_the_section_the_employee_sits_in(self):
        """Staff sit in a section and the terminal is registered on the branch above it, so asking
        the employee's own department directly finds nothing for anybody real."""
        section = self.env['hr.department'].create(
            {'name': "Label HO Tills", 'parent_id': self.head_office.id})
        self.employee.department_id = section

        values = self.env['retail.device.enrolment'].with_context(
            default_employee_id=self.employee.id).default_get(['device_id'])

        self.assertEqual(values.get('device_id'), self.ho_device.id)

    def test_a_site_with_two_terminals_still_asks(self):
        """Picking whichever came first is the kind of guess that is quietly wrong at the branches
        that grow a second door."""
        self._device(department=self.head_office, name="HO Back Door")

        values = self.env['retail.device.enrolment'].with_context(
            default_employee_id=self.employee.id).default_get(['device_id'])

        self.assertFalse(values.get('device_id'))

    def test_the_label_is_built_from_the_number_that_was_typed(self):
        """L-, M-: the letter is the site's and the number is the one on the machine. Nothing is
        typed twice."""
        enrolment = self.env['retail.device.enrolment'].create({
            'device_id': self.ho_device.id,
            'device_user_id': '93',
            'employee_id': self.employee.id,
        })

        self.assertEqual(enrolment.device_label, 'Y1-93')
        self.assertEqual(self.employee.device_label, 'Y1-93 (Label HO)')

    # ------------------------------------------------------------------ one terminal

    def test_the_employee_shows_the_code_from_their_enrolment(self):
        self._enrol(self.ho_device, '32', self.employee)
        self.assertEqual(self.employee.device_label, 'Y1-32 (Label HO)')

    def test_an_employee_enrolled_nowhere_shows_nothing(self):
        self.assertFalse(self.employee.device_label,
                         "no enrolment means no code, not a code built out of the badge ID")

    def test_the_badge_id_is_not_what_produces_the_code(self):
        """barcode is unique database-wide while terminals number their own staff from 1, so it
        cannot answer this question for more than one site. Having a badge and no enrolment must
        therefore produce nothing at all."""
        self.assertTrue(self.employee.barcode, "fixture should have given a badge")
        self.assertFalse(self.employee.device_label)

    # ------------------------------------------------------------------ two terminals

    def test_somebody_enrolled_at_two_sites_shows_both_codes_with_their_branches(self):
        """The transfer case. A single code field would have had to pick one and be wrong."""
        giza = self._department("Label Giza", branch_code='Y2')
        giza_device = self._device(department=giza, name="Giza Terminal")

        self._enrol(self.ho_device, '32', self.employee)
        self._enrol(giza_device, '7', self.employee)

        label = self.employee.device_label
        self.assertIn('Y1-32 (Label HO)', label)
        self.assertIn('Y2-7 (Label Giza)', label)
        self.assertEqual(self.employee.enrolment_ids and len(self.employee.enrolment_ids), 2)

    def test_the_same_number_at_two_sites_stays_two_different_codes(self):
        """Number 1 at head office and number 1 at Giza are different people, and for one person
        enrolled at both they are still two distinct codes."""
        giza = self._department("Twin Giza", branch_code='Y3')
        giza_device = self._device(department=giza, name="Twin Terminal")

        self._enrol(self.ho_device, '1', self.employee)
        self._enrol(giza_device, '1', self.employee)

        self.assertIn('Y1-1', self.employee.device_label)
        self.assertIn('Y3-1', self.employee.device_label)

    # ------------------------------------------------------------------ it must never go stale

    def test_enrolling_on_another_terminal_updates_the_code_immediately(self):
        self._enrol(self.ho_device, '32', self.employee)
        self.assertEqual(self.employee.device_label, 'Y1-32 (Label HO)')

        giza = self._department("Late Giza", branch_code='Y4')
        self._enrol(self._device(department=giza, name="Late Terminal"), '9', self.employee)

        self.assertIn('Y4-9', self.employee.device_label,
                      "a new enrolment has to appear without anything being re-run")

    def test_changing_the_number_on_the_terminal_changes_the_code(self):
        enrolment = self._enrol(self.ho_device, '32', self.employee)
        enrolment.device_user_id = '45'
        self.assertEqual(self.employee.device_label, 'Y1-45 (Label HO)',
                         "the old number must not survive the change")

    def test_correcting_the_branch_letter_changes_the_code(self):
        self._enrol(self.ho_device, '32', self.employee)
        self.head_office.branch_code = 'Y5'
        self.assertEqual(self.employee.device_label, 'Y5-32 (Label HO)')

    def test_moving_the_terminal_to_another_branch_changes_the_code(self):
        """An enrolment describes a standing arrangement on a machine, so it follows the machine.
        That is the opposite of a punch, which freezes its branch at capture, and the difference
        is deliberate: one is a fact about now, the other a fact about a moment."""
        self._enrol(self.ho_device, '32', self.employee)
        elsewhere = self._department("Moved To", branch_code='Y6')

        self.ho_device.department_id = elsewhere

        self.assertEqual(self.employee.device_label, 'Y6-32 (Moved To)')

    def test_an_archived_enrolment_stops_being_shown(self):
        """A code that no longer applies is exactly the stale value this must not display."""
        keep = self._enrol(self.ho_device, '32', self.employee)
        giza = self._department("Old Site", branch_code='Y7')
        old = self._enrol(self._device(department=giza, name="Old Terminal"), '9', self.employee)

        old.active = False
        self.employee.invalidate_recordset(['enrolment_ids', 'device_label'])

        self.assertIn('Y1-32', self.employee.device_label)
        self.assertNotIn('Y7-9', self.employee.device_label,
                         "an archived enrolment must drop out")
        self.assertTrue(keep.active)

    # ------------------------------------------------------------------ no letter, no invention

    def test_a_site_with_no_letter_shows_the_number_and_says_why(self):
        unlettered = self._department("No Letter Site")
        self._enrol(self._device(department=unlettered, name="NL Terminal"), '12', self.employee)

        label = self.employee.device_label
        self.assertIn('12', label, "the number is still the only identifying thing, so it stays")
        self.assertIn('branch letter not set', label,
                      "and the reason is stated rather than a letter being invented")

    def test_the_enrolment_row_carries_its_own_code_too(self):
        enrolment = self._enrol(self.ho_device, '32', self.employee)
        self.assertEqual(enrolment.device_label, 'Y1-32')

    def test_an_enrolment_at_a_site_with_no_letter_has_no_code(self):
        unlettered = self._department("Bare Site")
        enrolment = self._enrol(
            self._device(department=unlettered, name="Bare Terminal"), '12', self.employee)
        self.assertFalse(enrolment.device_label)

    def test_the_enrolments_window_is_titled_in_arabic(self):
        self.env['res.lang']._activate_lang('ar_001')
        self.env['ir.module.module']._load_module_terms(['ar_attendance'], ['ar_001'])

        action = self.employee.with_context(lang='ar_001').action_view_enrolments()

        self.assertEqual(action['name'], "تسجيل الموظفين على الأجهزة")
