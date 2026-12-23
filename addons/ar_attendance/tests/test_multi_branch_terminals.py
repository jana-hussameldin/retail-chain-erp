"""Somebody enrolled on every branch's terminal. Their own branch's terminal is the one that holds their scans: another
branch's terminal speaking says nothing of them, so a day its own terminal has not delivered waits
for it, on the judged day and on the today board alike."""
from freezegun import freeze_time

from odoo.tests import tagged

from .common import RetailAttendanceCase
from .test_absence import AbsenceSetup


@tagged('post_install', '-at_install')
class TestMultiBranchDay(AbsenceSetup, RetailAttendanceCase):
    terminals_deliver = False

    def setUp(self):
        super().setUp()
        self.elsewhere = self._department(name="Absence Elsewhere")
        self.other = self._device(department=self.elsewhere, serial_number='ABSENCE0002')
        self._enrol(self.other, 'D1', self.employee)

    def _colleague_scan(self, device, when='08:00:00'):
        return self._punch(device, 'NOT-ENROLLED-99', when='%s %s' % (self.day, when))

    def test_another_branch_delivering_does_not_judge_a_day_its_own_terminal_holds(self):
        self._roster()
        self._colleague_scan(self.other)   # the other branch's terminal delivered; theirs never

        self._evaluate()

        record = self._day()
        self.assertEqual(record.state, 'awaiting_device')
        self.assertEqual(record.deduction_days, 0.0)

        self._colleague_scan(self.device)
        self._evaluate()
        record = self._day()
        self.assertEqual(record.state, 'absent', "their own terminal delivered: judged")
        self.assertEqual(record.deduction_days, 1.5)

    def test_a_scan_at_another_branch_waits_for_that_terminal_too(self):
        """Their check-in at the other branch, whose terminal went quiet before the shift ended:
        their check-out may be on it, though their own terminal delivered."""
        self._roster()
        self._colleague_scan(self.device)
        self._punch(self.other, 'D1', when='%s 06:00:00' % self.day)
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self.other.sudo().write({'last_seen': '%s 10:00:00' % self.day})

        self._evaluate()
        record = self._day()
        self.assertEqual(record.state, 'awaiting_device')
        self.assertFalse(record.missing_punch)

        self.other.sudo().write({'last_seen': '%s 23:00:00' % self.day})
        self._evaluate()
        self.assertTrue(self._day().missing_punch, "both terminals delivered: judged")

    def test_with_no_terminal_of_their_own_branch_any_terminal_still_judges(self):
        self.env['retail.device.enrolment'].search(
            [('employee_id', '=', self.employee.id), ('device_id', '=', self.device.id)]).unlink()
        self._roster()
        self._colleague_scan(self.other)

        self._evaluate()

        self.assertEqual(self._day().state, 'absent')


@tagged('post_install', '-at_install')
class TestMultiBranchBoard(RetailAttendanceCase):
    terminals_deliver = False

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Multi Board Home", parent_id=root.id)
        self.elsewhere = self._department("Multi Board Elsewhere", parent_id=root.id)
        Policy = self.env['retail.branch.policy']
        Policy.search([('department_id', '=', self.branch.id)]).unlink()
        Policy.create({'department_id': self.branch.id, 'shift_policy': 'roster'})
        shift = self.env['retail.shift.type'].create({
            'name': 'MULTI_BOARD', 'code': 'MULTI_BOARD_%s' % self.env.uid, 'hour_from': 8.0,
            'hour_to': 17.0, 'shift_family': 'morning', 'effective_date': '2024-01-01'})
        self.device = self._device(department=self.branch, serial_number='MULTIB001')
        self.other = self._device(department=self.elsewhere, serial_number='MULTIB002')
        self.person = self._employee("Multi Board Person", department_id=self.branch.id,
                                     badge=False)
        self._enrol(self.device, 'M1', self.person)
        self._enrol(self.other, 'M1', self.person)
        self.env['retail.shift.roster'].create({
            'employee_id': self.person.id, 'date': '2026-09-21', 'shift_type_id': shift.id})

    def _board(self):
        with freeze_time('2026-09-21 15:00:00'):   # 18:00 in Cairo, the 08-17 shift is over
            board = self.env['hr.employee']._retail_today_board()
        return {key: set(ids) for key, ids in board.items()}

    def test_their_own_terminal_silent_leaves_them_pending_though_another_delivered(self):
        self._punch(self.other, 'NOT-ENROLLED-1', when='2026-09-21 06:00:00')
        self.other.sudo().write({'last_seen': '2026-09-21 14:30:00'})
        self.device.sudo().write({'last_seen': '2026-09-21 06:00:00'})   # 09:00, then nothing

        board = self._board()
        self.assertIn(self.person.id, board['pending'])
        self.assertNotIn(self.person.id, board['absent'])

        self._punch(self.device, 'NOT-ENROLLED-2', when='2026-09-21 06:00:00')
        self.device.sudo().write({'last_seen': '2026-09-21 14:30:00'})
        self.assertIn(self.person.id, self._board()['absent'], "their own terminal delivered")


@tagged('post_install', '-at_install')
class TestMultiBranchBoardQueries(RetailAttendanceCase):
    """Working out which of their terminals matter must not cost the board a query per person."""

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Multi Count Home", parent_id=root.id)
        Policy = self.env['retail.branch.policy']
        Policy.search([('department_id', '=', self.branch.id)]).unlink()
        Policy.create({'department_id': self.branch.id, 'shift_policy': 'roster'})
        self.device = self._device(department=self.branch, serial_number='MULTIC001')
        self.other = self._device(department=self._department(
            "Multi Count Elsewhere", parent_id=root.id), serial_number='MULTIC002')
        self.shift = self.env['retail.shift.type'].create({
            'name': 'MULTI_COUNT', 'code': 'MULTI_COUNT_%s' % self.env.uid, 'hour_from': 8.0,
            'hour_to': 17.0, 'shift_family': 'morning', 'effective_date': '2024-01-01'})

    def _queries_for(self, how_many):
        for index in range(how_many):
            person = self._employee("Multi Count %s" % index, department_id=self.branch.id,
                                    badge=False)
            self._enrol(self.device, 'C%s' % person.id, person)
            self._enrol(self.other, 'C%s' % person.id, person)
            self.env['retail.shift.roster'].create(
                {'employee_id': person.id, 'date': '2026-09-21', 'shift_type_id': self.shift.id})
        Employee = self.env['hr.employee']
        with freeze_time('2026-09-21 15:00:00'):
            Employee._retail_today_details()
            self.env.invalidate_all()
            before = self.env.cr.sql_log_count
            Employee._retail_today_details()
            return self.env.cr.sql_log_count - before

    def test_more_people_enrolled_everywhere_do_not_cost_more_queries(self):
        first = self._queries_for(3)
        second = self._queries_for(12)
        self.assertLessEqual(second, first + 4, (first, second))
