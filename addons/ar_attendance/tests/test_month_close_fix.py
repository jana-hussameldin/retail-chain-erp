"""«حلّ مشاكل قفل الشهر».

. The error refusing the close carries the button,
and the screen it opens decides every row through the record's own method: the same people, the
same reasons, nobody deciding their own.
"""
from datetime import date

from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.ar_attendance.models.retail_attendance_close import RetailCloseHeld

from . import test_overtime as base
from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestMonthCloseFix(RetailAttendanceCase):

    # Borrowed by name, as test_overtime_screen does: a subclass would rerun every test.
    _branch = base.TestOvertime._branch
    _policy = base.TestOvertime._policy
    _roster = base.TestOvertime._roster
    _attendance = base.TestOvertime._attendance
    _branch_employee = base.TestOvertime._branch_employee

    def setUp(self):
        super().setUp()
        self.branches_root = self.env.ref('ar_hr.branches_department')
        self.shift = self.env.ref('ar_attendance.shift_morning_9_6')  # 09:00-18:00
        self.operations = self._user_in('ar_hr.group_ceo', 'fix.ops')  # overtime is the GM's
        self.hr = self._user_in('hr.group_hr_user', 'fix.hr')
        self.ceo = self._user_in('ar_hr.group_ceo', 'fix.ceo')
        self.Fix = self.env['retail.month.close.fix']

    def _draft(self, day, employee=None, dept=None):
        """Two hours of overtime on `day`: the 09:00-18:00 shift worked to 20:00."""
        if not employee:
            employee, dept = self._branch_employee()
        self._roster(employee, day)
        record = self._attendance(employee, day, 9.0, 20.0)
        record._retail_calculate_overtime()
        self.assertEqual(record.retail_overtime_state, 'draft')
        return record, dept

    def _close(self, dept):
        return self.env['retail.attendance.month.close'].create({
            'date_from': '2026-03-01', 'date_to': '2026-03-31', 'department_id': dept.id})

    def _screen(self, close, user):
        """The screen as the form's button opens it, made and saved as that user."""
        return self._reopened(close.with_user(user).action_retail_fix(), user)

    def _reopened(self, action, user):
        """The screen a click opened again, read afresh."""
        self.assertEqual(action['res_model'], 'retail.month.close.fix')
        self.assertEqual(action['target'], 'new')
        return self.Fix.with_user(user).browse(action['res_id'])

    # ------------------------------------------------------------------ the error's button

    def test_the_error_refusing_the_close_carries_the_button(self):
        """Still a UserError for every caller, shown by the web client as a RedirectWarning: the
        message, then the button opening the screen on this close."""
        _record, dept = self._draft(date(2026, 3, 14))
        close = self._close(dept)

        # Overtime no longer holds the close; the absences do (ar_leave).
        error = close.with_user(self.hr)._retail_held("1 still holds the close")
        self.assertIsInstance(error, RetailCloseHeld)
        self.assertEqual(error.context['exception_class'], 'odoo.exceptions.RedirectWarning')
        message, action_id, button, context = error.args
        self.assertEqual(str(error), message)
        self.assertIn("1", message)
        self.assertTrue(button)
        # Nothing is made while refusing: the button's server action makes the screen.
        self.assertFalse(self.Fix.search([('close_id', '=', close.id)]))

        opened = self.env['ir.actions.server'].browse(action_id).with_user(self.hr) \
            .with_context(**context).run()

        screen = self._reopened(opened, self.hr)
        self.assertEqual(screen.close_id, close)
        self.assertEqual(len(screen.overtime_line_ids), 1)

    def test_the_screen_is_opened_saved_and_without_defaults(self):
        """Saved, or the web client refuses every row's button; and no default_* in the context
        every button on it carries, which would land on whatever a decision creates."""
        _record, dept = self._draft(date(2026, 3, 14))
        action = self._close(dept).with_user(self.hr).action_retail_fix()
        self.assertTrue(self.Fix.browse(action['res_id']).overtime_line_ids.ids)
        self.assertFalse([key for key in action['context'] if key.startswith('default_')])

    # ------------------------------------------------------------------ the rows

    def test_the_operations_manager_approves_from_the_screen(self):
        record, dept = self._draft(date(2026, 3, 14))
        close = self._close(dept)

        screen = self._screen(close, self.operations)
        self.assertEqual(screen.blocking_count, 0)   # the close refuses it
        line = screen.overtime_line_ids
        self.assertEqual(line.attendance_id, record)
        self.assertEqual(line.decide, 'approve')
        self.assertTrue(line.selected)
        self.assertTrue(line.may_refuse)

        after = self._reopened(line.action_fix_line_approve(), self.operations)

        self.assertEqual(record.retail_overtime_state, 'approved')
        self.assertEqual(record.retail_overtime_decided_by, self.operations)
        self.assertEqual(after.blocking_count, 0)
        self.assertFalse(after.overtime_line_ids)
        self.assertIn("1", after.notice)

    def test_hr_does_not_decide_the_overtime(self):
        _record, dept = self._draft(date(2026, 3, 14))
        line = self._screen(self._close(dept), self.hr).overtime_line_ids
        self.assertFalse(line.decide)
        self.assertFalse(line.may_refuse)
        self.assertTrue(line.note, "it says whom it waits for")

    def test_nobody_decides_their_own_hours_from_the_screen(self):
        employee, dept = self._branch_employee()
        employee.sudo().user_id = self.operations
        record, _dept = self._draft(date(2026, 3, 14), employee, dept)
        screen = self._screen(self._close(dept), self.operations)
        line = screen.overtime_line_ids
        self.assertFalse(line.decide)
        self.assertFalse(line.selected)
        self.assertIn("own", line.note)

        with self.assertRaises(UserError):
            screen._retail_fix_run(line, 'approve')
        self.assertEqual(record.retail_overtime_state, 'draft')

    def test_a_refusal_needs_its_reason(self):
        record, dept = self._draft(date(2026, 3, 14))
        screen = self._screen(self._close(dept), self.operations)
        line = screen.overtime_line_ids

        with self.assertRaises(UserError):
            line.action_fix_line_refuse()
        self.assertEqual(record.retail_overtime_state, 'draft')

        screen.overtime_reason = "Not needed that evening"
        line.action_fix_line_refuse()

        self.assertEqual(record.retail_overtime_state, 'refused')
        self.assertEqual(record.retail_overtime_refusal_reason, "Not needed that evening")

    def test_the_ticked_rows_are_decided_and_the_rest_told_back(self):
        """One row the rules refuse leaves the others decided, and says why."""
        first, dept = self._draft(date(2026, 3, 14))
        employee = first.employee_id
        second, _dept = self._draft(date(2026, 3, 15), employee, dept)
        own_employee = self._employee("Own Hours Ops", department_id=dept.id)
        own_employee.sudo().write({'wage': 9000.0, 'user_id': self.operations.id})
        own, _dept = self._draft(date(2026, 3, 16), own_employee, dept)
        close = self._close(dept)
        screen = self._screen(close, self.operations)
        self.assertEqual(len(screen.overtime_line_ids), 3)

        # All three, past what the screen offers: the record's own rule still refuses the third.
        action = screen._retail_fix_run(screen.overtime_line_ids, 'approve')

        self.assertEqual((first | second).mapped('retail_overtime_state'),
                         ['approved', 'approved'])
        self.assertEqual(own.retail_overtime_state, 'draft')
        after = self._reopened(action, self.operations)
        self.assertIn("2", after.notice)
        self.assertIn(own_employee.name, after.notice)
        self.assertEqual(after.overtime_count, 1)

    def test_approve_the_ticked_skips_what_is_not_yours(self):
        first, dept = self._draft(date(2026, 3, 14))
        screen = self._screen(self._close(dept), self.operations)
        screen.overtime_line_ids.selected = False

        with self.assertRaises(UserError):
            screen.with_context(retail_fix_kind='overtime').action_fix_approve()

        screen.overtime_line_ids.selected = True
        screen.with_context(retail_fix_kind='overtime').action_fix_approve()
        self.assertEqual(first.retail_overtime_state, 'approved')

    def test_a_button_names_a_list_the_screen_has(self):
        _record, dept = self._draft(date(2026, 3, 14))
        screen = self._screen(self._close(dept), self.operations)
        with self.assertRaises(UserError):
            screen.with_context(retail_fix_kind='payslip_run').action_fix_approve()

    def test_a_reminder_goes_to_whoever_holds_the_rows(self):
        record, dept = self._draft(date(2026, 3, 14))
        record.sudo().retail_overtime_state = 'proposed'
        screen = self._screen(self._close(dept), self.hr)
        self.assertFalse(screen.overtime_line_ids.decide)
        Message = self.env['mail.message'].sudo()
        before = Message.search_count([('body', 'ilike', 'reminds you')])

        action = screen.with_context(retail_fix_kind='overtime').action_fix_remind()

        self.assertGreater(Message.search_count([('body', 'ilike', 'reminds you')]), before)
        self.assertIn(self.operations.name, self._reopened(action, self.hr).notice)

    # ------------------------------------------------------------------ closing from it

    def test_the_month_closes_from_the_screen_and_refuses_the_overtime_left_waiting(self):
        record, dept = self._draft(date(2026, 3, 14))
        close = self._close(dept)
        self._screen(close, self.hr).action_fix_close_month()
        self.assertEqual(close.state, 'to_approve', "the waiting overtime no longer holds HR")
        self.assertNotEqual(record.retail_overtime_state, 'refused',
                            "refused when the month closes, not when HR asks")

        self._screen(close, self.ceo).action_fix_close_month()
        self.assertEqual(close.state, 'closed')
        self.assertEqual(record.retail_overtime_state, 'refused')

    def test_who_closes_is_read_as_the_user_not_as_the_system(self):
        _record, dept = self._draft(date(2026, 3, 14))
        close = self._close(dept)
        self.assertFalse(self._screen(close, self.hr).user_closes)
        self.assertTrue(self._screen(close, self.ceo).user_closes)

    def test_the_form_offers_the_button_while_something_waits(self):
        _record, dept = self._draft(date(2026, 3, 14))
        close = self._close(dept)
        self.assertTrue(close.pending_count)
        arch = self.env['retail.attendance.month.close'].get_view(
            self.env.ref('ar_attendance.view_attendance_month_close_form').id)['arch']
        self.assertIn('action_retail_fix', arch)
