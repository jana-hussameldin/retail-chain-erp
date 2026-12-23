from datetime import date, datetime, timedelta

from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestOvertime(RetailAttendanceCase):
    """Overtime: entitlement, the whole-hour rule, the rate, and the two levels of approval."""

    def setUp(self):
        super().setUp()
        self.branches_root = self.env.ref('ar_hr.branches_department')
        self.shift = self.env.ref('ar_attendance.shift_morning_9_6')  # 09:00-18:00, 9h
        self.default_class = self.env.ref('ar_attendance.overtime_class_default')
        self.accountant_class = self.env.ref('ar_attendance.overtime_class_accountants')

    # ------------------------------------------------------------------ fixtures

    def _branch(self, name="Overtime Branch"):
        """A real branch: a department under الفروع, so _retail_is_branch says yes."""
        return self._department(name, parent_id=self.branches_root.id)

    def _policy(self, department, **values):
        return self.env['retail.branch.policy'].create({
            'department_id': department.id,
            'shift_policy': 'roster',
            **values,
        })

    def _roster(self, employee, day, shift=None):
        return self.env['retail.shift.roster'].create({
            'employee_id': employee.id,
            'date': day,
            'shift_type_id': (shift or self.shift).id,
        })

    def _attendance(self, employee, day, check_in_local, check_out_local):
        """An attendance stamped with its shift day, as pairing would have produced it.

        Times are given as local Cairo wall clock hours and converted to the UTC the model stores,
        because that is the direction every real record travels.
        """
        tz = employee._punch_activity_timezone()
        from zoneinfo import ZoneInfo

        def utc(hour_float, day_offset=0):
            base = datetime.combine(day + timedelta(days=day_offset), datetime.min.time())
            local = base.replace(tzinfo=tz) + timedelta(hours=hour_float)
            return local.astimezone(ZoneInfo('UTC')).replace(tzinfo=None)

        in_hour, in_offset = check_in_local if isinstance(check_in_local, tuple) \
            else (check_in_local, 0)
        out_hour, out_offset = check_out_local if isinstance(check_out_local, tuple) \
            else (check_out_local, 0)

        return self.env['hr.attendance'].create({
            'employee_id': employee.id,
            'check_in': utc(in_hour, in_offset),
            'check_out': utc(out_hour, out_offset),
            'retail_shift_day': day,
        })

    def _branch_employee(self, wage=9000.0, **values):
        department = self._branch()
        self._policy(department)
        employee = self._employee("Branch Worker", department_id=department.id, **values)
        employee.sudo().write({'wage': wage})
        return employee, department

    # ------------------------------------------------------------------ the whole-hour rule

    def test_fifty_minutes_past_the_shift_end_pays_nothing(self):
        employee, _dept = self._branch_employee()
        day = date(2026, 3, 2)
        self._roster(employee, day)
        attendance = self._attendance(employee, day, 9.0, 18.0 + 50 / 60)

        attendance._retail_calculate_overtime()

        self.assertEqual(attendance.retail_overtime_minutes, 50)
        self.assertEqual(attendance.retail_overtime_hours, 0.0)
        self.assertEqual(attendance.retail_overtime_state, 'none')

    def test_one_hour_fifty_pays_exactly_one_hour(self):
        """The rounding is DOWN, always. The minutes are still shown so the shortfall is visible."""
        employee, _dept = self._branch_employee()
        day = date(2026, 3, 3)
        self._roster(employee, day)
        attendance = self._attendance(employee, day, 9.0, 19.0 + 50 / 60)

        attendance._retail_calculate_overtime()

        self.assertEqual(attendance.retail_overtime_minutes, 110)
        self.assertEqual(attendance.retail_overtime_hours, 1.0)
        self.assertEqual(attendance.retail_overtime_state, 'draft')

    def test_seconds_never_decide_a_payable_hour(self):
        """59 minutes and 59 seconds is 59 minutes, not an hour.

        The lateness engine learned this on real data: comparing before flooring let a fraction of
        a minute cross a threshold, and produced a figure nobody could read back to the employee.
        """
        employee, _dept = self._branch_employee()
        day = date(2026, 3, 4)
        self._roster(employee, day)
        attendance = self._attendance(employee, day, 9.0, 18.0 + (59 * 60 + 59) / 3600)

        attendance._retail_calculate_overtime()

        self.assertEqual(attendance.retail_overtime_minutes, 59)
        self.assertEqual(attendance.retail_overtime_hours, 0.0)

    # ------------------------------------------------------------------ where the clock starts

    def test_a_late_arrival_does_not_move_the_overtime_start(self):
        """Overtime is measured from the scheduled end, never from arrival -- and since
        a lateness the full day made up is not paid as overtime as well.

        Two employees leave at the same moment; one arrived an hour late. The punctual one earns
        2:10 past the end; the late one worked 10:10, so his lateness is not charged and only the
        70 minutes beyond the nine-hour day are overtime: one whole hour.
        """
        punctual, department = self._branch_employee()
        late = self._employee("Late Starter", department_id=department.id)
        late.sudo().write({'wage': 9000.0})

        day = date(2026, 3, 5)
        self._roster(punctual, day)
        self._roster(late, day)

        on_time = self._attendance(punctual, day, 9.0, 20.0 + 10 / 60)
        arrived_late = self._attendance(late, day, 10.0, 20.0 + 10 / 60)

        (on_time | arrived_late)._retail_calculate_overtime()

        self.assertEqual(on_time.retail_overtime_hours, 2.0)
        self.assertEqual(arrived_late.retail_overtime_hours, 1.0,
                         "the hour that made up the lateness is not overtime too")

    # ------------------------------------------------------------------ the rate

    def test_the_hourly_rate_is_salary_over_days_over_paid_hours(self):
        employee, _dept = self._branch_employee(wage=9000.0)
        day = date(2026, 3, 6)
        self._roster(employee, day)
        attendance = self._attendance(employee, day, 9.0, 20.0)

        attendance._retail_calculate_overtime()

        # 9000 / 30 / 9 = 33.333..., and an overtime hour is paid as an ordinary hour.
        self.assertAlmostEqual(attendance.retail_overtime_rate, 9000 / 30 / 9, places=4)
        self.assertEqual(attendance.retail_overtime_multiplier, 1.0)
        self.assertEqual(attendance.retail_overtime_hours, 2.0)
        # The amount is money and rounds to the currency's two decimals; the rate is a rate and
        # keeps four. That asymmetry is deliberate -- rounding the rate first and then multiplying
        # by the hours is what made the printed total disagree with the printed rate.
        self.assertAlmostEqual(attendance.retail_overtime_amount,
                               2.0 * (9000 / 30 / 9), places=2)
        self.assertEqual(attendance.retail_overtime_base_hours, 9.0)

    def test_an_accountant_is_paid_on_eight_hours_not_nine(self):
        """The classification only has to reach the employee through hr.job. Nothing else changes:
        the shift is still nine hours long, so overtime still starts at 18:00."""
        job = self.env['hr.job'].create({'name': "Branch Accountant"})
        self.accountant_class.job_ids = [(4, job.id)]

        employee, _dept = self._branch_employee(wage=9000.0)
        employee.sudo().write({'job_id': job.id})
        employee.invalidate_recordset()

        day = date(2026, 3, 7)
        self._roster(employee, day)
        attendance = self._attendance(employee, day, 9.0, 20.0)

        attendance._retail_calculate_overtime()

        self.assertEqual(attendance.retail_overtime_class_id, self.accountant_class)
        self.assertEqual(attendance.retail_overtime_base_hours, 8.0)
        self.assertAlmostEqual(attendance.retail_overtime_rate, 9000 / 30 / 8, places=4)
        self.assertEqual(attendance.retail_overtime_hours, 2.0,
                         "The classification sets the rate, not when overtime starts")

    def test_no_salary_records_the_hours_and_says_the_rate_is_unknown(self):
        """Zero pay because nothing is known is not the same as zero pay because nothing is owed.

        Every employee in the live database is in exactly this state today.
        """
        employee, _dept = self._branch_employee(wage=0.0)
        day = date(2026, 3, 8)
        self._roster(employee, day)
        attendance = self._attendance(employee, day, 9.0, 20.0)

        attendance._retail_calculate_overtime()

        self.assertEqual(attendance.retail_overtime_hours, 2.0)
        self.assertEqual(attendance.retail_overtime_amount, 0.0)
        self.assertTrue(attendance.retail_overtime_rate_unknown)
        self.assertEqual(attendance.retail_overtime_state, 'draft',
                         "The hours stand and are still approvable without a salary")

    # ------------------------------------------------------------------ entitlement

    def test_head_office_is_excluded_entirely(self):
        """Requirement 5, and the reason the exclusion is a policy field rather than a name check:
        Administration is not a branch, so it is not entitled, and nothing about the test knows
        what Administration is called."""
        head_office = self._department("Head Office")   # NOT under الفروع
        self._policy(head_office, shift_policy='fixed',
                     fixed_shift_type_id=self.env.ref(
                         'ar_attendance.shift_admin_9_5').id,
                     overtime_eligible=False)
        employee = self._employee("Office Worker", department_id=head_office.id)
        employee.sudo().write({'wage': 9000.0})

        day = date(2026, 3, 9)
        attendance = self._attendance(employee, day, 9.0, 22.0)

        attendance._retail_calculate_overtime()

        self.assertEqual(attendance.retail_overtime_state, 'not_eligible')
        self.assertEqual(attendance.retail_overtime_hours, 0.0)
        self.assertEqual(attendance.retail_overtime_amount, 0.0)

    def test_seeding_marks_branches_eligible_and_everything_else_not(self):
        branch = self._branch("Seeded Branch")
        office = self._department("Seeded Office")
        self.env['retail.biometric.device'].create({
            'name': "Office Terminal",
            'serial_number': 'SNSEED0001',
            'department_id': office.id,
        })

        self.env['retail.branch.policy']._seed_default_policies()

        branch_policy = self.env['retail.branch.policy'].search(
            [('department_id', '=', branch.id)])
        office_policy = self.env['retail.branch.policy'].search(
            [('department_id', '=', office.id)])
        self.assertTrue(branch_policy.overtime_eligible)
        self.assertFalse(office_policy.overtime_eligible)

    def test_a_branch_manager_earns_nothing_without_an_exception(self):
        employee, department = self._branch_employee()
        department.manager_id = employee
        employee.invalidate_recordset()
        self.assertTrue(employee.retail_manages_a_branch)

        day = date(2026, 3, 10)
        self._roster(employee, day)
        attendance = self._attendance(employee, day, 9.0, 22.0)

        attendance._retail_calculate_overtime()

        self.assertEqual(attendance.retail_overtime_state, 'not_eligible')
        self.assertEqual(attendance.retail_overtime_hours, 0.0)

    def test_an_ordinary_branch_employee_is_entitled(self):
        employee, department = self._branch_employee()
        manager = self._employee("The Manager", department_id=department.id)
        department.manager_id = manager
        employee.invalidate_recordset()

        self.assertFalse(employee.retail_manages_a_branch)
        day = date(2026, 3, 11)
        self._roster(employee, day)
        attendance = self._attendance(employee, day, 9.0, 20.0)
        attendance._retail_calculate_overtime()
        self.assertEqual(attendance.retail_overtime_state, 'draft')

    def test_a_sub_department_supervisor_is_not_a_branch_manager(self):
        """Splitting a branch into sections must not accidentally disqualify the section heads."""
        _employee, branch = self._branch_employee()
        section = self._department("Cashiers", parent_id=branch.id)
        supervisor = self._employee("Section Head", department_id=section.id)
        section.manager_id = supervisor
        supervisor.invalidate_recordset()

        self.assertFalse(supervisor.retail_manages_a_branch)

    # ------------------------------------------------------------------ the manager exception

    def test_an_approved_exception_pays_a_branch_manager_and_recalculates_by_itself(self):
        employee, department = self._branch_employee()
        department.manager_id = employee
        employee.invalidate_recordset()

        day = date(2026, 3, 12)
        self._roster(employee, day)
        attendance = self._attendance(employee, day, 9.0, 21.0)
        attendance._retail_calculate_overtime()
        self.assertEqual(attendance.retail_overtime_state, 'not_eligible')

        exception = self.env['retail.overtime.exception'].create({
            'employee_id': employee.id,
            'date_from': day,
            'date_to': day,
            'reason_type': 'inventory',
            'reason': "Branch stocktake, three extra hours agreed.",
        })
        # Still nothing: raising the request is not the permission.
        attendance._retail_calculate_overtime(force=True)
        self.assertEqual(attendance.retail_overtime_state, 'not_eligible')

        operations = self._user_in('ar_hr.group_ceo', 'ops.manager')
        exception.with_user(operations).action_approve()

        attendance.invalidate_recordset()
        self.assertEqual(attendance.retail_overtime_state, 'draft',
                         "Approving the exception must recalculate the period by itself")
        self.assertEqual(attendance.retail_overtime_hours, 3.0)
        self.assertEqual(attendance.retail_overtime_exception_id, exception)

    # ------------------------------------------------------------------ the "waiting for me" filter

    def test_waiting_for_me_finds_what_waits_and_its_negation_the_rest(self):
        """Odoo 19 passes ('f', '=', True) on as ('f', 'in', {True}), and the search read any
        'in' as a negation: the operations manager's filter listed what was NOT waiting on him."""
        waiting, operations = self._approved(date(2026, 3, 29))
        waiting.sudo().retail_overtime_state = 'proposed'
        other, _ops = self._approved(date(2026, 3, 30))
        Attendance = self.env['hr.attendance'].with_user(operations)
        mine = [('id', 'in', (waiting | other).ids)]

        self.assertEqual(Attendance.search(mine + [('retail_overtime_waiting_me', '=', True)]),
                         waiting)
        self.assertEqual(Attendance.search(mine + [('retail_overtime_waiting_me', '!=', True)]),
                         other)
        self.assertEqual(Attendance.search(mine + [('retail_overtime_waiting_me', '=', False)]),
                         other)

    # ------------------------------------------------------------------ who sees the money

    def test_outside_hr_and_management_nobody_reads_the_money(self):
        """House rule 10. The rate times the paid hours times the days is the wage, and the
        explanation quotes the rate."""
        record, _operations = self._approved(date(2026, 3, 28))
        record.sudo().retail_overtime_state = 'draft'
        leader = self._user_in('ar_hr.group_team_leader', 'ot.money.leader')
        Attendance = self.env['hr.attendance'].with_user(leader)
        for name in ('retail_overtime_rate', 'retail_overtime_amount',
                     'retail_overtime_base_hours', 'retail_overtime_multiplier',
                     'retail_overtime_explanation', 'retail_overtime_reason'):
            with self.subTest(field=name):
                self.assertFalse(Attendance._has_field_access(Attendance._fields[name], 'read'))

    # ------------------------------------------------------------------ decided figures stay put

    def _paid(self):
        """Mark every attendance as paid on a confirmed payslip -- ar_payroll's answer to the
        hook, which this module cannot ask for itself."""
        from unittest.mock import patch
        cls = type(self.env['hr.attendance'])
        patcher = patch.object(cls, '_retail_overtime_restamp_excluded', lambda self: self)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_pairing_again_refuses_to_delete_approved_overtime(self):
        record, operations = self._approved(date(2026, 3, 25))
        device = self._device(department=record.employee_id.department_id,
                              serial_number='OTPAIRAGAIN1')
        self._enrol(device, 'OT1', record.employee_id)
        scan = self._punch(device, 'OT1', when='2026-03-25 07:00:00')
        scan.sudo().write({'attendance_id': record.id, 'state': 'processed'})

        with self.assertRaises(UserError):
            scan.action_rebuild_attendances()

        self.assertTrue(record.exists())
        self.assertEqual(record.retail_overtime_decided_by, operations)

    def test_overtime_paid_on_a_confirmed_payslip_is_not_sent_back(self):
        record, operations = self._approved(date(2026, 3, 26))
        self._paid()

        with self.assertRaises(UserError):
            record.with_user(operations).action_overtime_reset_to_draft()
        self.assertEqual(record.retail_overtime_state, 'approved')

    def test_an_exception_decision_leaves_paid_overtime_alone(self):
        employee, department = self._branch_employee()
        department.manager_id = employee
        employee.invalidate_recordset()
        day = date(2026, 3, 27)
        self._roster(employee, day)
        record = self._attendance(employee, day, 9.0, 21.0)
        record.sudo().write({'retail_overtime_state': 'approved',
                             'retail_overtime_hours': 3.0, 'retail_overtime_amount': 150.0})
        exception = self.env['retail.overtime.exception'].create({
            'employee_id': employee.id, 'date_from': day, 'date_to': day,
            'reason_type': 'inventory', 'reason': "Stocktake"})
        self._paid()

        exception.with_user(self._user_in('ar_hr.group_ceo', 'ot.paid.ops')) \
            .action_refuse()

        self.assertEqual((record.retail_overtime_state, record.retail_overtime_amount),
                         ('approved', 150.0), "a refusal recalculated money already paid")

    def test_only_the_operations_manager_can_approve_an_exception(self):
        """The second approval level is the whole point of the record. HR must not be able to
        collapse it back into one."""
        employee, department = self._branch_employee()
        department.manager_id = employee
        exception = self.env['retail.overtime.exception'].create({
            'employee_id': employee.id,
            'date_from': date(2026, 3, 13),
            'date_to': date(2026, 3, 13),
            'reason': "Stocktake",
        })

        hr_manager = self._user_in('hr.group_hr_manager', 'hr.manager.ot')
        with self.assertRaises(UserError):
            exception.with_user(hr_manager).action_approve()

    def test_two_live_exceptions_cannot_overlap(self):
        employee, _dept = self._branch_employee()
        self.env['retail.overtime.exception'].create({
            'employee_id': employee.id,
            'date_from': date(2026, 3, 1), 'date_to': date(2026, 3, 10),
            'reason': "Stocktake",
        })
        with self.assertRaises(ValidationError):
            self.env['retail.overtime.exception'].create({
                'employee_id': employee.id,
                'date_from': date(2026, 3, 5), 'date_to': date(2026, 3, 15),
                'reason': "Another stocktake",
            })

    # ------------------------------------------------------------------ approval

    def test_hr_lowers_the_hours_with_a_reason_before_the_general_manager_approves(self):
        """Never above the fingerprint, and a recalculation keeps the change."""
        employee, _department = self._branch_employee()
        user = self._user_in('hr.group_hr_user', 'adjust.ot')

        day = date(2026, 3, 14)
        self._roster(employee, day)
        record = self._attendance(employee, day, 9.0, 20.0)
        record._retail_calculate_overtime()
        calculated = record.retail_overtime_calculated_hours
        self.assertGreater(calculated, 1.0)

        with self.assertRaises(UserError):
            record.with_user(user)._retail_overtime_adjust(calculated + 1, "More")
        with self.assertRaises(UserError):
            record.with_user(user)._retail_overtime_adjust(1.0, "")
        record.with_user(user)._retail_overtime_adjust(1.0, "Only one hour was asked for")
        self.assertEqual(record.retail_overtime_hours, 1.0)
        self.assertAlmostEqual(record.retail_overtime_amount,
                               record.retail_overtime_rate, places=2)

        record._retail_calculate_overtime()
        self.assertEqual(record.retail_overtime_hours, 1.0, "a recalculation keeps it")
        self.assertEqual(record.retail_overtime_calculated_hours, calculated)

        # The General Manager may lower them himself before approving.
        operations = self._user_in('ar_hr.group_ceo', 'confirm.ot')
        record.with_user(operations).action_overtime_adjust()
        record.with_user(operations)._retail_overtime_adjust(0.5, "Half was needed")
        record.with_user(operations).action_overtime_approve()
        self.assertEqual(record.retail_overtime_state, 'approved')
        self.assertEqual(record.retail_overtime_hours, 0.5)
        with self.assertRaises(UserError):
            record.with_user(operations)._retail_overtime_adjust(0.25, "After the fact")

    def test_the_general_manager_decides_straight_from_the_calculation(self):
        """Nobody puts the hours forward first."""
        employee, _department = self._branch_employee()
        operations = self._user_in('ar_hr.group_ceo', 'direct.ot')
        records = self.env['hr.attendance']
        for day in (date(2026, 3, 14), date(2026, 3, 15)):
            self._roster(employee, day)
            record = self._attendance(employee, day, 9.0, 20.0)
            record._retail_calculate_overtime()
            records |= record
        approved, refused = records
        self.assertEqual(approved.retail_overtime_state, 'draft')

        approved.with_user(operations).action_overtime_approve()
        self.assertEqual(approved.retail_overtime_state, 'approved')
        self.assertEqual(approved.retail_overtime_decided_by, operations)
        self.assertFalse(approved.retail_overtime_proposed_by)

        self.env['retail.overtime.refusal.wizard'].with_user(operations).create({
            'attendance_ids': [(6, 0, refused.ids)], 'reason': "Not asked for",
        }).action_refuse()
        self.assertEqual(refused.retail_overtime_state, 'refused')

        # Decided is decided: neither goes through a second time.
        with self.assertRaises(UserError):
            approved.with_user(operations).action_overtime_approve()

    def test_hr_cannot_decide_overtime_at_all(self):
        """Whether a branch needed those hours is the General Manager's to say, and holding every
        HR right does not make it HR's."""
        employee, _department = self._branch_employee()
        # Somebody does hold the deciding role, so what HR meets is a refusal about authority
        # rather than the different message about an unfilled post.
        self._user_in('ar_hr.group_ceo', 'ops.exists.ot')

        day = date(2026, 3, 14)
        self._roster(employee, day)
        record = self._attendance(employee, day, 9.0, 20.0)
        record._retail_calculate_overtime()

        hr_manager = self._user_in('hr.group_hr_manager', 'hr.nodecide.ot')
        for method in ('action_overtime_approve', 'action_overtime_refuse',
                       'action_overtime_reset_to_draft'):
            with self.assertRaises(UserError) as caught:
                getattr(record.with_user(hr_manager), method)()
            self.assertIn("General Manager", str(caught.exception))
        self.assertEqual(record.retail_overtime_state, 'draft',
                         "HR must not be able to move overtime at all")

    def test_an_unfilled_operations_role_says_so_rather_than_blaming_the_user(self):
        """An empty post and an unauthorised user are different problems with different fixes.

        Telling somebody "you are not allowed" when they are waiting on an appointment nobody has
        made explains nothing about why the request is stuck, and sends them looking for a
        permission rather than for a person.
        """
        group = self.env.ref('ar_hr.group_ceo')
        placeholders = self.env.ref('base.user_admin') | self.env.ref('base.user_root')
        real_members = self.env['res.users'].sudo().search([
            ('group_ids', 'in', group.ids), ('id', 'not in', placeholders.ids),
        ])
        real_members.write({'group_ids': [(3, group.id)]})

        Attendance = self.env['hr.attendance']
        self.assertFalse(
            Attendance._retail_decider_role_is_filled(),
            "admin and __system__ belong to everything, so they cannot count as an appointment",
        )

        employee, _department = self._branch_employee()
        officer = self._user_in('hr.group_hr_user', 'waiting.hr.ot')

        day = date(2026, 3, 14)
        self._roster(employee, day)
        record = self._attendance(employee, day, 9.0, 20.0)
        record._retail_calculate_overtime()

        with self.assertRaises(UserError) as caught:
            record.with_user(officer).action_overtime_approve()
        self.assertIn("Nobody has been appointed", str(caught.exception))
        self.assertEqual(record.retail_overtime_state, 'draft',
                         "the hours wait for the appointment; they are not lost by it")

        # And an appointment is all it takes to unblock them.
        decider = self._user_in('ar_hr.group_ceo', 'late.ops.ot')
        self.assertTrue(Attendance._retail_decider_role_is_filled())
        record.with_user(decider).action_overtime_approve()
        self.assertEqual(record.retail_overtime_state, 'approved')

    def test_reopening_clears_who_put_a_rest_day_forward(self):
        """HR names a weekly rest worked; reopening it clears that name, so the next decision
        does not rest on it."""
        employee, _dept = self._branch_employee()
        day = date(2026, 3, 14)
        self._roster(employee, day)
        record = self._attendance(employee, day, 9.0, 20.0)
        record._retail_calculate_overtime()
        officer = self._user_in('hr.group_hr_user', 'reset.proposer.ot')
        record.with_user(officer)._retail_overtime_rest_day_request("His rest, and he worked")
        self.assertEqual(record.retail_overtime_proposed_by, officer)
        decider = self._user_in('ar_hr.group_ceo', 'reset.ops.ot')
        record.with_user(decider).action_overtime_reset_to_draft()

        self.assertEqual(record.retail_overtime_state, 'draft')
        self.assertFalse(record.retail_overtime_proposed_by)

    def test_a_refusal_keeps_the_hours_and_records_the_reason(self):
        employee, _dept = self._branch_employee()
        day = date(2026, 3, 15)
        self._roster(employee, day)
        attendance = self._attendance(employee, day, 9.0, 20.0)
        attendance._retail_calculate_overtime()
        proposer = self._user_in('hr.group_hr_user', 'refuse.prop.ot')
        attendance.sudo().write({'retail_overtime_state': 'proposed',
                                 'retail_overtime_proposed_by': proposer.id})

        wizard = self.env['retail.overtime.refusal.wizard'].create({
            'attendance_ids': [(6, 0, attendance.ids)],
            'reason': "Not agreed in advance.",
        })
        wizard.with_user(self._user_in('ar_hr.group_ceo', 'refuse.ops.ot')).action_refuse()

        attendance.invalidate_recordset()
        self.assertEqual(attendance.retail_overtime_state, 'refused')
        self.assertEqual(attendance.retail_overtime_hours, 2.0,
                         "A refused figure that has been wiped cannot be queried")
        self.assertIn("Not agreed", attendance.retail_overtime_refusal_reason)

    def test_the_cron_never_rewrites_a_decided_figure(self):
        """These numbers go into pay. A rule change six weeks later must not silently redo them."""
        employee, _dept = self._branch_employee()
        day = date(2026, 3, 16)
        self._roster(employee, day)
        attendance = self._attendance(employee, day, 9.0, 20.0)
        attendance._retail_calculate_overtime()
        attendance.sudo().write({'retail_overtime_state': 'approved'})

        # Change the answer underneath it, then re-run the way the cron would.
        attendance.sudo().write({'retail_overtime_hours': 99.0})
        self.env['hr.attendance']._cron_calculate_overtime(employee_ids=employee.ids)

        self.assertEqual(attendance.retail_overtime_hours, 99.0,
                         "An approved record must survive the cron untouched")

        # ... and reopening it deliberately does let the figure be rebuilt.
        operations = self._user_in('ar_hr.group_ceo', 'reopener.ot')
        attendance.with_user(operations).action_overtime_reset_to_draft()
        attendance._retail_calculate_overtime()
        self.assertEqual(attendance.retail_overtime_hours, 2.0)

    # ------------------------------------------------------------------ shape of the day

    def test_a_split_shift_is_counted_once_on_the_last_check_out(self):
        """Two attendance records, one shift end. Measuring both against it would pay the morning
        half for the afternoon."""
        employee, _dept = self._branch_employee()
        day = date(2026, 3, 17)
        self._roster(employee, day)
        morning = self._attendance(employee, day, 9.0, 13.0)
        evening = self._attendance(employee, day, 14.0, 20.0)

        (morning | evening)._retail_calculate_overtime()

        self.assertEqual(morning.retail_overtime_hours, 0.0)
        self.assertEqual(morning.retail_overtime_state, 'none')
        self.assertEqual(evening.retail_overtime_hours, 2.0)

    def test_a_split_day_is_counted_once_after_its_first_part_was_decided(self):
        """The cron reads only undecided records, so a second part arriving after the first was
        approved was measured from the shift end again and paid its hours a second time
: 2 approved + 5 = 7 for a day that is 5 past the shift end."""
        employee, _dept = self._branch_employee()
        day = date(2026, 3, 23)
        self._roster(employee, day)
        first = self._attendance(employee, day, 9.0, 20.0)
        first._retail_calculate_overtime()
        self.assertEqual(first.retail_overtime_hours, 2.0)
        first.sudo().write({'retail_overtime_state': 'approved'})

        second = self._attendance(employee, day, 21.0, 23.0)
        self.env['hr.attendance']._cron_calculate_overtime(employee_ids=employee.ids)

        self.assertEqual(second.retail_overtime_hours, 3.0)
        self.assertEqual(first.retail_overtime_hours + second.retail_overtime_hours, 5.0)

    def test_overtime_in_a_closed_month_is_not_decided(self):
        """The close stops the cron; the buttons went on deciding and changing the hours."""
        employee, dept = self._branch_employee()
        day = date(2026, 3, 24)
        self._roster(employee, day)
        attendance = self._attendance(employee, day, 9.0, 20.0)
        attendance._retail_calculate_overtime()
        self.assertEqual(attendance.retail_overtime_state, 'draft')
        close = self.env['retail.attendance.month.close'].create({
            'date_from': '2026-03-01', 'date_to': '2026-03-31', 'department_id': dept.id})
        # A month no longer closes over undecided overtime, so this is a leftover from before that
        # rule: put aside while the month closes, back afterwards.
        attendance.sudo().retail_overtime_state = 'none'
        close.with_user(self._user_in('ar_hr.group_ceo', 'closed.ceo.ot')).action_close()
        attendance.sudo().retail_overtime_state = 'draft'
        self.assertEqual(close.state, 'closed')
        self.assertTrue(attendance.retail_overtime_month_closed)

        operations = self._user_in('ar_hr.group_ceo', 'closed.ops.ot')
        with self.assertRaises(UserError):
            attendance.with_user(operations).action_overtime_approve()
        with self.assertRaises(UserError):
            attendance.with_user(operations)._retail_overtime_adjust(1.0, "Less")
        with self.assertRaises(UserError):
            self.env['retail.overtime.refusal.wizard'].with_user(operations).create({
                'attendance_ids': [(6, 0, attendance.ids)], 'reason': "No",
            }).action_refuse()
        self.assertEqual(attendance.retail_overtime_state, 'draft')
        self.assertEqual(attendance.retail_overtime_hours, 2.0)

    def test_an_evening_shift_that_crosses_midnight_measures_from_its_own_end(self):
        """16:00-01:00. Overtime past 01:00 lands on the next calendar date and still belongs to
        this shift day -- the same thing the pairing rule had to learn three times."""
        employee, _dept = self._branch_employee()
        evening_shift = self.env.ref('ar_attendance.shift_evening_4_1')
        day = date(2026, 3, 18)
        self._roster(employee, day, shift=evening_shift)
        attendance = self._attendance(employee, day, 16.0, (3.0, 1))  # 03:00 the next day

        attendance._retail_calculate_overtime()

        self.assertEqual(attendance.retail_overtime_hours, 2.0)

    def test_a_branch_day_with_no_shift_counts_the_time_over_nine_hours(self):
        """a branch day nobody rostered is measured against the full day, and
        what is over it is overtime waiting for approval, like any other."""
        employee, _dept = self._branch_employee()
        day = date(2026, 3, 19)   # deliberately not rostered
        attendance = self._attendance(employee, day, 9.0, 22.0)   # 13 hours present

        attendance._retail_calculate_overtime()

        self.assertEqual(attendance.retail_overtime_minutes, 240)
        self.assertEqual(attendance.retail_overtime_hours, 4.0)
        self.assertEqual(attendance.retail_overtime_state, 'draft')
        self.assertIn("no shift", attendance.with_context(
            lang='en_US').retail_overtime_explanation.lower())

    def test_an_accountant_with_no_shift_counts_the_time_over_eight_hours(self):
        employee, _dept = self._branch_employee()
        employee.job_id = self.env['hr.job'].create({
            'name': "Branch Accountant", 'retail_full_day_hours': 8.0})
        day = date(2026, 3, 20)
        attendance = self._attendance(employee, day, 9.0, 19.0)   # 10 hours present

        attendance._retail_calculate_overtime()

        self.assertEqual(attendance.retail_overtime_minutes, 120)
        self.assertEqual(attendance.retail_overtime_hours, 2.0)

    def test_a_no_shift_day_under_a_whole_period_over_carries_none(self):
        employee, _dept = self._branch_employee()
        day = date(2026, 3, 21)
        attendance = self._attendance(employee, day, 9.0, 18.0 + 50 / 60)   # 9:50 present

        attendance._retail_calculate_overtime()

        self.assertEqual(attendance.retail_overtime_minutes, 50)
        self.assertEqual(attendance.retail_overtime_hours, 0.0)
        self.assertEqual(attendance.retail_overtime_state, 'none')

    def test_a_short_no_shift_day_carries_no_overtime(self):
        employee, _dept = self._branch_employee()
        day = date(2026, 3, 22)
        attendance = self._attendance(employee, day, 9.0, 16.0)   # 7 hours present

        attendance._retail_calculate_overtime()

        self.assertEqual(attendance.retail_overtime_minutes, 0)
        self.assertEqual(attendance.retail_overtime_state, 'none')

    def test_leaving_early_never_produces_negative_overtime(self):
        employee, _dept = self._branch_employee()
        day = date(2026, 3, 20)
        self._roster(employee, day)
        attendance = self._attendance(employee, day, 9.0, 16.0)

        attendance._retail_calculate_overtime()

        self.assertEqual(attendance.retail_overtime_minutes, 0)
        self.assertEqual(attendance.retail_overtime_hours, 0.0)

    # ------------------------------------------------------------------ configuration

    def test_the_block_size_and_the_divisor_are_settings_not_constants(self):
        employee, department = self._branch_employee(wage=6000.0)
        policy = self.env['retail.branch.policy']._for_department(department)
        policy.write({'overtime_increment_minutes': 30, 'overtime_days_per_month': 26})

        day = date(2026, 3, 21)
        self._roster(employee, day)
        attendance = self._attendance(employee, day, 9.0, 18.0 + 50 / 60)

        attendance._retail_calculate_overtime()

        self.assertEqual(attendance.retail_overtime_hours, 0.5,
                         "50 minutes is one 30-minute block")
        self.assertAlmostEqual(attendance.retail_overtime_rate, round(6000 / 26 / 9, 4),
                               places=4)

    def test_approval_can_be_switched_off_per_branch(self):
        employee, department = self._branch_employee()
        policy = self.env['retail.branch.policy']._for_department(department)
        policy.overtime_needs_manager_approval = False

        day = date(2026, 3, 22)
        self._roster(employee, day)
        attendance = self._attendance(employee, day, 9.0, 20.0)
        attendance._retail_calculate_overtime()

        self.assertEqual(attendance.retail_overtime_state, 'approved')

    def test_a_zero_divisor_is_refused_rather_than_reaching_a_payslip(self):
        _employee, department = self._branch_employee()
        policy = self.env['retail.branch.policy']._for_department(department)
        with self.assertRaises(ValidationError):
            policy.overtime_days_per_month = 0
        with self.assertRaises(ValidationError):
            policy.overtime_increment_minutes = 0

    def test_only_one_class_can_be_the_default(self):
        with self.assertRaises(ValidationError):
            self.env['retail.overtime.class'].create({
                'name': "Second default", 'code': 'SECOND',
                'base_shift_hours': 7.0, 'is_default': True,
            })

    def test_a_job_position_cannot_sit_in_two_classes(self):
        job = self.env['hr.job'].create({'name': "Duplicated Position"})
        self.accountant_class.job_ids = [(4, job.id)]
        third = self.env['retail.overtime.class'].create({
            'name': "Third", 'code': 'THIRD', 'base_shift_hours': 10.0,
        })
        with self.assertRaises(ValidationError):
            third.job_ids = [(4, job.id)]

    def test_paid_hours_per_day_cannot_be_zero(self):
        with self.assertRaises(ValidationError):
            self.env['retail.overtime.class'].create({
                'name': "Free labour", 'code': 'FREE', 'base_shift_hours': 0.0,
            })

    # ------------------------------------------------------------------ the missing job position

    def test_an_employee_with_no_job_position_is_flagged_and_findable(self):
        """Every employee in the live database is in this state right now.

        The default class gives them nine paid hours, which is right for most people and silently
        wrong for an accountant -- so the fallback has to be visible rather than merely correct on
        average. Being searchable is half the point: a flag nobody can list is not a reminder.
        """
        employee, _dept = self._branch_employee()
        self.assertFalse(employee.job_id)
        self.assertTrue(employee.retail_overtime_job_unset)
        self.assertEqual(employee.retail_overtime_class_id, self.default_class)

        Employee = self.env['hr.employee']
        self.assertIn(employee, Employee.search(
            [('retail_overtime_job_unset', '=', True)]))
        self.assertNotIn(employee, Employee.search(
            [('retail_overtime_job_unset', '=', False)]))

        job = self.env['hr.job'].create({'name': "A Real Position"})
        employee.sudo().write({'job_id': job.id})
        employee.invalidate_recordset()
        self.assertFalse(employee.retail_overtime_job_unset)
        self.assertNotIn(employee, Employee.search(
            [('retail_overtime_job_unset', '=', True)]))

    def test_the_warning_is_stamped_on_the_overtime_record_and_said_out_loud(self):
        employee, _dept = self._branch_employee()
        day = date(2026, 3, 23)
        self._roster(employee, day)
        attendance = self._attendance(employee, day, 9.0, 20.0)

        attendance._retail_calculate_overtime()

        self.assertTrue(attendance.retail_overtime_job_unset)
        self.assertIn("no job position", attendance.retail_overtime_explanation)
        self.assertIn("accountant", attendance.retail_overtime_explanation)

        job = self.env['hr.job'].create({'name': "Now Known"})
        employee.sudo().write({'job_id': job.id})
        employee.invalidate_recordset()
        attendance._retail_calculate_overtime()
        self.assertFalse(attendance.retail_overtime_job_unset)
        self.assertNotIn("no job position", attendance.retail_overtime_explanation)

    def test_head_office_records_carry_no_overtime_figure_at_all(self):
        """Requirement 6 in miniature: the exclusion must leave nothing behind that could be
        mistaken for a real number by whatever reads these next."""
        head_office = self._department("Excluded Office")
        self._policy(head_office, overtime_eligible=False)
        employee = self._employee("Excluded Worker", department_id=head_office.id)
        employee.sudo().write({'wage': 12000.0})

        day = date(2026, 3, 24)
        attendance = self._attendance(employee, day, 9.0, 23.0)
        attendance._retail_calculate_overtime()

        self.assertEqual(attendance.retail_overtime_state, 'not_eligible')
        for field in ('retail_overtime_minutes', 'retail_overtime_hours',
                      'retail_overtime_rate', 'retail_overtime_amount',
                      'retail_overtime_base_hours'):
            self.assertFalse(attendance[field], "%s should be empty" % field)
        self.assertFalse(attendance.retail_overtime_class_id)

    # ------------------------------------------------------------------ the multiplier An hour and
    # a half: one ordinary hour was decided and reversed the same day, because Labour Law 14/2025
    # Art. 121 puts the daytime floor at +35%. The setting can still move it, and a move must reach
    # unpaid overtime without undoing a single approval, in either direction.

    def _live_day(self, offset):
        """A day inside the window the hourly jobs keep live, whatever today is."""
        return self.env['retail.attendance.day']._retail_live_floor() + timedelta(
            days=offset)

    def _approved(self, day, wage=9000.0, multiplier=None):
        """Approved overtime for the 09:00-18:00 shift worked to 20:00: two hours. Calculated by
        the engine at the current setting, or stamped by hand at `multiplier` -- 0.0 for a
        record from before the multiplier was recorded at all."""
        employee, _dept = self._branch_employee(wage=wage)
        self._roster(employee, day)
        record = self._attendance(employee, day, 9.0, 20.0)
        record._retail_calculate_overtime()
        operations = self._user_in('ar_hr.group_ceo',
                                   'restamp.ops.%s' % record.id)
        values = {'retail_overtime_state': 'approved',
                  'retail_overtime_decided_by': operations.id}
        if multiplier is not None:
            rate = round(wage / 30 / 9 * (multiplier or 1.0), 4)
            values.update(retail_overtime_rate=rate, retail_overtime_multiplier=multiplier,
                          retail_overtime_amount=record.retail_overtime_hours * rate)
        record.sudo().write(values)
        return record, operations

    def _set_multiplier(self, value):
        self.env['ir.config_parameter'].sudo().set_param(
            'ar_attendance.overtime_multiplier', value)

    def test_an_overtime_hour_is_paid_as_an_ordinary_hour(self):
        """Pinned as the rule, not as the constant -- a test that compared the rate with
        OVERTIME_MULTIPLIER_DEFAULT would pass whatever the default said. Hour for hour."""
        employee, _dept = self._branch_employee(wage=9000.0)
        day = date(2026, 3, 21)
        self._roster(employee, day)
        record = self._attendance(employee, day, 9.0, 20.0)

        record._retail_calculate_overtime()

        self.assertAlmostEqual(record.retail_overtime_rate, round(9000 / 30 / 9, 4),
                               places=4)
        self.assertEqual(record.retail_overtime_multiplier, 1.0)
        # An ordinary hour is the rule, so the reason does not say it: one line, the hours.
        self.assertIn("whole hour(s) count", record.retail_overtime_reason)
        self.assertNotIn("ordinary hour", record.retail_overtime_reason)

    # The re-stamp tests below are about a change of the setting, not about its value: each sets
    # an hour and a half itself, so the default moving does not change what they prove.

    def test_a_change_of_the_setting_moves_unpaid_overtime_and_keeps_every_approval(self):
        """1.5 to 1 and back to 1.5, straight from the setting. Recalculating would have reset who
        decided and skipped approved records altogether; the re-stamp changes the money only."""
        self._set_multiplier('1.5')
        record, operations = self._approved(self._live_day(3))
        hours = record.retail_overtime_hours
        base = round(9000 / 30 / 9, 4)

        self._set_multiplier('1.0')
        self.assertAlmostEqual(record.retail_overtime_rate, base, places=4)
        self.assertAlmostEqual(record.retail_overtime_amount, hours * base, places=2)
        self.assertEqual(record.retail_overtime_multiplier, 1.0)
        self.assertNotIn("ordinary hour", record.retail_overtime_reason)

        self._set_multiplier('1.5')
        self.assertAlmostEqual(record.retail_overtime_rate, round(9000 / 30 / 9 * 1.5, 4),
                               places=4, msg="the round trip drifted off the rate it started at")
        self.assertEqual(record.retail_overtime_multiplier, 1.5)
        self.assertEqual(record.retail_overtime_state, 'approved', "the approval was undone")
        self.assertEqual(record.retail_overtime_decided_by, operations,
                         "who approved it was wiped")
        self.assertEqual(record.retail_overtime_hours, hours, "the hours moved")
        self.assertEqual(len(record.retail_overtime_restamps), 2)
        # Kept as facts, never said.
        self.assertNotIn("re-stamped", record.retail_overtime_reason)
        self.assertIn("1.5 ordinary hours", record.retail_overtime_reason)

    def test_a_record_from_before_the_stamp_is_recognised_and_moved(self):
        """Overtime approved at one ordinary hour before the multiplier was recorded: its rate
        is recognised from today's salary, and it follows the hour and a half."""
        record, operations = self._approved(self._live_day(4), multiplier=0.0)
        self._set_multiplier('1.5')

        self.env['hr.attendance']._retail_restamp_overtime_multiplier()

        self.assertAlmostEqual(record.retail_overtime_rate, round(9000 / 30 / 9 * 1.5, 4),
                               places=4)
        self.assertEqual(record.retail_overtime_multiplier, 1.5)
        self.assertEqual(record.retail_overtime_decided_by, operations)

    def test_re_stamping_twice_changes_nothing_the_second_time(self):
        record, _operations = self._approved(self._live_day(5), multiplier=1.0)
        self._set_multiplier('1.5')
        self.env['hr.attendance']._retail_restamp_overtime_multiplier()
        rate, notes = record.retail_overtime_rate, record.retail_overtime_restamps

        self.env['hr.attendance']._retail_restamp_overtime_multiplier()

        self.assertEqual(record.retail_overtime_rate, rate)
        self.assertEqual(record.retail_overtime_restamps, notes,
                         "a second run recorded a second re-stamp")

    def test_a_rate_it_cannot_recognise_is_left_exactly_as_it_was(self):
        """The salary has moved since the stamp, so neither 1x nor 1.5x of today's base rate
        matches. Guessing would be worse than leaving it, so it is left and logged."""
        record, _operations = self._approved(self._live_day(6), multiplier=0.0)
        record.employee_id.sudo().write({'wage': 12000.0})
        record.employee_id.invalidate_recordset()
        rate = record.retail_overtime_rate

        self.env['hr.attendance']._retail_restamp_overtime_multiplier()

        self.assertEqual(record.retail_overtime_rate, rate)
        self.assertFalse(record.retail_overtime_multiplier)

    def test_refused_overtime_is_not_touched(self):
        record, _operations = self._approved(self._live_day(7), multiplier=1.0)
        record.sudo().retail_overtime_state = 'refused'
        rate = record.retail_overtime_rate

        self.env['hr.attendance']._retail_restamp_overtime_multiplier()

        self.assertEqual(record.retail_overtime_rate, rate)

    def test_months_before_the_live_window_are_never_re_stamped(self):
        """Before go-live overtime was paid outside this system, and the live window is the
        previous financial month and the current one: an older figure is history."""
        record, _operations = self._approved(self._live_day(-3), multiplier=1.0)
        rate = record.retail_overtime_rate

        self.env['hr.attendance']._retail_restamp_overtime_multiplier()

        self.assertEqual(record.retail_overtime_rate, rate)
        self.assertEqual(record.retail_overtime_multiplier, 1.0)

    def test_the_reason_quotes_the_multiplier_the_record_was_stamped_with(self):
        """A refused record keeps its stamp when the setting moves, and its reason must keep
        explaining the rate it actually carries, not today's rule."""
        self._set_multiplier('1.5')
        record, _operations = self._approved(self._live_day(8))
        record.sudo().retail_overtime_state = 'refused'

        self._set_multiplier('1.0')

        record.invalidate_recordset(['retail_overtime_reason'])
        self.assertIn("paid as 1.5 ordinary hours", record.retail_overtime_reason)

    def test_the_re_stamp_is_stored_as_facts_and_never_said(self):
        """The re-stamp runs from an upgrade or the hourly job, which have no language, so it is
        stored as facts. And the reason does not narrate it at all."""
        record, _operations = self._approved(self._live_day(9), multiplier=1.0)
        stored = record.retail_overtime_explanation
        self._set_multiplier('1.5')

        self.env['hr.attendance']._retail_restamp_overtime_multiplier()

        self.assertEqual(record.retail_overtime_explanation, stored,
                         "a sentence was baked into the stored explanation")
        [note] = record.retail_overtime_restamps
        self.assertEqual((note['old'], note['new']), (1.0, 1.5))
        self.env['res.lang']._activate_lang('ar_001')
        self.env['ir.module.module']._load_module_terms(['ar_attendance'], ['ar_001'])
        arabic = record.with_context(lang='ar_001').retail_overtime_reason
        self.assertNotIn("اتعدّل الأجر", arabic)
        self.assertNotIn("كانت", arabic)
        self.assertNotIn("re-stamped", arabic)

    def test_an_upgrade_queues_the_re_stamp_for_the_hourly_job(self):
        """While this module's data loads, payroll's exclusion of paid overtime is not loaded, so
        the upgrade queues the hourly job, which re-stamps first, instead of re-stamping then."""
        cron = self.env.ref('ar_attendance.ir_cron_calculate_overtime')
        self.env['ir.cron.trigger'].search([('cron_id', '=', cron.id)]).unlink()

        self.env['hr.attendance']._retail_queue_overtime_restamp()

        self.assertTrue(self.env['ir.cron.trigger'].search([('cron_id', '=', cron.id)]))

    def test_the_hourly_job_re_stamps_what_nothing_else_reached(self):
        record, _operations = self._approved(self._live_day(10), multiplier=1.0)
        self._set_multiplier('1.5')

        self.env['hr.attendance']._cron_calculate_overtime_live()

        self.assertEqual(record.retail_overtime_multiplier, 1.5)
