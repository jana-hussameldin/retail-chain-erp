"""A transfer takes its whole month to the new branch.

.

The month here is 21 August to 20 September 2026; the transfer is on 1 September.
"""
from datetime import date, datetime

from odoo.tests import tagged

from .test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase

NEXT_FROM = date(2026, 9, 21)
MOVED_ON = date(2026, 9, 1)


@tagged('post_install', '-at_install')
class TestTransferTakesTheWholeMonth(PayrollCase):

    def setUp(self):
        super().setUp()
        self.Close = self.env['retail.attendance.month.close'].sudo()
        # A company-wide close holds every branch's days. An open one is dropped inside the
        # test's transaction; one already sent or closed makes the month settled for everybody,
        # which is not what these tests measure.
        company_wide = self.Close.search([('department_id', '=', False),
                                          ('date_from', '<=', NEXT_FROM),
                                          ('date_to', '>=', MONTH_FROM)])
        if company_wide.filtered(lambda close: close.state != 'open'):
            self.skipTest("A company-wide close over the month has already been sent or closed.")
        company_wide.unlink()
        self.old = self.branch
        self.new = self.env['hr.department'].create({
            'name': "Transfer Month New Branch",
            'parent_id': self.env.ref('ar_hr.branches_department').id})
        self.moved = self._employee(wage=6000.0)
        self.stays = self._employee(wage=6000.0)

    def _transfer(self, employee=None, day=MOVED_ON, to=None):
        wizard = self.env['retail.employee.transfer.wizard'].create({
            'employee_id': (employee or self.moved).id, 'to_department_id': (to or self.new).id,
            'date': day, 'reason': "Needed at the new branch"})
        summary = wizard.summary
        wizard.action_confirm()
        transfer = (employee or self.moved).retail_transfer_ids.filtered(
            lambda t: t.date == day)
        return transfer, summary

    def _close(self, branch, date_from=MONTH_FROM, date_to=MONTH_TO):
        """The branch's month closed as action_close leaves it: closed, its days stamped."""
        close = self.Close.create({'date_from': date_from, 'date_to': date_to,
                                   'department_id': branch.id})
        close.write({'state': 'closed'})
        self.Day.sudo().search(close._covered_days_domain()).write({'close_id': close.id})
        return close

    def _open_close(self, branch):
        return self.Close.create({'date_from': MONTH_FROM, 'date_to': MONTH_TO,
                                  'department_id': branch.id})

    def _overtime(self, employee, shift_day):
        attendance = self.env['hr.attendance'].create({
            'employee_id': employee.id,
            'check_in': datetime.combine(shift_day, datetime.min.time()).replace(hour=6),
            'check_out': datetime.combine(shift_day, datetime.min.time()).replace(hour=18)})
        attendance.sudo().write({'retail_overtime_state': 'proposed',
                                 'retail_shift_day': shift_day})
        return attendance

    def test_the_whole_month_is_filed_in_the_new_branch(self):
        last_month = self._day(self.moved, date(2026, 8, 15), 'ok')
        before = self._day(self.moved, date(2026, 8, 25), 'absent', 1.0)
        after = self._day(self.moved, date(2026, 9, 10), 'ok')
        worked_before = self._overtime(self.moved, date(2026, 8, 26))

        transfer, summary = self._transfer()

        self.assertEqual(transfer.filed_from, MONTH_FROM)
        self.assertIn("whole month", summary)
        self.assertEqual((before.department_id, after.department_id), (self.new, self.new))
        self.assertEqual(worked_before.department_id, self.new)
        self.assertEqual(last_month.department_id, self.old, "the month before stays")
        # The day is still judged by the branch it was worked in: its shifts and its rest day.
        self.assertEqual(self.moved._retail_department_on(date(2026, 8, 25)), self.old)

    def test_the_old_branch_close_neither_counts_nor_waits_for_them(self):
        self._day(self.moved, date(2026, 8, 25), 'absent', 1.0, missing_punch=True)
        self._day(self.moved, date(2026, 9, 10), 'ok')
        self._overtime(self.moved, date(2026, 8, 26))
        colleague = self._day(self.stays, date(2026, 8, 25), 'ok')
        self._transfer()

        old, new = self._open_close(self.old), self._open_close(self.new)
        self.assertEqual((old.day_count, old.employee_count), (1, 1))
        self.assertEqual((old.missing_punch_day_count, old.pending_overtime_count), (0, 0))
        self.assertEqual((new.day_count, new.employee_count), (2, 1))
        self.assertEqual((new.missing_punch_day_count, new.pending_overtime_count), (1, 1))

        old.unlink()
        closed = self._close(self.old)
        self.assertEqual(self.Day.sudo().search([('close_id', '=', closed.id)]), colleague)

    def test_one_payslip_in_the_new_branch_for_the_whole_month(self):
        absent = self._day(self.moved, date(2026, 8, 25), 'absent', 1.0)
        self._day(self.moved, date(2026, 9, 10), 'ok')
        self._day(self.stays, date(2026, 8, 25), 'ok')
        self._transfer()
        # Only the new branch has closed: the old one's month, still open, is not his.
        self._close(self.new)

        run = self.env['hr.payslip.run'].create({
            'date_start': MONTH_FROM, 'date_end': MONTH_TO,
            'retail_department_ids': [(6, 0, (self.old | self.new).ids)]})
        run.action_retail_generate()

        slips = self.env['hr.payslip'].search([('employee_id', '=', self.moved.id),
                                               ('date_from', '=', MONTH_FROM)])
        self.assertEqual(len(slips), 1)
        self.assertEqual(slips.payslip_run_id, run)
        self.assertEqual((slips.date_from, slips.date_to), (MONTH_FROM, MONTH_TO))
        self.assertIn(absent, slips._retail_attendance_days(),
                      "the day worked before the move is on the one payslip")
        self.assertNotIn(self.stays, run.slip_ids.employee_id, "the old branch is still open")

        self.env.invalidate_all()
        lines = {line.department_id: line for line in run.retail_branch_ids}
        self.assertTrue(lines[self.new].is_ready)
        self.assertEqual(lines[self.new].payslip_count, 1)
        self.assertEqual((lines[self.old].employee_count, lines[self.old].payslip_count), (1, 0))

        sheet = self.env['retail.salary.charge.report'].create({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO})
        row = sheet._salary_sheet_row(slips)
        self.assertEqual(row['branch'], self.new.name)
        self.assertIn("الشهر كله في %s" % self.new.name, row['notes'])
        self.assertNotIn("يوم في %s" % self.old.name, row['notes'])

    def test_a_closed_month_stays_where_it_was_closed(self):
        before = self._day(self.moved, date(2026, 8, 25), 'absent', 1.0)
        after = self._day(self.moved, date(2026, 9, 10), 'ok')
        closed = self._close(self.old)
        totals = (closed.day_count, closed.deduction_days_total, closed.employee_count)

        transfer, _summary = self._transfer()
        next_month = self._day(self.moved, date(2026, 9, 25), 'ok')

        self.assertEqual(transfer.filed_from, NEXT_FROM, "the next month is the first it takes")
        self.assertEqual((before.department_id, after.department_id), (self.old, self.old))
        self.assertEqual((before.close_id, after.close_id), (closed, closed))
        closed.invalidate_recordset()
        self.assertEqual((closed.day_count, closed.deduction_days_total, closed.employee_count),
                         totals)
        self.assertEqual(self._open_close(self.new).day_count, 0)
        self.assertEqual(next_month.department_id, self.new)

    def test_a_paid_month_is_not_moved(self):
        before = self._day(self.moved, date(2026, 8, 25), 'ok')
        self._payslip(self.moved).action_payslip_done()

        transfer, _summary = self._transfer()

        self.assertEqual(transfer.filed_from, NEXT_FROM)
        self.assertEqual(before.department_id, self.old)

    def test_a_month_split_between_two_branches_waits_for_both(self):
        """A transfer filed from its own day -- one recorded into a month already closed on one
        side before this rule -- leaves the month in two branches. The close of one of them is
        not the whole month: payroll waits for the other."""
        self._day(self.moved, date(2026, 8, 25), 'ok')
        self._day(self.moved, date(2026, 9, 10), 'ok')
        self.env['retail.employee.transfer'].sudo().create({
            'employee_id': self.moved.id, 'kind': 'transfer', 'date': MOVED_ON,
            'filed_from': MOVED_ON, 'applied': True, 'from_department_id': self.old.id,
            'to_department_id': self.new.id, 'reason': "Filed from its day"})
        self.moved.sudo().with_context(retail_transfer=True).department_id = self.new

        closed_through = self.Close._retail_closed_through
        self._close(self.new)
        self.assertNotIn(self.moved.id, closed_through(self.moved, MONTH_FROM, MONTH_TO))
        self._close(self.old)
        self.assertIn(self.moved.id, closed_through(self.moved, MONTH_FROM, MONTH_TO))

    def test_the_twentieth_takes_the_month_and_the_twenty_first_starts_the_next(self):
        on_the_20th, on_the_21st = self.moved, self._employee(wage=6000.0)
        days_20 = self._day(on_the_20th, date(2026, 8, 25), 'ok')
        days_21 = self._day(on_the_21st, date(2026, 9, 20), 'ok')

        last_day, _summary = self._transfer(on_the_20th, MONTH_TO)
        first_day, summary = self._transfer(on_the_21st, NEXT_FROM)

        self.assertEqual(last_day.filed_from, MONTH_FROM)
        self.assertEqual(days_20.department_id, self.new)
        self.assertEqual(first_day.filed_from, NEXT_FROM)
        self.assertEqual(days_21.department_id, self.old)
        self.assertNotIn("whole month", summary)
