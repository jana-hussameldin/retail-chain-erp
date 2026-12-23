"""Decisions reached only through their own buttons, and leave that reaches the person who decides
it.

A user who may edit a record may write any field on it over RPC, whatever the form shows: HR could
pay unused leave in cash without the General Manager. And the stored leave approver kept whatever it
was computed from at install, so a branch manager's leave never reached the GM, and the GM's own
reached the watch-only CCO.
"""
from datetime import date, timedelta
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged
from odoo.tools.misc import file_open

from odoo.addons.ar_leave.models.retail_absence_review import RetailAbsenceReview

from .common import RetailLeaveCase


def _user(env, login, *groups):
    return env['res.users'].create({
        'name': login, 'login': login,
        'group_ids': [(6, 0, [env.ref('base.group_user').id]
                       + [env.ref(group).id for group in groups])]})


@tagged('post_install', '-at_install')
class TestAbsenceReviewGuard(RetailLeaveCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Guard Absence Branch", parent_id=root.id)
        self.employee = self._employee("Guard Absent Person", department_id=self.branch.id)
        self.employee.sudo().hire_date = date(2020, 1, 1)
        self.leader = _user(self.env, 'guard.absence.leader', 'ar_hr.group_team_leader')
        self.hr = _user(self.env, 'guard.absence.hr', 'hr.group_hr_user')
        self.Review = self.env['retail.absence.review']
        rejudge = patch.object(RetailAbsenceReview, '_rejudge', lambda self: None)
        rejudge.start()
        self.addCleanup(rejudge.stop)
        day = self.env['retail.attendance.day'].sudo().create({
            'employee_id': self.employee.id, 'date': date(2026, 9, 14),
            'state': 'absent', 'deduction_days': 1.5})
        self.Review._retail_sync(employee_ids=self.employee.ids)
        self.review = self.Review.search([('day_id', '=', day.id)])

    def test_nobody_outside_hr_writes_the_decision(self):
        as_leader = self.review.with_user(self.leader)
        for values in ({'state': 'approved', 'outcome': 'balance'}, {'outcome': 'balance'},
                       {'decided_by': self.leader.id}):
            with self.subTest(values=values), self.assertRaises(UserError):
                as_leader.write(values)
        self.assertEqual(self.review.state, 'submitted')
        self.assertFalse(self.review.outcome)

    def test_an_approved_review_cannot_be_moved_to_another_day(self):
        self.review.with_user(self.hr).write(
            {'classification': 'permission', 'reason': "Family matter"})
        self.review.with_user(self.hr).action_approve()
        late = self.env['retail.attendance.day'].sudo().create({
            'employee_id': self.employee.id, 'date': date(2026, 9, 16), 'state': 'deduction'})
        original = self.review.day_id
        with self.assertRaises(UserError):
            self.review.with_user(self.hr).write({'day_id': late.id})
        self.assertEqual(self.review.day_id, original)

    def test_hr_cannot_write_the_decision_either_only_press_it(self):
        with self.assertRaises(UserError):
            self.review.with_user(self.hr).write({'state': 'approved', 'outcome': 'balance'})

    def test_a_refusal_can_be_taken_back_to_waiting(self):
        as_hr = self.review.with_user(self.hr)
        as_hr.write({'classification': 'permission', 'reason': "Family matter",
                     'refusal_reason': "No proof"})
        as_hr.action_refuse()
        self.assertEqual((self.review.state, self.review.decided_by), ('refused', self.hr))
        as_hr.action_reset()
        self.assertEqual(self.review.state, 'submitted')

    def test_what_it_was_does_not_change_once_decided(self):
        """Review (H3): an unexcused day rewritten as 'with permission' after HR's
        approval counted as excused, broke the run of absences and silenced the warnings."""
        as_hr = self.review.with_user(self.hr)
        as_hr.write({'classification': 'unexcused'})
        as_hr.action_approve()
        for values in ({'classification': 'permission', 'reason': "Family matter"},
                       {'reason': "Family matter"},
                       {'notified_day_before': True}, {'errand_destination': "Bank"}):
            with self.subTest(values=values), self.assertRaises(UserError):
                as_hr.write(values)
        self.assertEqual(self.review.classification, 'unexcused')

    def test_hr_does_not_decide_its_own_absence(self):
        """Review (M2): head-office absences are HR's to classify and approve, and
        HR's own was one of them."""
        office = self._department("Guard Own Office")
        own = self._employee("Guard Own HR", department_id=office.id, user_id=self.hr.id)
        own.sudo().hire_date = date(2020, 1, 1)
        day = self.env['retail.attendance.day'].sudo().create({
            'employee_id': own.id, 'date': date(2026, 9, 15),
            'state': 'absent', 'deduction_days': 1.5})
        self.Review._retail_sync(employee_ids=own.ids)
        review = self.Review.search([('day_id', '=', day.id)])
        review.with_user(self.hr).write({'classification': 'permission', 'reason': "Ill"})
        with self.assertRaises(UserError):
            review.with_user(self.hr).action_approve()
        self.assertEqual(review.state, 'submitted')
        review.sudo().write({'refusal_reason': "No"})
        with self.assertRaises(UserError):
            review.with_user(self.hr).action_refuse()
        other = _user(self.env, 'guard.own.hr2', 'hr.group_hr_user')
        review.with_user(other).action_approve()
        self.assertEqual(review.state, 'approved')

    def test_a_watch_only_ceo_cannot_approve_a_head_office_errand(self):
        watch = self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False)
        if not watch:
            self.skipTest("retail_dashboard is not installed")
        office = self._department(
            "Guard Errand Office", parent_id=self.env.ref('hr.dep_administration').id)
        clerk = self._employee("Guard Errand Clerk", department_id=office.id)
        clerk.sudo().hire_date = date(2020, 1, 1)
        day = self.env['retail.attendance.day'].sudo().create({
            'employee_id': clerk.id, 'date': date(2026, 9, 15),
            'state': 'absent', 'deduction_days': 1.5})
        self.Review._retail_sync(employee_ids=clerk.ids)
        review = self.Review.search([('day_id', '=', day.id)])
        # One sent to the General Manager before HR approved errands itself.
        review.sudo().write({'classification': 'mission', 'reason': "Supplier",
                             'state': 'errand', 'errand_approver_role': 'ceo'})

        owner = _user(self.env, 'guard.errand.owner', 'ar_hr.group_ceo',
                      'retail_dashboard.group_watch_only')
        with self.assertRaises(UserError):
            review.with_user(owner).action_approve_errand()
        gm = _user(self.env, 'guard.errand.gm', 'ar_hr.group_ceo')
        review.with_user(gm).action_approve_errand()
        self.assertEqual(review.outcome, 'mission')


