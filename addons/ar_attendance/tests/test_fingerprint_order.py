"""First, second, third fingerprint: somebody who covers another branch is
registered on that branch's terminal too, and each of their numbers says which fingerprint it is --
given by itself, never chosen."""
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestFingerprintOrder(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        prefix = self._unique_badge_prefix()
        self.number = lambda n: '%s%s' % (prefix, n)
        self.devices = [self._device(department=self._department(name="Order Branch %s" % n),
                                     serial_number='ORDER00000%s' % n) for n in range(1, 5)]
        self.person = self._employee(name="Covers Two Branches", badge=False)

    def _wizard(self, device, number, employee):
        punch = self._punch(device, number, when='2026-08-24 08:00:00')
        Wizard = self.env['retail.punch.link.wizard'].with_context(
            active_ids=punch.ids, active_model='retail.attendance.punch')
        values = Wizard.default_get(list(Wizard._fields))
        values['employee_id'] = employee.id
        return Wizard.create(values)

    def test_each_new_number_takes_the_next_fingerprint(self):
        first = self._enrol(self.devices[0], self.number(1), self.person)
        second = self._enrol(self.devices[1], self.number(2), self.person)
        self.assertEqual((first.fingerprint_order, second.fingerprint_order), (1, 2))
        self.assertEqual(second.fingerprint_label, "Second")

    def test_the_link_screen_says_which_fingerprint_it_will_be(self):
        self._enrol(self.devices[0], self.number(1), self.person)
        wizard = self._wizard(self.devices[1], self.number(7), self.person)
        self.assertEqual(wizard.fingerprint_order, 2)
        self.assertEqual(wizard.fingerprint_note,
                         "Their Second fingerprint. The First is at Order Branch 1.")
        wizard.action_link()
        enrolment = self.env['retail.device.enrolment'].search([
            ('device_id', '=', self.devices[1].id), ('device_user_id', '=', self.number(7))])
        self.assertEqual((enrolment.employee_id, enrolment.fingerprint_order),
                         (self.person, 2))

    def test_a_first_fingerprint_says_so_and_a_fourth_is_fine(self):
        self.assertEqual(self._wizard(self.devices[0], self.number(5), self.person)
                         .fingerprint_note, "Their first fingerprint.")
        for n in range(3):
            self._enrol(self.devices[n], self.number(n), self.person)
        wizard = self._wizard(self.devices[3], self.number(9), self.person)
        self.assertEqual(wizard.fingerprint_order, 4)
        wizard.action_link()
        self.assertEqual(self.person.enrolment_ids.sorted('fingerprint_order')
                         .mapped('fingerprint_label'), ["First", "Second", "Third", "Fourth"])

    def test_the_same_order_twice_is_refused(self):
        self._enrol(self.devices[0], self.number(1), self.person)
        with self.assertRaises(ValidationError):
            self._enrol(self.devices[1], self.number(2), self.person, fingerprint_order=1)

    def test_a_number_passed_on_takes_its_new_owners_order(self):
        old = self._enrol(self.devices[0], self.number(1), self.person)
        self._enrol(self.devices[1], self.number(2), self.person)
        newcomer = self._employee(name="New Owner", badge=False)
        old.write({'employee_id': newcomer.id})
        self.assertEqual(old.fingerprint_order, 1, "the newcomer's first")
        third = self._enrol(self.devices[2], self.number(3), self.person)
        self.assertEqual(third.fingerprint_order, 1, "the order the old number freed")

    def test_a_number_brought_back_from_the_archive_takes_an_order_again(self):
        """Review, it came back as order 0, and the tab read " fingerprint"."""
        enrolment = self._enrol(self.devices[0], self.number(1), self.person)
        enrolment.active = False
        enrolment.active = True
        self.assertEqual(enrolment.fingerprint_order, 1)
        self.assertEqual(enrolment.fingerprint_label, "First")

    def test_numbers_from_before_are_ordered_once_and_corrections_stay(self):
        first = self._enrol(self.devices[0], self.number(1), self.person)
        second = self._enrol(self.devices[1], self.number(2), self.person)
        self.env.cr.execute("UPDATE retail_device_enrolment SET fingerprint_order = NULL "
                            "WHERE id IN %s", [tuple((first | second).ids)])
        (first | second).invalidate_recordset(['fingerprint_order'])
        self.env['retail.device.enrolment']._retail_backfill_fingerprint_order()
        self.assertEqual((first.fingerprint_order, second.fingerprint_order), (1, 2))
        second.fingerprint_order = 3
        self.env['retail.device.enrolment']._retail_backfill_fingerprint_order()
        self.assertEqual(second.fingerprint_order, 3)

    def test_the_last_punch_is_shown(self):
        enrolment = self._enrol(self.devices[0], self.number(1), self.person)
        self._punch(self.devices[0], self.number(1), when='2026-08-24 08:00:00')
        self._punch(self.devices[0], self.number(1), when='2026-08-25 09:00:00')
        enrolment.invalidate_recordset(['last_punch_at'])
        self.assertEqual(str(enrolment.last_punch_at), '2026-08-25 09:00:00')
