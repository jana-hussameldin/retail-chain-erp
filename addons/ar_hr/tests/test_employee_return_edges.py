"""Edges of the leaver's status and the employee return (HR's change list, items 9 and 10).

test_employee_status and test_employee_return hold the main paths; these are the ways in and out
that they do not walk: every departure reason, a withdrawn resignation, two requests for one
person, leaving and coming back twice, the dates, the order of the steps, who may see and act,
and every door around the return.
"""
import warnings
from datetime import date

# AccessError and ValidationError are both UserErrors; Odoo's assertRaises takes one class.
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.ar_hr.tests.common import RetailHrCase

HIRED = date(2026, 1, 1)
LEFT_ON = date(2026, 6, 30)
BACK_ON = date(2026, 9, 1)
LEFT_AGAIN = date(2026, 10, 31)
# In a later pay cycle than the second departure (cycles run from the 21st to the 20th).
BACK_AGAIN = date(2026, 11, 25)


@tagged('post_install', '-at_install')
class TestEmployeeReturnEdges(RetailHrCase):

    def setUp(self):
        super().setUp()
        self.hr = new_test_user(self.env, login='rc_edge_hr',
                                groups='base.group_user,hr.group_hr_user')
        self.gm = new_test_user(self.env, login='rc_edge_gm',
                                groups='base.group_user,ar_hr.group_ceo')
        self.leader = new_test_user(
            self.env, login='rc_edge_leader', groups='base.group_user,ar_hr.group_team_leader')
        self.plain = new_test_user(self.env, login='rc_edge_plain', groups='base.group_user')
        self.Return = self.env['retail.employee.return']
        self.salary = self.env.ref('ar_hr.departure_reason_salary')
        self.absconded = self.env.ref('ar_hr.departure_reason_absconded')

    # ------------------------------------------------------------------ helpers

    def _employee(self, name, **values):
        employee = self._create_employee(name=name, hire_date=HIRED, **values)
        employee.version_id.contract_date_start = HIRED
        return employee

    def _leave(self, employee, day, reason=None):
        self.env['retail.departure'].with_user(self.hr).create({'line_ids': [(0, 0, {
            'employee_id': employee.id, 'departure_date': day,
            'reason_id': (reason or self.salary).id})]}).action_confirm()

    def _ask(self, employee, day):
        return self.Return.with_user(self.hr).create(
            {'employee_id': employee.id, 'return_date': day})

    def _bring_back(self, employee, day):
        request = self._ask(employee, day)
        request.with_user(self.hr).action_hr_approve()
        return request

    def _leaver(self, name="Edge Leaver"):
        employee = self._employee(name)
        self._leave(employee, LEFT_ON)
        self.assertFalse(employee.active)
        return employee

    # ------------------------------------------------------------------ how they left

    def test_every_departure_reason_gives_its_status_and_date(self):
        """The departures screen with each reason on file: only "Stopped coming" is absconded,
        every other reason resigned, and the date is the departure date."""
        reasons = self.env['hr.departure.reason'].search([])
        self.assertIn(self.absconded, reasons)
        for n, reason in enumerate(reasons):
            day = date(2026, 9, 1 + n % 28)
            employee = self._employee("Edge Reason %s" % n)
            self._leave(employee, day, reason)
            expected = 'absconded' if reason == self.absconded else 'resigned'
            self.assertFalse(employee.active, reason.name)
            self.assertEqual(employee.rc_status, expected, reason.name)
            self.assertEqual(employee.rc_status_date, day, reason.name)
            self.assertEqual(employee.rc_status_reason_id, reason, reason.name)

    def test_a_cleared_resignation_carries_into_the_return_request(self):
        employee = self._employee("Edge Resigner")
        resignation = self.env['retail.resignation'].create({
            'employee_id': employee.id, 'submitted_on': date(2026, 9, 1),
            'last_working_day': date(2026, 9, 30), 'reason': "Moving city."})
        resignation.with_user(self.hr).action_submit()
        resignation.with_user(self.hr).action_accept()
        resignation.with_user(self.hr).action_clear()

        request = self._ask(employee, date(2026, 10, 25))

        self.assertEqual(request.left_status, 'resigned')
        self.assertEqual(request.left_date, date(2026, 9, 30))
        self.assertEqual(request.left_reason_id, self.env.ref('hr.departure_resigned'))

    def test_a_resignation_withdrawn_after_acceptance_is_working_again(self):
        employee = self._employee("Edge Withdrawn")
        resignation = self.env['retail.resignation'].create({
            'employee_id': employee.id, 'submitted_on': date(2026, 9, 1),
            'last_working_day': date(2026, 9, 30), 'reason': "Changed my mind later."})
        resignation.with_user(self.hr).action_submit()
        resignation.with_user(self.hr).action_accept()
        self.assertEqual(employee.rc_status, 'working', "accepted is not gone yet")

        resignation.with_user(self.hr).action_cancel()

        self.assertTrue(employee.active)
        self.assertEqual(employee.rc_status, 'working')
        self.assertFalse(employee.rc_status_date, "no departure date left on a withdrawn one")
        with self.assertRaises(UserError):
            self._ask(employee, date(2026, 10, 15))

    # ------------------------------------------------------------------ two requests, two returns

    def test_two_requests_at_once_only_one_brings_them_back(self):
        """One open request a person: the second is refused while the first waits."""
        employee = self._leaver()
        first = self._ask(employee, BACK_ON)
        with self.assertRaises(UserError):
            self._ask(employee, date(2026, 9, 5))
        first.sudo().write({'state': 'hr_approved'})
        with self.assertRaises(UserError):
            self._ask(employee, date(2026, 9, 5))

        first.with_user(self.hr).action_hr_approve()

        self.assertEqual(self.Return.search_count([('employee_id', '=', employee.id)]), 1)
        self.assertEqual(employee.version_id.contract_date_start, BACK_ON)
        self.assertEqual(len(employee.version_ids.filtered(
            lambda v: v.contract_date_start and v.contract_date_start >= BACK_ON)), 1,
            "one new contract, not two")

    def test_a_draft_left_over_cannot_be_approved_once_they_are_back(self):
        """A second draft is refused while the first is open. One left over from before that rule
        (made here while the first was set aside) is still not approved once they are back."""
        employee = self._leaver()
        first = self._ask(employee, BACK_ON)
        with self.assertRaises(UserError):
            self._ask(employee, date(2026, 9, 5))
        first.sudo().write({'state': 'refused'})
        second = self._ask(employee, date(2026, 9, 5))
        second.sudo().write({'state': 'refused'})
        first.sudo().write({'state': 'draft'})
        first.with_user(self.hr).action_hr_approve()
        # By SQL: the rules refuse a draft for somebody working here, so only old data has one.
        self.env.cr.execute("UPDATE retail_employee_return SET state = 'draft' WHERE id = %s",
                            (second.id,))
        second.invalidate_recordset(['state'])

        with self.assertRaises(UserError):
            second.with_user(self.hr).action_hr_approve()
        self.assertEqual(second.state, 'draft')

    def test_leaving_and_coming_back_twice_keeps_both_histories(self):
        employee = self._leaver()
        first = self._bring_back(employee, BACK_ON)
        self.assertEqual(employee.rc_status, 'working')

        self._leave(employee, LEFT_AGAIN, self.absconded)
        self.assertEqual(employee.rc_status, 'absconded')
        self.assertEqual(employee.rc_status_date, LEFT_AGAIN)
        self.assertEqual(employee.version_id.contract_date_end, LEFT_AGAIN)

        second = self._bring_back(employee, BACK_AGAIN)

        self.assertTrue(employee.active)
        self.assertEqual(employee.rc_status, 'working')
        self.assertEqual(employee.version_id.contract_date_start, BACK_AGAIN)
        self.assertFalse(employee.version_id.contract_date_end)
        self.assertEqual((first.left_status, first.left_date, first.left_reason_id),
                         ('resigned', LEFT_ON, self.salary))
        self.assertEqual((second.left_status, second.left_date, second.left_reason_id),
                         ('absconded', LEFT_AGAIN, self.absconded))
        ends = sorted(d for d in employee.version_ids.mapped('contract_date_end') if d)
        self.assertEqual(ends, [LEFT_ON, LEFT_AGAIN], "both earlier contracts stay ended")

    def test_a_request_from_the_first_absence_cannot_bring_them_back_after_the_second(self):
        """A draft asked for during the first absence, forgotten, and approved after the person
        left a second time: it still carries the first departure, and its return date lies inside
        the second employment, before the second departure."""
        employee = self._leaver()
        stale = self._ask(employee, date(2026, 9, 5))
        stale.sudo().write({'state': 'refused'})   # set aside, so the next request may be made
        self._bring_back(employee, BACK_ON)
        self._leave(employee, LEFT_AGAIN, self.absconded)
        stale.sudo().write({'state': 'draft'})     # and found again, still a draft

        with self.assertRaises(UserError):
            stale.with_user(self.hr).action_hr_approve()

        self.assertFalse(employee.active,
                         "brought back on 5 September, before they left on 31 October")
        self.assertEqual(employee.departure_date, LEFT_AGAIN)

    # ------------------------------------------------------------------ the dates

    def test_the_return_date_comes_after_the_day_they_left(self):
        employee = self._leaver()
        for day in (date(2026, 6, 1), LEFT_ON):
            with self.assertRaises(UserError, msg=str(day)):
                self._ask(employee, day)
        request = self._ask(employee, date(2026, 7, 25))
        with self.assertRaises(UserError):
            request.with_user(self.hr).write({'return_date': LEFT_ON})
        self.assertEqual(request.return_date, date(2026, 7, 25))

    # ------------------------------------------------------------------ the order of the steps

    def test_a_refusal_after_hr_approval_changes_nothing(self):
        employee = self._leaver()
        request = self._ask(employee, BACK_ON)
        request.sudo().write({'state': 'hr_approved'})
        request.sudo().activity_schedule('mail.mail_activity_data_todo', user_id=self.gm.id)

        request.with_user(self.hr).write({'refuse_reason': "No vacancy."})
        request.with_user(self.hr).action_refuse()

        self.assertEqual(request.state, 'refused')
        self.assertFalse(request.activity_ids, "the General Manager's to-do goes")
        self.assertFalse(employee.active)
        self.assertEqual(employee.departure_reason_id, self.salary)
        request.with_user(self.hr).action_hr_approve()
        self.assertFalse(employee.active, "a refused request is not approved afterwards")
        self.assertEqual(request.state, 'refused')

    def test_hr_approving_twice_brings_them_back_once(self):
        employee = self._leaver()
        request = self._ask(employee, BACK_ON)
        request.with_user(self.hr).action_hr_approve()
        other_hr = new_test_user(self.env, login='rc_edge_hr2',
                                 groups='base.group_user,hr.group_hr_user')
        request.with_user(other_hr).action_hr_approve()

        self.assertEqual(request.hr_approved_by, self.hr, "the first approval stands")
        self.assertEqual(len(employee.version_ids), 2, "one new contract, not two")

    # ------------------------------------------------------------------ who sees and acts

    def test_a_team_leader_neither_reads_nor_acts(self):
        employee = self._leaver()
        request = self._ask(employee, BACK_ON)
        as_leader = self.Return.with_user(self.leader)
        with self.assertRaises(AccessError):
            as_leader.search([])
        with self.assertRaises(AccessError):
            request.with_user(self.leader).read(['state'])
        with self.assertRaises(AccessError):
            as_leader.create({'employee_id': employee.id, 'return_date': BACK_ON})
        with self.assertRaises(UserError):
            request.with_user(self.leader).action_hr_approve()
        with self.assertRaises(UserError):
            request.with_user(self.leader).action_refuse()
        Menu = self.env['ir.ui.menu'].with_user(self.leader)
        visible = Menu._visible_menu_ids()
        self.assertNotIn(self.env.ref('ar_hr.menu_employee_return').id, visible)
        self.assertNotIn(self.env.ref('ar_hr.menu_employee_former').id, visible)
        with self.assertRaises(AccessError):
            employee.with_user(self.leader).with_context(
                active_test=False).read(['rc_status'])

    def test_a_plain_user_cannot_act_on_a_request(self):
        request = self._ask(self._leaver(), BACK_ON)
        for action in ('action_hr_approve', 'action_refuse'):
            with self.assertRaises(UserError, msg=action):
                getattr(request.with_user(self.plain), action)()
        self.assertEqual(request.state, 'draft')

    def test_hr_of_another_company_does_not_see_nor_act_on_a_request(self):
        other = self.env['res.company'].create({'name': "Edge Other Company"})
        outsider = new_test_user(self.env, login='rc_edge_other_hr',
                                 groups='base.group_user,hr.group_hr_user',
                                 company_id=other.id, company_ids=[(6, 0, other.ids)])
        employee = self._leaver()
        self.assertNotEqual(employee.company_id, other)
        request = self._ask(employee, BACK_ON)

        as_outsider = self.Return.with_user(outsider).with_context(
            allowed_company_ids=other.ids)
        self.assertFalse(as_outsider.search([('id', '=', request.id)]),
                         "another company's return requests are listed")
        with self.assertRaises(UserError):
            request.with_user(outsider).with_context(
                allowed_company_ids=other.ids).action_hr_approve()
        self.assertEqual(request.state, 'draft')
        request.with_user(self.hr).unlink()
        wizard = self.env['retail.return.to.work'].with_user(outsider).with_context(
            allowed_company_ids=other.ids).create(
                {'employee_id': employee.id, 'return_date': BACK_ON})
        with self.assertRaises(UserError):
            wizard.action_apply()
        self.assertFalse(employee.active)

    # ------------------------------------------------------------------ the other doors

    def test_every_unarchive_path_is_refused_to_hr_for_a_leaver(self):
        employee = self._leaver()
        as_hr = employee.with_user(self.hr).with_context(active_test=False)
        with self.assertRaises(UserError):
            as_hr.write({'active': True})
        with self.assertRaises(UserError):
            as_hr.action_unarchive()
        with self.assertRaises(UserError), warnings.catch_warnings():
            warnings.simplefilter('ignore', DeprecationWarning)   # Odoo 19 deprecates it
            as_hr.toggle_active()
        with self.assertRaises(UserError):
            as_hr.write({'active': True, 'departure_reason_id': False})
        self.assertFalse(employee.active)
        self.assertEqual(employee.departure_reason_id, self.salary)

    def test_clearing_the_reason_first_does_not_open_the_door(self):
        """The guard reads the reason on file: HR edits the archived file's reason away, then
        unarchives it in a second write, with no return recorded."""
        employee = self._leaver()
        as_hr = employee.with_user(self.hr).with_context(active_test=False)
        try:
            as_hr.write({'departure_reason_id': False})
            as_hr.action_unarchive()
        except (UserError, AccessError):
            pass
        self.assertFalse(employee.active, "brought back with no return recorded")

    def test_archived_without_a_reason_is_still_unarchived_as_before(self):
        employee = self._employee("Edge Archived By Mistake")
        # The system archives without a reason (the guard on archiving lets env.su through).
        employee.write({'active': False})
        self.assertFalse(employee.departure_reason_id)

        employee.with_user(self.hr).with_context(active_test=False).action_unarchive()

        self.assertTrue(employee.active)
        self.assertEqual(employee.rc_status, 'working')