@tagged('post_install', '-at_install')
class TestLeaveCarryoverGuard(RetailLeaveCase):

    def setUp(self):
        super().setUp()
        self.employee = self._employee("Guard Carryover Person")
        self.employee.sudo().hire_date = date(2020, 3, 10)
        self.hr = _user(self.env, 'guard.carry.hr', 'hr.group_hr_user')
        self.hr_manager = _user(self.env, 'guard.carry.hrm', 'hr.group_hr_manager')
        self.gm = _user(self.env, 'guard.carry.gm', 'ar_hr.group_ceo')
        self.record = self.env['retail.leave.carryover'].sudo().create({
            'employee_id': self.employee.id, 'year_start': date(2025, 3, 10),
            'year_end': date(2026, 3, 9), 'next_year_start': date(2026, 3, 10), 'days': 5.0})

    def test_hr_cannot_write_cash_decided_without_the_gm(self):
        with self.assertRaises(UserError):
            self.record.with_user(self.hr).write({'decision': 'cash', 'state': 'decided'})
        with self.assertRaises(UserError):
            self.record.with_user(self.hr).write({'gm_state': 'approved'})
        self.assertEqual(self.record.state, 'pending')

    def test_an_hr_manager_cannot_create_one_already_decided(self):
        with self.assertRaises(UserError):
            self.env['retail.leave.carryover'].with_user(self.hr_manager).create({
                'employee_id': self.employee.id, 'year_start': date(2024, 3, 10),
                'year_end': date(2025, 3, 9), 'next_year_start': date(2025, 3, 10),
                'days': 30.0, 'decision': 'cash', 'state': 'decided'})

    def test_a_carry_decision_cannot_become_cash_afterwards(self):
        as_hr = self.record.with_user(self.hr)
        as_hr.write({'decision': 'carry'})
        as_hr.action_decide()
        self.assertEqual(self.record.state, 'decided')
        with self.assertRaises(UserError):
            as_hr.write({'decision': 'cash'})
        with self.assertRaises(UserError):
            as_hr.write({'days': 50.0})

    def test_the_days_the_gm_was_shown_are_the_days_he_approves(self):
        as_hr = self.record.with_user(self.hr)
        as_hr.write({'decision': 'cash'})
        as_hr.action_decide()
        self.assertEqual(self.record.gm_state, 'pending')
        self.assertEqual(self.record.state, 'pending')
        with self.assertRaises(UserError):
            as_hr.write({'days': 50.0})

        self.record.with_user(self.gm).action_retail_gm_approve()
        self.assertEqual(self.record.state, 'decided')
        self.assertEqual(self.record.days, 5.0)
        self.assertEqual(self.record.gm_state, 'approved')


