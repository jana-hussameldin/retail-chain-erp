"""A transfer between branches leaves the months before it where they happened, and takes its own month whole to the new branch."""
from datetime import date

from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestBranchTransfer(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.old = self._department(name="Transfer Old Branch")
        self.new = self._department(name="Transfer New Branch")
        self.employee = self._employee(name="Transfer Subject", badge=False)
        self.employee.department_id = self.old
        self.Day = self.env['retail.attendance.day']

    def _day(self, day):
        return self.Day.create({'employee_id': self.employee.id, 'date': day, 'state': 'ok'})

    def _transfer(self, day, kind='transfer', to=None):
        wizard = self.env['retail.employee.transfer.wizard'].create({
            'employee_id': self.employee.id, 'kind': kind,
            'to_department_id': (to or self.new).id, 'date': day,
            'reason': "Needed at the new branch"})
        wizard.action_confirm()

    def test_the_days_before_the_transfer_stay_in_the_old_branch(self):
        september = self._day(date(2026, 9, 15))
        self._transfer(date(2026, 10, 1))
        october = self._day(date(2026, 10, 5))

        self.assertEqual(self.employee.department_id, self.new)
        self.assertEqual(september.department_id, self.old)
        self.assertEqual(october.department_id, self.new)

    def test_a_day_entered_late_for_before_the_transfer_still_goes_to_the_old_branch(self):
        self._transfer(date(2026, 10, 1))
        late_entry = self._day(date(2026, 9, 20))
        self.assertEqual(late_entry.department_id, self.old)

    def test_a_backdated_transfer_moves_its_whole_month(self):
        """Moved on 1 October: the month from 21 September is the new branch's, the day before
        it the old one's."""
        last_month, before, after = (self._day(date(2026, 9, 15)), self._day(date(2026, 9, 25)),
                                     self._day(date(2026, 10, 3)))
        self._transfer(date(2026, 10, 1))
        self.assertEqual((last_month.department_id, before.department_id, after.department_id),
                         (self.old, self.new, self.new))

    def test_two_transfers_put_each_month_in_its_branch(self):
        third = self._department(name="Transfer Third Branch")
        days = [self._day(date(2026, 8, 1)), self._day(date(2026, 9, 15)),
                self._day(date(2026, 10, 1))]
        self._transfer(date(2026, 9, 10))
        self._transfer(date(2026, 10, 5), to=third)
        self.assertEqual([d.department_id for d in days], [self.old, self.new, third])

    def test_two_transfers_in_one_month_leave_it_with_the_last_branch(self):
        third = self._department(name="Transfer Last Branch")
        day = self._day(date(2026, 9, 25))
        self._transfer(date(2026, 10, 1))
        self._transfer(date(2026, 10, 10), to=third)
        self.assertEqual(day.department_id, third)

    def test_the_new_fingerprint_counts_and_the_old_punches_stay_valid(self):
        """HR links the finger at the new branch on the transfer screen. The scans on the old
        branch's terminal before the move stay matched to the employee, the new terminal's are
        matched from its own number, and the whole month's attendance is the new branch's."""
        old_device = self._device(department=self.old, serial_number='TRANSFERMONTH1')
        new_device = self._device(department=self.new, serial_number='TRANSFERMONTH2')
        prefix = self._unique_badge_prefix()
        self._enrol(old_device, prefix + '7', self.employee)
        old_in = self._punch(old_device, prefix + '7', when='2026-09-25 06:00:00')
        old_out = self._punch(old_device, prefix + '7', when='2026-09-25 15:00:00')

        self.env['retail.employee.transfer.wizard'].create({
            'employee_id': self.employee.id, 'to_department_id': self.new.id,
            'date': date(2026, 10, 10), 'device_user_id': prefix + '41',
            'reason': "Needed at the new branch"}).action_confirm()
        new_in = self._punch(new_device, prefix + '41', when='2026-10-12 06:00:00')
        new_out = self._punch(new_device, prefix + '41', when='2026-10-12 15:00:00')
        self.env['retail.attendance.punch']._cron_build_attendances(
            employee_ids=self.employee.ids)

        punches = old_in | old_out | new_in | new_out
        self.assertEqual(punches.employee_id, self.employee)
        self.assertNotIn('unmatched', punches.mapped('state'))
        self.assertEqual(self.employee.enrolment_ids.device_id, old_device | new_device)
        attendances = self.env['hr.attendance'].search([('employee_id', '=', self.employee.id)])
        self.assertEqual(len(attendances), 2)
        self.assertEqual(attendances.department_id, self.new)

    def test_the_branch_field_on_the_form_refuses_a_move_with_history(self):
        self._day(date(2026, 9, 15))
        with self.assertRaises(UserError):
            self.employee.department_id = self.new

    def test_a_correction_moves_the_whole_history(self):
        september = self._day(date(2026, 9, 15))
        self._transfer(False, kind='correction')
        self.assertEqual(september.department_id, self.new)
        self.assertFalse(self.employee.retail_transfer_ids)

    def test_a_transfer_in_the_future_waits_for_its_day(self):
        future = date(2099, 1, 1)
        self._transfer(future)
        self.assertEqual(self.employee.department_id, self.old)
        transfer = self.employee.retail_transfer_ids
        self.assertFalse(transfer.applied)
        transfer.date = date(2026, 10, 1)
        self.env['retail.employee.transfer']._cron_apply_due_transfers()
        self.assertTrue(transfer.applied)
        self.assertEqual(self.employee.department_id, self.new)

    def test_only_hr_records_a_transfer(self):
        clerk = self._user_in('base.group_user', 'rc_transfer_clerk')
        wizard = self.env['retail.employee.transfer.wizard'].create({
            'employee_id': self.employee.id, 'to_department_id': self.new.id,
            'date': date(2026, 10, 1), 'reason': "x"})
        with self.assertRaises(UserError):
            wizard.with_user(clerk).action_confirm()

    def test_an_unknown_number_at_the_new_branch_links_to_the_transferred_employee(self):
        """At the new branch the employee's finger is an unknown number until it is linked; linking
        it to somebody filed at another branch is allowed, and the old enrolment stays."""
        old_device = self._device(department=self.old, serial_number='TRANSFEROLD1')
        new_device = self._device(department=self.new, serial_number='TRANSFERNEW1')
        self._enrol(old_device, '7', self.employee)
        punch = self._punch(new_device, '41', when='2026-10-05 06:00:00')
        self.assertEqual(punch.state, 'unmatched')

        wizard = self.env['retail.punch.link.wizard'].with_context(
            active_ids=punch.ids).create({'employee_id': self.employee.id})
        wizard.action_link()

        self.assertEqual(punch.employee_id, self.employee)
        enrolments = self.env['retail.device.enrolment'].search(
            [('employee_id', '=', self.employee.id)])
        self.assertEqual(set(enrolments.mapped('device_id').ids),
                         {old_device.id, new_device.id})

    def test_overtime_waits_on_the_close_of_the_branch_it_was_worked_in(self):
        """Counted by the employee's branch of today, the old branch closed over its own pending
        overtime and the new one was held up by it."""
        attendance = self.env['hr.attendance'].create({
            'employee_id': self.employee.id,
            'check_in': '2026-09-15 06:00:00', 'check_out': '2026-09-15 16:00:00'})
        attendance.sudo().write({'retail_overtime_state': 'proposed',
                                 'retail_shift_day': date(2026, 9, 15)})
        self._transfer(date(2026, 10, 1))
        Close = self.env['retail.attendance.month.close']

        def overtime_waiting(branch):
            close = Close.create({'date_from': date(2026, 8, 21), 'date_to': date(2026, 9, 20),
                                  'department_id': branch.id})
            return dict(close._retail_close_checks())['Overtime not yet approved']

        self.assertEqual(attendance.department_id, self.old)
        self.assertEqual(overtime_waiting(self.old), 1)
        self.assertEqual(overtime_waiting(self.new), 0)
