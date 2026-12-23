"""Somebody who left comes back when HR says so, and nobody else. The payslip of the month of return is in ar_payroll's
test_employee_return, the days away in ar_attendance's test_departure."""
from datetime import date

from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, new_test_user, tagged

from odoo.addons.ar_hr.tests.common import RetailHrCase

LEFT_ON = date(2026, 6, 30)
BACK_ON = date(2026, 9, 1)


@tagged('post_install', '-at_install')
class TestEmployeeReturn(RetailHrCase):

    def setUp(self):
        super().setUp()
        self.hr = new_test_user(self.env, login='rc_return_hr',
                                groups='base.group_user,hr.group_hr_user')
        self.gm = new_test_user(self.env, login='rc_return_gm',
                                groups='base.group_user,ar_hr.group_ceo')
        self.plain = new_test_user(self.env, login='rc_return_plain', groups='base.group_user')
        self.salary = self.env.ref('ar_hr.departure_reason_salary')
        self.employee = self._create_employee(name="Return Leaver", hire_date=date(2026, 1, 1))
        self.employee.version_id.contract_date_start = date(2026, 1, 1)
        self.code = self.employee.employee_code
        self.old_version = self.employee.version_id
        self.env['retail.departure'].with_user(self.hr).create({'line_ids': [(0, 0, {
            'employee_id': self.employee.id, 'departure_date': LEFT_ON,
            'reason_id': self.salary.id})]}).action_confirm()
        self.assertFalse(self.employee.active)
        self.request = self.env['retail.employee.return'].with_user(self.hr).create({
            'employee_id': self.employee.id, 'return_date': BACK_ON})

    def test_a_request_hr_approved_before_is_finished_by_one_click(self):
        """Approved by HR while the General Manager still had the last word, with his to-do on
        it: HR's one click brings the person back and takes the to-do away."""
        self.request.sudo().write({'state': 'hr_approved'})
        self.request.sudo().activity_schedule('mail.mail_activity_data_todo', user_id=self.gm.id)

        self.request.with_user(self.hr).action_hr_approve()

        self.assertEqual(self.request.state, 'approved')
        self.assertEqual(self.request.hr_approved_by, self.hr)
        self.assertTrue(self.request.hr_approved_on)
        self.assertLessEqual(self.request.activity_ids.user_id, self.hr, "nothing waits on others")
        self.assertTrue(self.employee.active)
        self.assertEqual(self.employee.version_id.contract_date_start, BACK_ON)

    def test_a_return_waits_on_the_board_of_hr_alone(self):
        def waiting(user, key):
            tasks = self.env['retail.task.board'].with_user(user)._retail_tasks()
            return next((task['count'] for task in tasks if task and task['key'] == key), None)

        hr_before = waiting(self.hr, 'returns_hr')
        self.assertGreaterEqual(hr_before, 1)
        self.request.sudo().write({'state': 'hr_approved'})
        self.assertEqual(waiting(self.hr, 'returns_hr'), hr_before, "HR's to finish, like a draft")
        self.request.with_user(self.hr).action_hr_approve()
        self.assertEqual(waiting(self.hr, 'returns_hr'), hr_before - 1)
        self.assertIsNone(waiting(self.gm, 'returns_hr'))
        self.assertIsNone(waiting(self.gm, 'returns_gm'))
        self.assertIsNone(waiting(self.plain, 'returns_hr'))

    def test_hr_alone_brings_them_back_under_the_same_code(self):
        self.request.with_user(self.hr).action_hr_approve()

        employee = self.employee
        self.assertEqual(self.request.state, 'approved')
        self.assertEqual(self.request.hr_approved_by, self.hr)
        self.assertFalse(self.request.gm_approved_by)
        self.assertTrue(employee.active)
        self.assertEqual(employee.employee_code, self.code)
        self.assertEqual(employee.rc_status, 'working')
        self.assertFalse(employee.departure_reason_id)
        new = employee.version_id
        self.assertNotEqual(new, self.old_version, "a new contract, not the old one reopened")
        self.assertEqual(new.contract_date_start, BACK_ON)
        self.assertFalse(new.contract_date_end)
        self.assertEqual(self.old_version.contract_date_end, LEFT_ON, "the old one stays ended")
        self.assertLessEqual(self.request.activity_ids.user_id, self.hr, "nothing waits on others")
        self.assertIn(self.hr.partner_id, self.request.message_ids.partner_ids,
                      "HR who asked is told")

    def test_the_request_keeps_how_and_when_they_left(self):
        self.request.with_user(self.hr).action_hr_approve()

        self.assertEqual(self.request.left_status, 'resigned')
        self.assertEqual(self.request.left_date, LEFT_ON)
        self.assertEqual(self.request.left_reason_id, self.salary)
        self.assertEqual(self.request.branch_id, self.employee.department_id)
        self.assertFalse(self.employee.departure_date, "Odoo's unarchive cleared the file")

    def test_a_refusal_changes_nothing_and_keeps_its_reason(self):
        with self.assertRaises(UserError):
            self.request.with_user(self.hr).action_refuse()

        self.request.with_user(self.hr).write({'refuse_reason': "No vacancy in the branch."})
        self.request.with_user(self.hr).action_refuse()

        self.assertEqual(self.request.state, 'refused')
        self.assertEqual(self.request.refuse_reason, "No vacancy in the branch.")
        self.assertFalse(self.employee.active)
        self.assertEqual(self.employee.departure_reason_id, self.salary)

    def test_nobody_outside_hr_brings_anybody_back(self):
        """The General Manager included, at either state and through every door."""
        Wizard = self.env['retail.return.to.work']
        values = {'employee_id': self.employee.id, 'return_date': BACK_ON}
        for state in ('draft', 'hr_approved'):
            self.request.sudo().write({'state': state})
            for user in (self.gm, self.plain):
                with self.assertRaises(UserError, msg=user.login):
                    self.request.with_user(user).action_hr_approve()
                with self.assertRaises(UserError, msg=user.login):
                    self.request.with_user(user).action_refuse()
        for user in (self.gm, self.plain):
            with self.assertRaises(UserError, msg=user.login):
                self.employee.with_user(user).with_context(
                    active_test=False).action_open_return_to_work()
            with self.assertRaises(AccessError, msg=user.login):
                Wizard.with_user(user).create(values)
            with self.assertRaises(AccessError, msg=user.login):
                self.env['retail.employee.return'].with_user(user).create(values)
        with self.assertRaises(UserError):
            self.request.with_user(self.hr).write({'state': 'approved'})
        self.assertFalse(self.employee.active)
        self.assertEqual(self.employee.departure_reason_id, self.salary)

    # ------------------------------------------------------------------ the button

    def _press(self, employee, day, note=False):
        action = employee.with_user(self.hr).with_context(
            active_test=False).action_open_return_to_work()
        wizard = Form(self.env[action['res_model']].with_user(self.hr).with_context(
            action['context']))
        wizard.return_date = day
        if note:
            wizard.note = note
        return wizard.save().action_apply()

    def test_the_button_asks_and_approves_in_one_step(self):
        leaver = self._leaver("Return Button")
        self._press(leaver, BACK_ON, note="Back at the same branch.")

        request = self.env['retail.employee.return'].search(
            [('employee_id', '=', leaver.id)])
        self.assertEqual(request.state, 'approved')
        self.assertEqual((request.hr_approved_by, request.create_uid), (self.hr, self.hr))
        self.assertEqual(request.left_date, LEFT_ON)
        self.assertIn("Back at the same branch.", ' '.join(request.message_ids.mapped('body')))
        self.assertTrue(leaver.active)
        self.assertEqual(leaver.version_id.contract_date_start, BACK_ON)

    def test_the_button_keeps_the_rules_of_the_request(self):
        with self.assertRaises(UserError) as caught:
            self._press(self.employee, BACK_ON)
        self.assertIn("already has a return request waiting", str(caught.exception))
        leaver = self._leaver("Return Button Early")
        with self.assertRaises(UserError) as caught:
            self._press(leaver, date(2026, 7, 10))
        self.assertIn("later pay cycle", str(caught.exception))
        self.assertFalse(leaver.active)

    def test_only_hr_sees_the_button(self):
        for view, kind in (('hr.view_employee_form', 'form'),
                           ('ar_hr.view_employee_list_former', 'list')):
            for user, shown in ((self.hr, True), (self.gm, False)):
                arch = self.env['hr.employee'].with_user(user).get_view(
                    self.env.ref(view).id, kind)['arch']
                self.assertEqual('action_open_return_to_work' in arch, shown,
                                 (view, user.login))

    def test_a_plain_user_neither_reads_nor_asks(self):
        Return = self.env['retail.employee.return'].with_user(self.plain)
        with self.assertRaises(AccessError):
            Return.search([])
        with self.assertRaises(AccessError):
            self.request.with_user(self.plain).read(['state'])
        with self.assertRaises(AccessError):
            Return.create({'employee_id': self.employee.id, 'return_date': BACK_ON})
        menu = self.env.ref('ar_hr.menu_employee_return')
        self.assertNotIn(menu.id,
                         self.env['ir.ui.menu'].with_user(self.plain)._visible_menu_ids())

    def test_unarchive_is_refused_for_somebody_who_left(self):
        employee = self.employee.with_user(self.hr).with_context(active_test=False)
        with self.assertRaises(UserError) as caught:
            employee.action_unarchive()
        self.assertIn("Return to work", str(caught.exception))
        with self.assertRaises(UserError):
            employee.write({'active': True})
        self.assertFalse(self.employee.active)
        self.assertEqual(self.employee.departure_reason_id, self.salary)

    def test_a_contract_left_open_is_ended_on_the_day_they_left(self):
        """Archived without ending the contract: the old one ends on the day they left, and the
        return still starts a version of its own on the return date."""
        self.old_version.sudo().contract_date_end = False
        self.request.with_user(self.hr).action_hr_approve()

        self.assertEqual(self.old_version.contract_date_end, LEFT_ON)
        self.assertEqual(self.employee.version_id.contract_date_start, BACK_ON)
        self.assertNotEqual(self.employee.version_id, self.old_version)

    def test_a_contract_ending_after_the_departure_is_ended_on_it(self):
        self.old_version.sudo().contract_date_end = date(2026, 12, 31)
        self.request.with_user(self.hr).action_hr_approve()

        self.assertEqual(self.old_version.contract_date_end, LEFT_ON)
        self.assertEqual(self.employee.version_id.contract_date_start, BACK_ON)

    def test_one_open_request_a_person(self):
        Return = self.env['retail.employee.return'].with_user(self.hr)
        with self.assertRaises(UserError):
            Return.create({'employee_id': self.employee.id, 'return_date': date(2026, 9, 5)})
        self.request.sudo().write({'state': 'hr_approved'})
        with self.assertRaises(UserError):
            Return.create({'employee_id': self.employee.id, 'return_date': date(2026, 9, 5)})

        self.request.with_user(self.hr).write({'refuse_reason': "Asked for another date."})
        self.request.with_user(self.hr).action_refuse()
        again = Return.create({'employee_id': self.employee.id, 'return_date': date(2026, 9, 5)})
        self.assertEqual(again.state, 'draft')

    def test_only_a_draft_or_a_refused_request_is_deleted(self):
        Return = self.env['retail.employee.return']
        self.request.sudo().write({'state': 'hr_approved'})
        for user in (self.hr, self.gm, self.env.user):
            with self.assertRaises(UserError):
                self.request.with_user(user).unlink()
        self.request.with_user(self.hr).action_hr_approve()
        with self.assertRaises(UserError):
            self.request.sudo().unlink()
        self.assertTrue(self.request.exists())

        draft = Return.create({'employee_id': self._leaver("Return Draft").id,
                               'return_date': BACK_ON})
        draft.with_user(self.hr).unlink()
        self.assertFalse(draft.exists())
        refused = Return.create({'employee_id': self._leaver("Return Refused").id,
                                 'return_date': BACK_ON, 'refuse_reason': "No vacancy."})
        refused.with_user(self.hr).action_refuse()
        refused.with_user(self.hr).unlink()
        self.assertFalse(refused.exists())

    def test_the_general_manager_does_not_edit_who_or_when(self):
        with self.assertRaises(UserError):
            self.request.with_user(self.gm).write({'return_date': date(2026, 9, 5)})
        self.assertEqual(self.request.return_date, BACK_ON)
        self.request.with_user(self.hr).write({'return_date': date(2026, 9, 5)})
        self.assertEqual(self.request.return_date, date(2026, 9, 5))

    def test_the_return_comes_in_a_later_pay_cycle(self):
        """Left on 30 June, in the cycle 21 June to 20 July, which the final settlement pays:
        back on 21 July at the earliest, at every step."""
        with self.assertRaises(UserError) as caught:
            self.request.with_user(self.hr).write({'return_date': date(2026, 7, 20)})
        self.assertIn("later pay cycle", str(caught.exception))
        self.request.with_user(self.hr).write({'return_date': date(2026, 7, 21)})
        # Older data, from before the rule: refused at the approval too.
        self.env.flush_all()
        self.env.cr.execute("UPDATE retail_employee_return SET return_date = '2026-07-10' "
                            "WHERE id = %s", (self.request.id,))
        self.request.invalidate_recordset(['return_date'])
        with self.assertRaises(UserError) as caught:
            self.request.with_user(self.hr).action_hr_approve()
        self.assertIn("later pay cycle", str(caught.exception))
        self.assertFalse(self.employee.active)

    # ------------------------------------------------------------------ correcting the date

    def _correct(self, user, day, reason="The branch sent the wrong day."):
        action = self.employee.with_user(user).with_context(
            active_test=False).action_open_correct_leaving_date()
        wizard = self.env[action['res_model']].with_user(user).with_context(
            action['context']).create({'new_date': day, 'reason': reason})
        return wizard.action_apply()

    def _set_aside_the_request(self):
        self.request.with_user(self.hr).write({'refuse_reason': "Not coming back."})
        self.request.with_user(self.hr).action_refuse()

    def test_hr_corrects_the_leaving_date(self):
        self._set_aside_the_request()
        self._correct(self.hr, date(2026, 6, 20))

        self.assertEqual(self.employee.departure_date, date(2026, 6, 20))
        self.assertEqual(self.employee.rc_status_date, date(2026, 6, 20))
        self.assertEqual(self.old_version.contract_date_end, date(2026, 6, 20),
                         "the contract ended on the leaving day follows it")
        self.assertEqual(self.employee.departure_reason_id, self.salary)
        self.assertFalse(self.employee.active)
        note = self.employee.message_ids[0]
        for part in ('2026-06-30', '2026-06-20', self.hr.name, "wrong day"):
            self.assertIn(part, str(note.body))

    def test_the_field_stays_locked_outside_the_correction(self):
        self._set_aside_the_request()
        with self.assertRaises(UserError):
            self.employee.with_user(self.hr).write({'departure_date': date(2026, 6, 20)})
        self.assertEqual(self.employee.departure_date, LEFT_ON)

    def test_somebody_outside_hr_cannot_correct_it(self):
        self._set_aside_the_request()
        for user in (self.gm, self.plain):
            with self.assertRaises(UserError, msg=user.login):
                self._correct(user, date(2026, 6, 20))
        with self.assertRaises(AccessError):
            self.env['retail.leaving.date.correct'].with_user(self.gm).create({
                'employee_id': self.employee.id, 'new_date': date(2026, 6, 20),
                'reason': "x"})
        self.assertEqual(self.employee.departure_date, LEFT_ON)

    def test_not_corrected_while_a_return_is_open(self):
        with self.assertRaises(UserError) as caught:
            self._correct(self.hr, date(2026, 6, 20))
        self.assertIn("return request waiting", str(caught.exception))
        self.assertEqual(self.employee.departure_date, LEFT_ON)

    def _leaver(self, name):
        employee = self._create_employee(name=name, hire_date=date(2026, 1, 1))
        employee.version_id.contract_date_start = date(2026, 1, 1)
        self.env['retail.departure'].with_user(self.hr).create({'line_ids': [(0, 0, {
            'employee_id': employee.id, 'departure_date': LEFT_ON,
            'reason_id': self.salary.id})]}).action_confirm()
        return employee
