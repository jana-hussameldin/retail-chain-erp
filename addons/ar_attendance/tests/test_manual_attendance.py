from datetime import datetime

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestManualAttendance(RetailAttendanceCase):
    """Confirming a reviewed day by hand: a separate route from pairing, and stamped as such."""

    def setUp(self):
        super().setUp()
        self.department = self._department("Manual Branch")
        self.device = self._device(self.department)
        self.employee = self._employee("Manual Employee", department_id=self.department.id)
        self._enrol(self.device, '77', self.employee)
        self.hr_user = self._user_in('hr.group_hr_user', 'manual.hr')

        # The team leader reads the punch (his team's), so what stops him is the rule, not the row.
        self.leader = self._user_in('ar_hr.group_team_leader', 'manual.leader')
        self.employee.parent_id = self._employee(
            "Manual Team Leader", department_id=self.department.id, user_id=self.leader.id)

    def _reviewed_punch(self, hour=9):
        punch = self._punch(self.device, '77', when=datetime(2026, 8, 10, hour, 5, 0))
        punch.write({'employee_id': self.employee.id, 'state': 'review',
                     'error_message': "No check-out was recorded after this scan."})
        return punch

    def _confirm(self, punches, user=None, note="Only one scan; employee confirmed a full day.",
                 check_in=None, check_out=None):
        wizard = self.env['retail.manual.attendance.wizard'].with_user(
            user or self.hr_user).with_context(active_ids=punches.ids).create({
                'note': note,
                'check_in': check_in or datetime(2026, 8, 10, 6, 5, 0),
                'check_out': check_out or datetime(2026, 8, 10, 15, 0, 0),
                'punch_ids': [(6, 0, punches.ids)],
                'employee_id': self.employee.id,
            })
        return wizard.action_confirm()

    def _waiting_request(self, punch):
        """A confirmation by hand still waiting: from, when the General
        Manager confirmed them, or from somebody who does not decide HR's work."""
        return self.env['retail.manual.attendance.request'].sudo().create({
            'employee_id': self.employee.id, 'punch_ids': [(6, 0, punch.ids)],
            'check_in': datetime(2026, 8, 10, 6, 5, 0),
            'check_out': datetime(2026, 8, 10, 15, 0, 0),
            'note': "Terminal lost the check-out.", 'requested_by_id': self.hr_user.id,
        })

    def test_hr_confirming_by_hand_applies_at_once(self):
        """-- no General Manager after HR."""
        punch = self._reviewed_punch()

        self._confirm(punch)

        self.assertTrue(punch.attendance_id.retail_manually_confirmed)
        self.assertEqual(punch.attendance_id.retail_manual_by, self.hr_user)
        self.assertFalse(self.env['retail.manual.attendance.request'].search(
            [('punch_ids', 'in', punch.ids)]), "nobody was asked")

    def test_nobody_confirms_their_own_day_by_hand(self):
        """It takes away their own forgotten-punch deduction: another officer decides it."""
        punch = self._reviewed_punch()
        self.employee.user_id = self.hr_user

        with self.assertRaises(UserError):
            self._confirm(punch)
        self.assertFalse(punch.attendance_id)

        other = self._user_in('hr.group_hr_user', 'manual.hr2')
        self._confirm(punch, user=other)
        self.assertEqual(punch.attendance_id.retail_manual_by, other)

    def test_a_confirmation_still_waiting_is_hrs_to_decide(self):
        punch = self._reviewed_punch()
        request = self._waiting_request(punch)

        with self.assertRaises(UserError):
            self._confirm(punch)

        request.with_user(self._user_in('hr.group_hr_user', 'manual.hr3')).action_confirm()

        self.assertEqual(request.state, 'confirmed')
        self.assertTrue(punch.attendance_id.retail_manually_confirmed)
        self.assertEqual(punch.attendance_id.retail_manual_by, self.hr_user)

    def test_a_waiting_confirmation_of_ones_own_day_is_another_officers(self):
        punch = self._reviewed_punch()
        request = self._waiting_request(punch)
        self.employee.user_id = self.hr_user

        with self.assertRaises(UserError):
            request.with_user(self.hr_user).action_confirm()
        with self.assertRaises(UserError):
            request.with_user(self.hr_user).action_refuse()
        self.assertEqual(request.state, 'pending')

    # ------------------------------------------------------------------ the override itself

    def test_a_reviewed_punch_becomes_a_normal_attendance(self):
        punch = self._reviewed_punch()
        self._confirm(punch)

        attendance = punch.attendance_id
        self.assertTrue(attendance, "the punch is linked to what it produced")
        self.assertEqual(punch.state, 'processed')
        self.assertEqual(attendance.employee_id, self.employee)
        self.assertEqual(attendance.check_in, datetime(2026, 8, 10, 6, 5, 0))
        self.assertEqual(attendance.check_out, datetime(2026, 8, 10, 15, 0, 0))

    def test_the_record_is_marked_as_a_human_decision(self):
        """The whole point: 'the system worked it out' and 'a person decided' must stay two
        different answers to where an attendance came from."""
        punch = self._reviewed_punch()
        self._confirm(punch)
        attendance = punch.attendance_id

        self.assertTrue(attendance.retail_manually_confirmed)
        self.assertEqual(attendance.retail_manual_by, self.hr_user)
        self.assertTrue(attendance.retail_manual_on)
        self.assertIn("employee confirmed", attendance.retail_manual_note)

    def test_a_paired_attendance_is_not_marked_as_manual(self):
        """The flag has to mean something, which means the ordinary route must not set it."""
        entry = self._punch(self.device, '77', when=datetime(2026, 8, 11, 6, 0, 0))
        exit_ = self._punch(self.device, '77', when=datetime(2026, 8, 11, 15, 0, 0))
        (entry | exit_).write({'employee_id': self.employee.id, 'state': 'matched'})
        self.env['retail.attendance.punch']._cron_build_attendances(
            employee_ids=self.employee.ids)

        entry.invalidate_recordset()
        self.assertTrue(entry.attendance_id, "pairing produced an attendance")
        self.assertFalse(entry.attendance_id.retail_manually_confirmed)
        self.assertFalse(entry.attendance_id.retail_manual_by)

    def test_the_audit_trail_reaches_the_attendance_chatter(self):
        punch = self._reviewed_punch()
        self._confirm(punch)
        messages = punch.attendance_id.message_ids.mapped('body')
        self.assertTrue(any("by hand" in (m or '') for m in messages))

    def test_the_chatter_line_breaks_and_the_note_stays_text(self):
        """A plain string with <br/> in it is escaped by message_post, so the chatter showed the
        tag itself; the note is typed by HR, so it is the part that must stay escaped."""
        punch = self._reviewed_punch()
        self._confirm(punch, note="Forgot to scan <b>out</b>")
        body = next(m for m in punch.attendance_id.message_ids.mapped('body')
                    if "by hand" in (m or ''))

        self.assertIn('<br', body)
        self.assertNotIn('&lt;br', body)
        self.assertIn('&lt;b&gt;out&lt;/b&gt;', body)

    def test_the_punch_keeps_its_link_so_the_trail_is_unbroken(self):
        """A calculated hour must still be traceable back to a raw scan, whichever route made it."""
        punch = self._reviewed_punch()
        self._confirm(punch)
        self.assertEqual(punch.attendance_id.employee_id, self.employee)
        self.assertIn("Confirmed by hand", punch.pairing_warning)

    # ------------------------------------------------------------------ who may do it

    def test_an_ordinary_user_cannot_confirm_by_hand(self):
        punch = self._reviewed_punch()
        plain = self._user_in('base.group_user', 'manual.plain')
        with self.assertRaises(UserError):
            punch.with_user(plain)._retail_check_manual_approver()

    def test_a_team_leader_cannot_confirm_by_hand(self):
        """a forgotten punch climbs its ladder; only HR may say the scan was
        lost. A team leader still sees the day -- he just has no say over it."""
        punch = self._reviewed_punch()
        with self.assertRaises(UserError):
            punch.with_user(self.leader).action_open_manual_wizard()
        with self.assertRaises(UserError):
            self._confirm(punch, user=self.leader)
        self.assertFalse(punch.attendance_id)

    def test_hr_confirms_by_hand_and_is_stamped(self):
        punch = self._reviewed_punch()
        self._confirm(punch)
        self.assertTrue(punch.attendance_id.retail_manually_confirmed)
        self.assertEqual(punch.attendance_id.retail_manual_by, self.hr_user)

    # ------------------------------------------------------------------ refusals

    def test_a_blank_note_is_refused(self):
        punch = self._reviewed_punch()
        with self.assertRaises(UserError):
            punch.with_user(self.hr_user)._retail_confirm_manually(
                datetime(2026, 8, 10, 6, 0, 0), datetime(2026, 8, 10, 15, 0, 0), "   ")

    def test_a_check_out_before_the_check_in_is_refused(self):
        punch = self._reviewed_punch()
        with self.assertRaises(UserError):
            self._confirm(punch,
                          check_in=datetime(2026, 8, 10, 15, 0, 0),
                          check_out=datetime(2026, 8, 10, 6, 0, 0))

    def test_scans_already_carrying_an_attendance_are_refused(self):
        """Otherwise a hand-confirmation would silently duplicate a record that already exists."""
        punch = self._reviewed_punch()
        self._confirm(punch)
        with self.assertRaises(UserError):
            punch.with_user(self.hr_user)._retail_confirm_manually(
                datetime(2026, 8, 10, 6, 0, 0), datetime(2026, 8, 10, 15, 0, 0), "again")

    def test_two_employees_at_once_are_refused(self):
        other = self._employee("Second Manual", department_id=self.department.id)
        self._enrol(self.device, '78', other)
        mine = self._reviewed_punch()
        theirs = self._punch(self.device, '78', when=datetime(2026, 8, 10, 9, 6, 0))
        theirs.write({'employee_id': other.id, 'state': 'review'})
        with self.assertRaises(UserError):
            (mine | theirs).with_user(self.hr_user)._retail_confirm_manually(
                datetime(2026, 8, 10, 6, 0, 0), datetime(2026, 8, 10, 15, 0, 0), "both")

    # ------------------------------------------------------------------ the other button

    def test_pair_again_is_untouched_and_still_works(self):
        """The new button is an addition, never a replacement."""
        Punch = self.env['retail.attendance.punch']
        self.assertTrue(hasattr(Punch, 'action_rebuild_attendances'))
        self.assertTrue(hasattr(Punch, 'action_open_manual_wizard'))

        entry = self._punch(self.device, '77', when=datetime(2026, 8, 12, 6, 0, 0))
        exit_ = self._punch(self.device, '77', when=datetime(2026, 8, 12, 15, 0, 0))
        (entry | exit_).write({'employee_id': self.employee.id, 'state': 'matched'})
        Punch._cron_build_attendances(employee_ids=self.employee.ids)
        entry.invalidate_recordset()
        self.assertTrue(entry.attendance_id)

        (entry | exit_).action_rebuild_attendances()
        entry.invalidate_recordset()
        self.assertTrue(entry.attendance_id, "pairing rebuilt the record")
        self.assertFalse(entry.attendance_id.retail_manually_confirmed,
                         "rebuilding must never mark a record as hand-confirmed")