@tagged('post_install', '-at_install')
class TestLeaveRoutingRefresh(RetailLeaveCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Reroute Branch", parent_id=root.id)
        self.office = self._department("Reroute Head Office")
        self.manager = self._employee("Reroute Manager", department_id=self.branch.id)
        self.manager_user = new_test_user(self.env, login='rc_reroute_bm',
                                          groups='ar_hr.group_team_leader')
        self.manager.user_id = self.manager_user
        self.branch.manager_id = self.manager
        gm_employee = self._employee("Reroute GM", department_id=self.office.id)
        gm_employee.user_id = new_test_user(self.env, login='rc_reroute_gm',
                                            groups='ar_hr.group_ceo')
        ops_employee = self._employee("Reroute Ops", department_id=self.office.id)
        ops_employee.user_id = new_test_user(self.env, login='rc_reroute_ops',
                                             groups='ar_hr.group_operations_manager')
        Users = self.env['res.users']
        self.gm_user = Users._retail_general_managers().sorted('id')[:1]
        self.ops_user = Users._retail_operations_managers().sorted('id')[:1]

    def test_a_stale_branch_manager_is_rerouted_to_the_gm_on_upgrade(self):
        above = self._employee("Reroute Above", department_id=self.office.id)
        above.user_id = new_test_user(self.env, login='rc_reroute_above', groups='base.group_user')
        # As routed: to whoever the branch manager reported to.
        self.manager.leave_manager_id = above.user_id
        self.assertEqual(self.manager.leave_manager_id, above.user_id)

        self.env['hr.employee']._retail_reroute_leave()

        self.assertEqual(self.manager.leave_manager_id,
                         self.gm_user._retail_own_employee().user_id)
        self.assertNotEqual(self.manager.leave_manager_id, above.user_id)

    def test_the_upgrade_runs_the_reroute_outside_noupdate(self):
        with file_open('ar_leave/data/retail_leave_routing.xml') as handle:
            content = handle.read()
        self.assertIn('_retail_reroute_leave', content)
        self.assertNotIn('noupdate="1"', content)


@tagged('post_install', '-at_install')
class TestLeaveSkipsWatchOnly(RetailLeaveCase):

    def setUp(self):
        super().setUp()
        self.watch = self.env.ref('retail_dashboard.group_watch_only',
                                  raise_if_not_found=False)
        if not self.watch:
            self.skipTest("retail_dashboard is not installed")
        office = self._department("Watch Head Office")
        self.owner = self._employee("Watch Owner", department_id=office.id)
        self.owner.user_id = _user(self.env, 'rc_watch_owner', 'ar_hr.group_ceo',
                                   'retail_dashboard.group_watch_only')
        self.cco = self._employee("Watch CCO", department_id=office.id, parent_id=self.owner.id)
        self.cco.user_id = _user(self.env, 'rc_watch_cco', 'ar_hr.group_ceo',
                                 'retail_dashboard.group_watch_only')
        self.gm = self._employee("Watch GM", department_id=office.id, parent_id=self.cco.id,
                                 hire_date=date.today() - timedelta(days=800))
        self.gm.user_id = _user(self.env, 'rc_watch_gm', 'ar_hr.group_ceo')
        self.hr_user = _user(self.env, 'rc_watch_hr', 'hr.group_hr_user')

    def test_the_gms_leave_goes_to_hr_not_the_cco(self):
        self.assertFalse(self.gm.leave_manager_id)
        self.assertTrue(self.gm._retail_leave_goes_to_hr())
        self.assertFalse(self.cco.leave_manager_id)
        self.assertTrue(self.cco._retail_leave_goes_to_hr())

    def test_the_cco_is_not_made_a_time_off_approver(self):
        self.env['hr.employee']._retail_reroute_leave()
        responsible = self.env.ref('hr_holidays.group_hr_holidays_responsible')
        self.assertNotIn(self.cco.user_id, responsible.user_ids)
        self.assertNotIn(self.owner.user_id, responsible.user_ids)

    def test_hr_has_the_gms_leave_and_the_cco_has_no_activity(self):
        start = date.today() + timedelta(days=14)
        start += timedelta(days=(0 - start.weekday()) % 7)
        leave = self.env['hr.leave'].with_user(self.gm.user_id).create({
            'employee_id': self.gm.id,
            'holiday_status_id': self.env.ref('ar_leave.leave_type_annual').id,
            'request_date_from': start, 'request_date_to': start})
        self.assertEqual(leave.state, 'confirm')

        self.assertNotIn(self.cco.user_id, leave.activity_ids.user_id)
        self.assertIn(self.hr_user, leave.activity_ids.user_id)
        tasks = self.env['retail.task.board'].with_user(self.hr_user)._retail_tasks()
        task = next(task for task in tasks if task and task['key'] == 'leave_hr')
        self.assertIn(leave, self.env['hr.leave'].search(task['domain']))
        self.assertTrue(leave.with_user(self.hr_user).can_validate)


@tagged('post_install', '-at_install')
class TestLeaveDeciderGuard(RetailLeaveCase):
    """Review (M1, M3): who decides a leave was read from the buttons alone, and
    action_approve(check_state=False) with leave_fast_create in the context skips them."""

    def setUp(self):
        super().setUp()
        self.branch = self._department("Decider Office")
        self.employee = self._employee("Decider Staff", department_id=self.branch.id)
        self.employee.sudo().write({'hire_date': date(2020, 1, 1), 'sex': 'female'})
        self.manager = _user(self.env, 'decider.leader', 'ar_hr.group_team_leader')
        self.employee.sudo().leave_manager_id = self.manager
        self.officer = _user(self.env, 'decider.officer', 'hr.group_hr_user',
                             'hr_holidays.group_hr_holidays_user')
        self.start = date.today() + timedelta(days=14)
        self.start += timedelta(days=(0 - self.start.weekday()) % 7)

    def _leave(self, xmlid, employee=None):
        leave = self.env['hr.leave'].with_context(leave_skip_state_check=True).create({
            'employee_id': (employee or self.employee).id,
            'holiday_status_id': self.env.ref(xmlid).id,
            'request_date_from': self.start, 'request_date_to': self.start})
        # Sick leave is approved against a document; without one it is refused for that instead.
        self.env['ir.attachment'].create({'name': 'note.pdf', 'datas': 'bm90ZQ==',
                                          'res_model': 'hr.leave', 'res_id': leave.id})
        leave.invalidate_recordset()
        return leave

    def test_the_leave_manager_cannot_force_a_medical_leave_through(self):
        leave = self._leave('ar_leave.leave_type_sick')
        fast = leave.with_user(self.manager).with_context(leave_fast_create=True)
        for attempt in (lambda: fast.action_approve(check_state=False),
                        lambda: fast._action_validate(check_state=False),
                        lambda: fast.write({'state': 'validate'}),
                        lambda: fast.action_refuse()):
            with self.assertRaises(UserError), self.env.cr.savepoint():
                attempt()
        self.assertEqual(leave.state, 'confirm')
        leave.with_user(self.officer).action_approve()
        self.assertEqual(leave.state, 'validate')

    def test_hr_does_not_approve_its_own_leave(self):
        own = self._employee("Decider Officer", department_id=self.branch.id,
                             user_id=self.officer.id)
        own.sudo().hire_date = date(2020, 1, 1)
        leave = self._leave('ar_leave.leave_type_annual', employee=own)
        self.assertEqual(leave.state, 'confirm')
        as_officer = leave.with_user(self.officer)
        self.assertFalse(as_officer.can_validate)
        for attempt in (lambda: as_officer.action_approve(),
                        lambda: as_officer.with_context(leave_fast_create=True)
                        .action_approve(check_state=False),
                        lambda: as_officer.action_refuse()):
            with self.assertRaises(UserError), self.env.cr.savepoint():
                attempt()
        self.assertEqual(leave.state, 'confirm')

    def test_the_leave_manager_cannot_create_a_leave_already_approved(self):
        """Review (L-01): created straight in 'validate' over RPC, with core's only
        check on that state (_check_date_state) skipped by leave_skip_state_check, a sick or
        maternity leave skipped HR and its certificate."""
        Leave = self.env['hr.leave'].with_user(self.manager) \
            .with_context(leave_skip_state_check=True)

        def values(xmlid, employee=None, **extra):
            return {'employee_id': (employee or self.employee).id,
                    'holiday_status_id': self.env.ref(xmlid).id,
                    'request_date_from': self.start, 'request_date_to': self.start, **extra}

        for xmlid in ('ar_leave.leave_type_sick', 'ar_leave.leave_type_maternity'):
            for state in ('validate', 'validate1'):
                with self.assertRaisesRegex(UserError, 'decided by HR'), \
                        self.env.cr.savepoint():
                    Leave.create(values(xmlid, state=state))
        # Paternity leave is the leave manager's to approve, but against its document.
        father = self._employee("Decider Father", department_id=self.branch.id)
        father.sudo().write({'hire_date': date(2020, 1, 1), 'sex': 'male'})
        father.sudo().leave_manager_id = self.manager
        with self.assertRaisesRegex(UserError, 'approved against a document'), \
                self.env.cr.savepoint():
            Leave.create(values('ar_leave.leave_type_paternity', father, state='validate'))
        # Asking stays exactly as it was, and so does the system's own creation.
        self.assertEqual(Leave.create(values('ar_leave.leave_type_sick')).state, 'confirm')
        later = self.start + timedelta(days=7)
        approved = self.env['hr.leave'].sudo().with_context(leave_skip_state_check=True) \
            .create(values('ar_leave.leave_type_maternity', state='validate',
                           request_date_from=later, request_date_to=later))
        self.assertEqual(approved.state, 'validate')
