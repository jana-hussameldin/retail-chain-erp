from zoneinfo import ZoneInfo

from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestPunchLinking(RetailAttendanceCase):
    """Saying who a number on a terminal belongs to.

    The behaviour that matters is not that the wizard opens. It is that the answer is recorded
    against the *pair* -- terminal and number -- so the same number on another terminal stays a
    different person, and so the next punch from this terminal matches without further work.
    """

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Linking Branch")
        self.device = self._device(department=self.branch, serial_number='LINK000001')
        self.other_branch = self._department(name="Other Branch")
        self.other_device = self._device(department=self.other_branch, serial_number='LINK000002')
        # Namespaced badges: bare numbers collide with real staff the moment a terminal enrols
        # somebody under the same id, which has already broken two tests.
        for n in range(77, 90):
            setattr(self, f'BADGE_{n}', f'{self._unique_badge_prefix()}{n}')

    def _wizard_for(self, punches, employee=None):
        """Build the wizard the way the client does.

        create does not run default_get -- the web client calls it and posts the result back --
        so a test that only calls create({}) exercises nothing a user will ever do.
        """
        Wizard = self.env['retail.punch.link.wizard'].with_context(
            active_ids=punches.ids, active_model='retail.attendance.punch',
        )
        values = Wizard.default_get(list(Wizard._fields))
        if employee is not None:
            values['employee_id'] = employee.id
        return Wizard.create(values)

    # ------------------------------------------------------------ the bug this replaced

    def test_the_same_number_on_two_terminals_is_two_different_people(self):
        """The failure the enrolment model exists to prevent.

        Every terminal numbers its own staff from 1, and barcode is unique company-wide, so the
        old barcode-only matching made "user 1" a single person across every branch. Both
        branches' attendance landed on one employee -- and because the record rules filter on the
        punch's branch, it also decided who was allowed to see it.
        """
        shared = '1'
        head_office_person = self._employee(name="At Head Office", badge=False)
        giza_person = self._employee(name="At Giza", badge=False)

        self._enrol(self.device, shared, head_office_person)
        self._enrol(self.other_device, shared, giza_person)

        here = self._punch(self.device, shared, when='2026-08-24 08:00:00')
        there = self._punch(self.other_device, shared, when='2026-08-24 08:00:00')

        self.assertEqual(here.employee_id, head_office_person)
        self.assertEqual(there.employee_id, giza_person)

    def test_an_enrolment_on_one_terminal_does_not_match_another(self):
        """Enrolling somebody at head office must leave the other branch's user 5 unknown."""
        employee = self._employee(name="Head Office Only", badge=False)
        self._enrol(self.device, '5', employee)

        elsewhere = self._punch(self.other_device, '5', when='2026-08-24 08:00:00')

        self.assertEqual(elsewhere.state, 'unmatched')
        self.assertFalse(elsewhere.employee_id)

    def test_one_person_may_be_enrolled_on_several_terminals(self):
        """Staff covering another branch are enrolled twice, usually under different numbers."""
        employee = self._employee(name="Covers Two Branches", badge=False)
        self._enrol(self.device, '11', employee)
        self._enrol(self.other_device, '42', employee)

        here = self._punch(self.device, '11', when='2026-08-24 08:00:00')
        there = self._punch(self.other_device, '42', when='2026-08-24 09:00:00')

        self.assertEqual(here.employee_id, employee)
        self.assertEqual(there.employee_id, employee)

    def test_two_terminals_may_reuse_a_number_without_the_database_refusing(self):
        """Uniqueness is per terminal, not global -- the constraint has to allow this."""
        first = self._employee(name="Number Nine A", badge=False)
        second = self._employee(name="Number Nine B", badge=False)

        self._enrol(self.device, '9', first)
        self._enrol(self.other_device, '9', second)

        self.assertEqual(self.env['retail.device.enrolment'].search_count([
            ('device_user_id', '=', '9'),
            ('device_id', 'in', (self.device + self.other_device).ids),
        ]), 2)

    # ------------------------------------------------------------ the wizard

    def test_linking_records_the_pair_rather_than_a_badge(self):
        punch = self._punch(self.device, self.BADGE_77, when='2026-08-24 08:00:00')
        employee = self._employee(name="Linking Target", badge=False)
        self.assertEqual(punch.state, 'unmatched')

        self._wizard_for(punch, employee).action_link()

        enrolment = self.env['retail.device.enrolment'].search([
            ('device_id', '=', self.device.id), ('device_user_id', '=', self.BADGE_77)])
        self.assertEqual(enrolment.employee_id, employee)
        self.assertEqual(punch.state, 'matched')
        self.assertEqual(punch.employee_id, employee)
        # And emphatically not by hijacking the company-wide badge field.
        self.assertNotEqual(employee.barcode, self.BADGE_77)

    def test_a_later_punch_from_the_same_terminal_matches_without_further_work(self):
        punch = self._punch(self.device, self.BADGE_78, when='2026-08-24 08:00:00')
        employee = self._employee(name="Future Punches", badge=False)

        self._wizard_for(punch, employee).action_link()

        later = self._punch(self.device, self.BADGE_78, when='2026-08-24 17:00:00')
        self.assertEqual(later.state, 'matched')
        self.assertEqual(later.employee_id, employee)

    def test_every_punch_under_that_pair_is_attached_not_only_the_selected_one(self):
        first = self._punch(self.device, self.BADGE_79, when='2026-08-24 08:00:00')
        second = self._punch(self.device, self.BADGE_79, when='2026-08-24 12:00:00')
        third = self._punch(self.device, self.BADGE_79, when='2026-08-24 17:00:00')
        employee = self._employee(name="All Three", badge=False)

        self._wizard_for(first, employee).action_link()   # only the first is selected

        self.assertEqual((first + second + third).mapped('state'), ['matched'] * 3)

    def test_a_number_claimed_while_the_wizard_was_open_is_refused_by_name(self):
        """Odoo's unique index would refuse the write anyway, but as a raw database error naming
        neither the terminal, the number, nor the person already holding it."""
        punch = self._punch(self.device, self.BADGE_80, when='2026-08-24 08:00:00')
        other = self._employee(name="Someone Else", badge=False)
        wizard = self._wizard_for(punch, other)

        claimant = self._employee(name="Number Owner", badge=False)
        self._enrol(self.device, self.BADGE_80, claimant)

        with self.assertRaises(UserError) as caught:
            wizard.action_link()
        self.assertIn("Number Owner", str(caught.exception))

    def test_punches_spanning_two_terminals_are_refused(self):
        """The same number on two terminals is usually two people, so one answer cannot serve."""
        here = self._punch(self.device, '3', when='2026-08-24 08:00:00')
        there = self._punch(self.other_device, '3', when='2026-08-24 08:01:00')

        with self.assertRaises(UserError):
            self._wizard_for(here + there)

    def test_two_different_numbers_at_once_are_refused(self):
        first = self._punch(self.device, self.BADGE_82, when='2026-08-24 08:00:00')
        second = self._punch(self.device, self.BADGE_83, when='2026-08-24 08:01:00')

        with self.assertRaises(UserError):
            self._wizard_for(first + second)

    def test_a_punch_that_already_has_an_employee_cannot_be_linked(self):
        employee = self._employee(name="Already Matched", badge=False)
        self._enrol(self.device, self.BADGE_84, employee)
        punch = self._punch(self.device, self.BADGE_84, when='2026-08-24 08:00:00')
        self.assertEqual(punch.state, 'matched')

        with self.assertRaises(UserError):
            self._wizard_for(punch)

    # ------------------------------------------------------------ create-employee route

    def test_create_employee_carries_the_terminal_not_just_the_number(self):
        """Without the device in the context the new employee could only be enrolled by guessing."""
        punch = self._punch(self.device, self.BADGE_85, when='2026-08-24 08:00:00')

        action = punch.action_create_employee()

        self.assertEqual(action['res_model'], 'hr.employee')
        self.assertEqual(action['context']['default_barcode'], self.BADGE_85)
        self.assertEqual(action['context']['retail_enrol_device_id'], self.device.id)

    def test_a_number_that_is_another_employees_badge_still_enrols_on_its_terminal(self):
        """Every terminal numbers from 1, the badge is unique company-wide: another branch's 55
        refused the new employee's save outright."""
        self.env['hr.employee'].create({
            'name': "Holds The Badge Elsewhere", 'private_phone': '01012345678',
            'identification_id': self._next_national_id(), 'barcode': '9187'})
        punch = self._punch(self.device, '9187', when='2026-08-24 08:00:00')

        context = punch.action_create_employee()['context']
        self.assertNotIn('default_barcode', context)
        employee = self.env['hr.employee'].with_context(**context).create({
            'name': "Same Number Other Terminal", 'private_phone': '01012345678',
            'identification_id': self._next_national_id()})

        self.assertFalse(employee.barcode)
        self.assertEqual(punch.state, 'matched')
        self.assertEqual(punch.employee_id, employee)

    def test_creating_the_employee_through_that_action_enrols_them_on_that_terminal(self):
        punch = self._punch(self.device, self.BADGE_86, when='2026-08-24 08:00:00')
        context = punch.action_create_employee()['context']

        employee = self.env['hr.employee'].with_context(**context).create({
            'name': "Created From Punch",
            'private_phone': '01012345678',
            'identification_id': self._next_national_id(),
            'barcode': self.BADGE_86,
        })

        self.assertEqual(punch.state, 'matched')
        self.assertEqual(punch.employee_id, employee)
        self.assertEqual(employee.enrolment_ids.device_id, self.device)

    def test_a_badge_matching_one_terminal_enrols_there_without_being_told(self):
        """The spreadsheet-import route: nobody passes a context, but the pairing is unambiguous
        because only one terminal is reporting that number."""
        punch = self._punch(self.device, self.BADGE_87, when='2026-08-24 08:00:00')

        employee = self._employee(name="Unambiguous", badge=self.BADGE_87)

        self.assertEqual(punch.state, 'matched')
        self.assertEqual(punch.employee_id, employee)

    def test_a_badge_matching_two_terminals_enrols_on_neither(self):
        """The important refusal. Enrolling on both would hand one person two branches'
        attendance, which is the bug this whole model replaced."""
        here = self._punch(self.device, self.BADGE_88, when='2026-08-24 08:00:00')
        there = self._punch(self.other_device, self.BADGE_88, when='2026-08-24 08:00:00')

        employee = self._employee(name="Ambiguous", badge=self.BADGE_88)

        self.assertEqual(here.state, 'unmatched')
        self.assertEqual(there.state, 'unmatched')
        self.assertFalse(employee.enrolment_ids)

    def test_create_employee_refuses_a_punch_that_is_already_matched(self):
        employee = self._employee(name="Taken", badge=False)
        self._enrol(self.device, self.BADGE_89, employee)
        punch = self._punch(self.device, self.BADGE_89, when='2026-08-24 08:00:00')

        with self.assertRaises(UserError):
            punch.action_create_employee()

    # ------------------------------------------------------------ housekeeping

    def test_a_blank_number_cannot_be_enrolled(self):
        employee = self._employee(name="Blank Number", badge=False)
        with self.assertRaises(ValidationError):
            self._enrol(self.device, '   ', employee)

    def test_archiving_an_enrolment_stops_it_matching_new_punches(self):
        employee = self._employee(name="Left The Company", badge=False)
        enrolment = self._enrol(self.device, '61', employee)
        self.assertEqual(self._punch(self.device, '61', when='2026-08-24 08:00:00').state, 'matched')

        enrolment.active = False

        later = self._punch(self.device, '61', when='2026-08-25 08:00:00')
        self.assertEqual(later.state, 'unmatched')

    def test_archiving_does_not_rewrite_punches_already_matched(self):
        """History lives on the punches. Re-deriving it from a table that can change would let the
        two disagree, which is the same reason the branch is stamped rather than related."""
        employee = self._employee(name="Still In History", badge=False)
        enrolment = self._enrol(self.device, '62', employee)
        punch = self._punch(self.device, '62', when='2026-08-24 08:00:00')

        enrolment.active = False

        self.assertEqual(punch.employee_id, employee)
        self.assertEqual(punch.state, 'matched')


