""""Covered by a permission" has to mean somebody recorded one -- but recording it is now the whole
act. There used to be an approval step, routed to the employee's manager or the branch's; it is
gone at the owner's explicit request, because a permission spends the same monthly
balance as an automatic lateness deduction, and asking a manager to approve one asked them to
approve arithmetic. Refusing one still exists, as a correction for a mistake, not a decision.
"""
from datetime import date, timedelta

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestAttendancePermission(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.branch = self._department("Permission Branch", branch_code='ZM')
        self.env['retail.branch.policy'].create({'department_id': self.branch.id})
        self.person = self._employee("Permission Person", department_id=self.branch.id)
        self.day = date(2026, 9, 10)
        self.Permission = self.env['retail.attendance.permission']

    def _permission(self, **values):
        return self.Permission.create({
            'employee_id': self.person.id,
            'date': self.day,
            'kind': 'late',
            'reason': "Hospital appointment",
            **values,
        })

    # ------------------------------------------------------------------ the record itself

    def test_a_permission_is_approved_the_moment_it_is_recorded(self):
        permission = self._permission()
        self.assertEqual(permission.state, 'approved')
        self.assertEqual(permission.approved_by, self.env.user)
        self.assertTrue(permission.approved_on)

    def test_refusing_without_saying_why_is_refused(self):
        permission = self._permission()
        with self.assertRaises(UserError):
            permission.action_refuse()

    def test_refusing_with_a_reason_records_who_and_moves_it_out_of_the_count(self):
        permission = self._permission()
        permission.refusal_reason = "Not agreed in advance"
        permission.action_refuse()
        self.assertEqual(permission.state, 'refused')
        self.assertEqual(self.Permission._approved_for(self.person.ids, self.day, self.day), {})

    def test_reinstating_a_refusal_puts_it_back_in_the_count(self):
        permission = self._permission()
        permission.refusal_reason = "Recorded by mistake"
        permission.action_refuse()

        permission.action_reset_to_approved()

        self.assertEqual(permission.state, 'approved')
        self.assertFalse(permission.refusal_reason)
        self.assertEqual(
            self.Permission._approved_for(self.person.ids, self.day, self.day),
            {(self.person.id, self.day): 'late'})

    def test_a_day_cannot_carry_two_permissions_for_one_person(self):
        self._permission()
        with self.assertRaises(Exception):
            self._permission()
            self.env.flush_all()

    # ------------------------------------------------------------------ what the engine sees

    def test_an_approved_permission_is_offered_to_the_engine_immediately(self):
        permission = self._permission()
        found = self.Permission._approved_for(self.person.ids, self.day, self.day)
        self.assertEqual(found, {(self.person.id, self.day): 'late'})

    def test_a_refused_permission_is_not_offered_to_the_engine(self):
        permission = self._permission()
        permission.refusal_reason = "No"
        permission.action_refuse()
        self.assertEqual(self.Permission._approved_for(self.person.ids, self.day, self.day), {})

    def test_a_permission_for_another_day_does_not_cover_this_one(self):
        self._permission(date=self.day - timedelta(days=1))
        self.assertEqual(self.Permission._approved_for(self.person.ids, self.day, self.day), {})

    def test_a_past_day_can_be_recorded(self):
        """Permissions granted verbally before this screen existed are still real."""
        permission = self._permission(date=date(2026, 9, 1))
        self.assertEqual(permission.state, 'approved')

    def test_the_department_is_stored_so_the_branch_rules_can_filter_on_it(self):
        self.assertEqual(self._permission().department_id, self.branch)

    def test_negative_minutes_are_refused(self):
        with self.assertRaises(Exception):
            self._permission(minutes=-30)
            self.env.flush_all()

    # ------------------------------------------------------------------ the balance, seen live

    def test_the_balance_before_and_after_show_before_anything_is_saved(self):
        """Owner's rule: visible while the record is still being filled in, not only
        once it is a saved permission -- new, never create."""
        draft = self.Permission.new({'employee_id': self.person.id, 'date': self.day})

        self.assertEqual(draft.retail_balance_before, 240)
        self.assertEqual(draft.retail_balance_after, 180)

    def test_the_balance_before_reflects_what_was_already_spent_this_month(self):
        self.env['retail.attendance.day'].create({
            'employee_id': self.person.id, 'date': self.day - timedelta(days=1),
            'permission_used': True, 'permission_minutes_charged': 60})

        permission = self._permission()

        self.assertEqual(permission.retail_balance_before, 180)
        self.assertEqual(permission.retail_balance_after, 120)

    def test_the_balance_does_not_reach_into_the_previous_financial_month(self):
        self.env['retail.attendance.day'].create({
            'employee_id': self.person.id, 'date': date(2026, 8, 20),
            'permission_used': True, 'permission_minutes_charged': 60})

        permission = self._permission()

        self.assertEqual(permission.retail_balance_before, 240,
                         "20 August sits in the financial month that already closed")

    def test_the_balance_is_not_shown_for_somebody_the_user_may_not_see(self):
        """The balance is read in sudo, and a new record takes any employee id: a colleague
        typing somebody else's id must not learn what is left of their month."""
        colleague = self._user_in('base.group_user', 'rc_permission_balance_colleague')
        draft = self.Permission.with_user(colleague).new(
            {'employee_id': self.person.id, 'date': self.day})
        self.assertEqual((draft.retail_balance_before, draft.retail_balance_after),
                         (0, 0))
        self.assertFalse(draft.retail_balance_sentence)

        # His direct manager records his permissions, and sees it.
        self.person.parent_id = self._employee("Permission Manager", user_id=colleague.id)
        draft = self.Permission.with_user(colleague).new(
            {'employee_id': self.person.id, 'date': self.day})
        self.assertEqual((draft.retail_balance_before, draft.retail_balance_after),
                         (240, 180))

    # ------------------------------------------------------------------ least privilege

    def test_nobody_records_a_permission_for_themselves(self):
        """Recorded means approved, so one's own would cancel one's own lateness deduction --
        through the API too, where no menu hides it."""
        self.person.user_id = self._user_in('base.group_user', 'perm.self')
        with self.assertRaises(UserError):
            self._permission_as(self.person.user_id)
        self.assertFalse(self.Permission.search([('employee_id', '=', self.person.id)]))

    def test_nor_the_branch_manager_for_themselves(self):
        manager = self._user_in('ar_hr.group_team_leader', 'perm.selfbm')
        self.person.user_id = manager
        self.branch.manager_id = self.person
        with self.assertRaises(UserError):
            self._permission_as(manager)

    def test_nor_changes_one_recorded_for_them(self):
        self.person.user_id = self._user_in('base.group_user', 'perm.selfedit')
        permission = self._permission()
        permission.state = 'refused'
        with self.assertRaises(UserError):
            permission.with_user(self.person.user_id).write({'state': 'approved'})

    def test_the_direct_manager_still_records_one_for_a_report(self):
        boss = self._employee("Permission Boss", department_id=self.branch.id)
        boss.user_id = self._user_in('base.group_user', 'perm.boss')
        self.person.parent_id = boss

        permission = self._permission_as(boss.user_id)

        self.assertEqual(permission.state, 'approved')

    def test_the_status_and_the_name_change_through_the_buttons_only(self):
        """Review, written directly, a manager approved a request routed to HR and
        put somebody else's name on it."""
        boss = self._employee("Permission Guard Boss", department_id=self.branch.id)
        boss.user_id = self._user_in('base.group_user', 'perm.guard')
        self.person.parent_id = boss
        other = self._user_in('hr.group_hr_user', 'perm.guard.other')

        permission = self.Permission.with_user(boss.user_id).create({
            'employee_id': self.person.id, 'date': self.day, 'kind': 'late',
            'reason': "Errand", 'approved_by': other.id})
        self.assertEqual(permission.approved_by, boss.user_id, "the name sent in is ignored")
        with self.assertRaises(UserError):
            permission.with_user(boss.user_id).write({'state': 'refused'})
        with self.assertRaises(UserError):
            permission.with_user(boss.user_id).write({'approved_by': other.id})

        permission.with_user(boss.user_id).write({'refusal_reason': "Recorded twice"})
        permission.with_user(boss.user_id).action_refuse()
        self.assertEqual(permission.state, 'refused')

    def test_a_request_routed_to_hr_is_hrs_to_decide(self):
        self.person.sudo().retail_requests_to_hr = True
        boss = self._employee("Permission Routed Boss", department_id=self.branch.id)
        boss.user_id = self._user_in('base.group_user', 'perm.routed')
        self.person.parent_id = boss
        permission = self._permission(refusal_reason="Not agreed")
        with self.assertRaises(UserError):
            permission.with_user(boss.user_id).action_refuse()
        self.assertEqual(permission.state, 'approved')

    def test_hr_records_one_for_anybody_itself_included(self):
        hr = self._user_in('hr.group_hr_user', 'perm.hr')
        self.person.user_id = hr

        self.assertTrue(self._permission_as(hr))

    def _permission_as(self, user):
        return self.Permission.with_user(user).create({
            'employee_id': self.person.id, 'date': self.day, 'kind': 'late',
            'reason': "Hospital appointment"})
