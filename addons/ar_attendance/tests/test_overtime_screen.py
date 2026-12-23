"""The overtime screen as the owner approved it: cards, a short reason that never
narrates a change of the rate, and a closed month's leftovers out of the current work. And the
rule that came with it: a month does not close while any of its overtime is undecided."""
from datetime import date

from lxml import etree

from odoo.exceptions import UserError
from odoo.tests import tagged

from . import test_overtime as base
from . import test_overtime_rest_day as rest
from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestOvertimeScreen(RetailAttendanceCase):

    # Borrowed by name, as test_overtime_rest_day does: a subclass would rerun every test.
    _branch = base.TestOvertime._branch
    _policy = base.TestOvertime._policy
    _roster = base.TestOvertime._roster
    _attendance = base.TestOvertime._attendance
    _branch_employee = base.TestOvertime._branch_employee
    _week = rest.TestOvertimeRestDay._week

    def setUp(self):
        super().setUp()
        self.branches_root = self.env.ref('ar_hr.branches_department')
        self.shift = self.env.ref('ar_attendance.shift_morning_9_6')  # 09:00-18:00
        self.operations = self._user_in('ar_hr.group_ceo', 'screen.ops')  # overtime is the GM's

    def _draft(self, day):
        """Overtime of two hours on `day`: the 09:00-18:00 shift worked to 20:00."""
        employee, dept = self._branch_employee()
        self._roster(employee, day)
        record = self._attendance(employee, day, 9.0, 20.0)
        record._retail_calculate_overtime()
        self.assertEqual(record.retail_overtime_state, 'draft')
        return record, dept

    def _close(self, dept):
        return self.env['retail.attendance.month.close'].create({
            'date_from': '2026-03-01', 'date_to': '2026-03-31', 'department_id': dept.id})

    # ------------------------------------------------------------------ the reason

    def test_the_reason_is_one_line_about_the_hours(self):
        record, _dept = self._draft(date(2026, 3, 9))

        reason = record.retail_overtime_reason

        self.assertEqual(reason.count("\n"), 0, reason)
        self.assertIn("120 minutes after", reason)
        self.assertIn("2 whole hour(s) count", reason)
        self.assertNotIn("basic salary", reason, "the rate is on the form, not in the reason")

    def test_a_rest_day_is_not_measured_from_a_shift_end(self):
        """The rest day's reason said the shift ended at 5 PM and the last scan was 539 minutes
        later, for a day that ended at 8:30 PM: it was the shift-end sentence over the whole
        day's minutes."""
        employee, _dept = self._branch_employee()
        days = self._week(employee)
        record = days[rest.TUESDAY]
        self.assertTrue(record.retail_overtime_rest_day)

        reason = record.retail_overtime_reason

        self.assertIn("weekly rest day", reason)
        self.assertIn("8:00", reason, "the time worked, as hours and minutes")
        self.assertNotIn("shift ended", reason)
        self.assertEqual(record.retail_overtime_hours_note, "from 8:00 worked")

    def test_no_sentence_about_a_change_of_the_rate_anywhere(self):
        record, _dept = self._draft(date(2026, 3, 10))
        record.sudo().write({'retail_overtime_restamps': [
            {'date': '2026-03-11', 'old': 1.5, 'new': 1.0, 'before': 50.0, 'after': 33.3333}]})
        self.env['res.lang']._activate_lang('ar_001')
        self.env['ir.module.module']._load_module_terms(['ar_attendance'], ['ar_001'])

        for lang in ('en_US', 'ar_001'):
            with self.subTest(lang=lang):
                shown = record.with_context(lang=lang)
                record.invalidate_recordset()
                text = " ".join(filter(None, [shown.retail_overtime_reason,
                                              shown.retail_overtime_status_note]))
                for banned in ("re-stamped", "became", "اتعدّل الأجر", "كانت", "بقت"):
                    self.assertNotIn(banned, text)

    # ------------------------------------------------------------------ where it stands

    def test_the_status_line_says_where_the_request_waits(self):
        record, _dept = self._draft(date(2026, 3, 12))
        self.assertIn("General Manager", record.retail_overtime_status_note)

        record.sudo().write({'retail_overtime_state': 'proposed'})
        self.assertIn("General Manager", record.retail_overtime_status_note)

        record.sudo().write({'retail_overtime_state': 'approved',
                             'retail_overtime_decided_by': self.operations.id})
        self.assertIn("Approved by screen.ops", record.retail_overtime_status_note)

    def test_the_hours_note_names_the_minutes_after_the_shift(self):
        record, _dept = self._draft(date(2026, 3, 13))
        self.assertEqual(record.retail_overtime_hours_note, "120 minutes after the shift")
        self.assertTrue(record.retail_overtime_in_clock)
        self.assertTrue(record.retail_overtime_out_clock)

    # ------------------------------------------------------------------ the month

    def test_the_close_refuses_the_overtime_nobody_approved(self):
        """What nobody approved by the close is refused by it, with the reason."""
        record, dept = self._draft(date(2026, 3, 14))
        close = self._close(dept)
        self.assertEqual(close.pending_overtime_count, 1)
        ceo = self._user_in('ar_hr.group_ceo', 'screen.ceo')

        close.with_user(ceo).action_close()

        self.assertEqual(close.state, 'closed')
        self.assertEqual(record.retail_overtime_state, 'refused')
        self.assertEqual(record.retail_overtime_refusal_reason,
                         "Not approved before the month was closed.")
        self.assertEqual(record.retail_overtime_decided_by, ceo)
        self.assertEqual(close.pending_overtime_count, 0)

    def test_a_closed_months_leftover_waits_on_nobody(self):
        """A request left undecided before the rule: not in «waiting for me», not on the
        dashboard's count, and under its own filter."""
        record, dept = self._draft(date(2026, 3, 16))
        record.sudo().retail_overtime_state = 'proposed'
        Attendance = self.env['hr.attendance'].with_user(self.operations)
        mine = [('id', '=', record.id)]
        self.assertEqual(Attendance.search(mine + [('retail_overtime_waiting_me', '=', True)]),
                         record)

        record.sudo().retail_overtime_state = 'none'
        self._close(dept).with_user(self._user_in('ar_hr.group_ceo', 'leftover.ceo')).action_close()
        record.sudo().retail_overtime_state = 'proposed'

        self.assertTrue(record.retail_overtime_month_closed)
        self.assertFalse(Attendance.search(mine + [('retail_overtime_waiting_me', '=', True)]))
        self.assertEqual(Attendance.search(mine + [('retail_overtime_waiting_me', '=', False)]),
                         record)
        self.assertIn("closed", record.retail_overtime_status_note)
        with self.assertRaises(UserError):
            record.with_user(self.operations).action_overtime_approve()

    # ------------------------------------------------------------------ the screens

    def test_the_overtime_screens_open_on_cards(self):
        for xmlid in ('ar_attendance.action_overtime_approvals', 'ar_attendance.action_overtime_all'):
            with self.subTest(action=xmlid):
                action = self.env.ref(xmlid)
                self.assertEqual(action.view_mode.split(',')[0], 'kanban')
                self.assertNotIn('search_default_by_employee', action.context,
                                 "a grouping is a column per person on the cards")

    def test_the_form_reads_for_hr_and_for_the_general_manager(self):
        record, _dept = self._draft(date(2026, 3, 18))
        view = self.env.ref('ar_attendance.view_attendance_overtime_form')
        for user in (self._user_in('hr.group_hr_user', 'screen.form.hr'), self.operations):
            with self.subTest(user=user.login):
                records = self.env['hr.attendance'].with_user(user)
                arch = records.get_views([(view.id, 'form')])['views']['form']['arch']
                names = {node.get('name') for node in etree.fromstring(arch).iter('field')}
                spec = {name: {} for name in names if not records._fields[name].relational}
                records.browse(record.id).web_read(spec)