@tagged('post_install', '-at_install')
class TestStaleOwnerReMatch(RetailAttendanceCase):
    """A number that changes hands must not leave old punches reading the previous owner.

    The failure the user found: number 29 was اسماعيل's, its punches matched to him; the enrolment
    then moved to محمد احمد; and one early punch stayed 'unmatched' while still carrying اسماعيل's
    id -- so it read "unknown employee" and showed a name at the same time.
    """

    def setUp(self):
        super().setUp()
        self.branch = self._department("Rehome Branch", branch_code='RH')
        self.device = self._device(self.branch)
        self.first = self._employee("First Owner", department_id=self.branch.id)
        self.second = self._employee("Second Owner", department_id=self.branch.id)

    def test_a_reassigned_number_repoints_a_stale_unmatched_punch(self):
        enrolment = self._enrol(self.device, '29', self.first)
        punch = self._punch(self.device, '29')
        self.assertEqual(punch.state, 'matched')
        self.assertEqual(punch.employee_id, self.first)

        # The number changes hands, but simulate the stale state the old data was in: unmatched,
        # yet still carrying the previous owner.
        punch.write({'state': 'unmatched'})
        enrolment.employee_id = self.second
        punch.invalidate_recordset()

        self.assertEqual(punch.employee_id, self.second,
                         "the punch must follow the number to its new owner")
        self.assertEqual(punch.state, 'matched')

    def test_an_unmatched_punch_with_no_enrolment_loses_its_stale_owner(self):
        enrolment = self._enrol(self.device, '30', self.first)
        punch = self._punch(self.device, '30')
        self.assertEqual(punch.employee_id, self.first)

        # The enrolment is removed and the punch forced back to a stale unmatched state.
        punch.write({'state': 'unmatched'})
        enrolment.unlink()
        punch.action_resolve_employee()

        self.assertFalse(punch.employee_id,
                         "'unmatched' must mean nobody -- a stale owner is not nobody")
        self.assertEqual(punch.state, 'unmatched')


@tagged('post_install', '-at_install')
class TestPunchDirection(RetailAttendanceCase):
    """First scan of a person's day is a check-in; the rest are check-outs.

    The terminal reports 'unknown' for every scan (seen on the wire), so the direction is derived
    from the order of the day's scans -- and re-derived when a spooled scan arrives out of order.
    """

    def setUp(self):
        super().setUp()
        self.branch = self._department("Direction Branch", branch_code='DR')
        self.device = self._device(self.branch)
        self.person = self._employee("Direction Person", department_id=self.branch.id)
        self._enrol(self.device, '5', self.person)
        self.tz = ZoneInfo('Africa/Cairo')

    def _at(self, hour, minute=0):
        from datetime import datetime, time
        import zoneinfo
        local = datetime.combine(datetime(2026, 9, 6).date(), time(hour, minute),
                                 tzinfo=self.tz)
        return local.astimezone(zoneinfo.ZoneInfo('UTC')).replace(tzinfo=None)

    def test_first_scan_is_in_and_the_next_is_out(self):
        first = self._punch(self.device, '5', when=self._at(9))
        second = self._punch(self.device, '5', when=self._at(17))
        self.assertEqual(first.punch_type, 'in')
        self.assertEqual(second.punch_type, 'out')

    def test_a_scan_arriving_out_of_order_reorders_the_day(self):
        # The 17:00 scan is delivered first (spool), then the 09:00 arrives late.
        late_out = self._punch(self.device, '5', when=self._at(17))
        self.assertEqual(late_out.punch_type, 'in', "only scan so far, so it reads as the first")
        early_in = self._punch(self.device, '5', when=self._at(9))
        self.assertEqual(early_in.punch_type, 'in', "the earlier scan is now the check-in")
        self.assertEqual(late_out.punch_type, 'out', "and the later one becomes the check-out")

    def test_a_scan_with_no_employee_stays_unspecified(self):
        orphan = self._punch(self.device, '999', when=self._at(9))
        self.assertEqual(orphan.state, 'unmatched')
        self.assertEqual(orphan.punch_type, 'unknown')
