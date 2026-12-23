"""The work regulation: a violation carries the penalty the
regulation names for it, harsher on repetition inside the month; HR approves; days of pay become a
deduction through the ordinary charge, so the legal monthly cap still holds."""
from datetime import date, timedelta
from itertools import count
from urllib.parse import unquote

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, tagged

_SERIAL = count(1)


@tagged('post_install', '-at_install')
class TestViolation(TransactionCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self.env['hr.department'].create({'name': "Violation Branch",
                                                        'parent_id': root.id})
        self.structure = self.env.ref('ar_payroll.structure_retail')
        self.employee = self._employee(wage=9000.0)
        self.hr = self._user_in('hr.group_hr_user', 'violation.hr')
        self.accountant_employee = self._employee()
        self.accountant = self._user_in('ar_payroll.group_branch_accountant', 'violation.accountant')
        self.accountant_employee.user_id = self.accountant
        self.Violation = self.env['retail.violation']

    def test_the_accountant_records_for_the_branchs_own_people_only(self):
        other = self.env['hr.department'].create({
            'name': "Violation Other Branch",
            'parent_id': self.env.ref('ar_hr.branches_department').id})
        stranger = self.env['hr.employee'].create({
            'name': "Violator Stranger", 'department_id': other.id,
            'private_phone': '01012345678', 'identification_id': '29901019777001'})
        self.assertTrue(self._violation('uniform', user=self.accountant))
        with self.assertRaises(AccessError):
            self._violation('uniform', user=self.accountant, employee_id=stranger.id)

    def test_a_branch_cannot_move_its_draft_to_another_branch_or_forge_its_author(self):
        """Review, a draft created in the branch was pointed at somebody in another,
        recorded "by" the General Manager and marked as raised by the system."""
        root = self.env.ref('ar_hr.branches_department')
        other = self.env['hr.department'].create({'name': "Violation Far Branch",
                                                  'parent_id': root.id})
        stranger = self.env['hr.employee'].create({
            'name': "Violator Far", 'department_id': other.id,
            'private_phone': '01012345678', 'identification_id': '29901019777002'})
        gm = self._user_in('ar_hr.group_ceo', 'violation.forged')
        violation = self._violation('uniform', user=self.accountant, recorded_by=gm.id,
                                    system_generated=True)
        self.assertEqual(violation.recorded_by, self.accountant)
        self.assertFalse(violation.system_generated)
        with self.assertRaises(AccessError):
            violation.with_user(self.accountant).write({'employee_id': stranger.id})
        with self.assertRaises(UserError):
            violation.with_user(self.accountant).write({'recorded_by': gm.id})

    def test_hr_tells_the_person_on_whatsapp_before_it_reaches_their_pay(self):
        """the chat opens with the message written, from HR's own name."""
        violation = self._violation('uniform')
        violation.with_user(self.hr).action_submit()
        action = violation.with_user(self.hr).action_retail_whatsapp_notice()
        self.assertTrue(action['url'].startswith('https://wa.me/201012345678?text='))
        text = unquote(action['url'].split('text=')[1])
        self.assertIn(self.hr.name, text)
        self.assertIn(str(violation.date), text)
        with self.assertRaises(UserError):
            violation.with_user(self.accountant).action_retail_whatsapp_notice()

    def _employee(self, wage=0.0):
        n = next(_SERIAL)
        employee = self.env['hr.employee'].create({
            'name': "Violator %s" % n, 'department_id': self.branch.id,
            'retail_insurance_status': 'uninsured', 'private_phone': '01012345678',
            'identification_id': '29901019%06d' % n,
        })
        if wage:
            employee.sudo().write({'wage': wage, 'contract_date_start': date(2024, 1, 1),
                                   'struct_id': self.structure.id})
        return employee

    def _user_in(self, group, login):
        return self.env['res.users'].create({
            'name': login, 'login': "%s.%s" % (login, next(_SERIAL)),
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref(group).id])],
        })

    def _violation(self, kind, day=date(2026, 8, 10), user=None, **values):
        Violation = self.Violation.with_user(user) if user else self.Violation
        return Violation.create({
            'employee_id': self.employee.id, 'violation_type': kind, 'date': day,
            'description': "Seen by the shift supervisor.", **values})

    def _approved(self, kind, day=date(2026, 8, 10)):
        violation = self._violation(kind, day)
        violation.with_user(self.hr).action_approve()
        return violation

    def test_a_penalty_over_a_day_is_hrs_alone(self):
        """It waited for the General Manager; HR approves its own work since
."""
        violation = self._violation('assault')
        violation.with_user(self.hr).action_approve()
        self.assertFalse(violation.gm_state)
        self.assertEqual(violation.state, 'approved')
        self.assertEqual(violation.charge_id.state, 'approved')

    def test_a_day_or_less_stays_hrs_alone(self):
        violation = self._violation('left_without_permission')
        violation.with_user(self.hr).action_approve()
        self.assertEqual(violation.state, 'approved')
        self.assertFalse(violation.gm_state)

    # ------------------------------------------------------------ the ladder

    def test_a_first_breach_of_the_chain_of_command_is_a_warning_the_second_a_quarter_day(self):
        first = self._approved('hierarchy')
        self.assertTrue(first.penalty_warning)
        self.assertEqual(first.penalty_days, 0.0)
        self.assertFalse(first.charge_id, "a warning costs nothing")

        second = self._approved('hierarchy', date(2026, 8, 12))
        self.assertEqual(second.occurrence, 2)
        self.assertEqual(second.penalty_days, 0.25)
        self.assertEqual(second.charge_id.state, 'approved')
        self.assertEqual(second.charge_id.reason_type, 'penalty')

    def test_repetition_counts_inside_the_financial_month_only(self):
        self._approved('hierarchy', date(2026, 8, 10))
        next_month = self._violation('hierarchy', date(2026, 8, 25))   # after the 20th
        self.assertEqual(next_month.occurrence, 1)

    def test_leaving_without_permission_costs_the_day_and_doubles(self):
        self.assertEqual(self._approved('left_without_permission').penalty_days, 1.0)
        self.assertEqual(self._approved('left_without_permission',
                                        date(2026, 8, 11)).penalty_days, 2.0)

    def test_assault_is_three_days_and_a_warning(self):
        violation = self._approved('assault')
        self.assertTrue(violation.penalty_warning)
        self.assertEqual(violation.penalty_days, 3.0)
        self.assertEqual(violation.charge_id.investigation_note, violation.description,
                         "above one day the description is the written investigation")

    def test_a_violation_the_regulation_leaves_open_takes_hrs_days(self):
        violation = self._violation('uniform', hr_days=0.5)
        self.assertTrue(violation.penalty_days_by_hr)
        violation.with_user(self.hr).action_approve()
        self.assertEqual(violation.penalty_days, 0.5)
        self.assertTrue(violation.charge_id)

    # ------------------------------------------------------------ who does what

    def test_the_branch_records_and_hr_approves(self):
        violation = self._violation('workplace', user=self.accountant)
        violation.action_submit()
        self.assertEqual(violation.state, 'to_approve')
        with self.assertRaises(UserError):
            violation.action_approve()
        violation.with_user(self.hr).action_approve()
        self.assertEqual(violation.state, 'approved')

    def test_the_branch_sees_days_not_money(self):
        Charge = self.env['retail.salary.charge'].with_user(self.accountant)
        field = Charge._fields['disciplinary_room_left']
        self.assertFalse(Charge._has_field_access(field, 'read'))
        violation = self._violation('assault', user=self.accountant)
        self.assertEqual(violation.penalty_summary.count('3'), 1)

    def test_a_refusal_needs_a_reason_and_withdraws_the_deduction(self):
        violation = self._approved('assault')
        with self.assertRaises(UserError):
            violation.with_user(self.hr).action_refuse()
        violation.refusal_reason = "The investigation cleared him."
        violation.with_user(self.hr).action_refuse()
        self.assertEqual(violation.charge_id.state, 'refused')

    # ------------------------------------------------------------ continuous absence

    def test_five_absent_days_in_a_row_raise_the_first_dismissal_warning(self):
        Day = self.env['retail.attendance.day'].sudo()
        today = date.today()
        start = today - timedelta(days=6)
        for i in range(6):
            day = start + timedelta(days=i)
            Day.create({'employee_id': self.employee.id, 'date': day,
                        'state': 'rest' if i == 2 else 'absent'})
        self.Violation._cron_continuous_absence()
        warnings = self.Violation.search([('employee_id', '=', self.employee.id),
                                          ('violation_type', '=', 'absence_5_days')])
        self.assertEqual(len(warnings), 1, "the rest day neither breaks nor extends the run")
        self.assertTrue(warnings.system_generated)
        self.Violation._cron_continuous_absence()
        self.assertEqual(self.Violation.search_count([
            ('employee_id', '=', self.employee.id), ('violation_type', '=', 'absence_5_days')]), 1,
            "running again does not warn twice for the same run")

    def test_a_leaver_takes_the_absence_warning_over_days_after_the_last_one(self):
        """Walked out, the run became a dismissal warning, then HR recorded the departure on the
        day before the first absence: the warning goes with the days, and the next run of the
        cron does not raise it again."""
        Day = self.env['retail.attendance.day'].sudo()
        start = date.today() - timedelta(days=6)
        for i in range(6):
            Day.create({'employee_id': self.employee.id, 'date': start + timedelta(days=i),
                        'state': 'absent'})
        self.Violation._cron_continuous_absence()
        warning = self.Violation.search([('employee_id', '=', self.employee.id),
                                         ('violation_type', '=', 'absence_5_days')])
        self.assertEqual(warning.state, 'to_approve')
        recorded = self._violation('hierarchy', day=start + timedelta(days=3))

        self.env['retail.departure'].create({'line_ids': [(0, 0, {
            'employee_id': self.employee.id, 'departure_date': start - timedelta(days=1),
            'reason_id': self.env.ref('hr.departure_resigned').id})]}).action_confirm()

        self.assertEqual(warning.state, 'refused')
        self.assertFalse(warning.charge_id)
        self.assertEqual(recorded.state, 'draft', "a person's own record is left to HR")
        self.Violation._cron_continuous_absence()
        self.assertEqual(self.Violation.search_count([
            ('employee_id', '=', self.employee.id), ('violation_type', '=', 'absence_5_days'),
            ('state', '!=', 'refused')]), 0)

    # ------------------------------------------------------------ clauses 22 and 28

    def test_the_uniform_is_charged_only_on_the_regulations_grounds(self):
        Charge = self.env['retail.salary.charge']
        values = {'employee_id': self.employee.id, 'charge_type': 'deduction',
                  'reason_type': 'uniform', 'reason': "Uniform", 'amount': 150.0,
                  'date': date(2026, 8, 10)}
        with self.assertRaises(ValidationError):
            Charge.create(values)
        self.employee.sudo().hire_date = date(2026, 1, 1)
        with self.assertRaises(ValidationError):
            Charge.create(dict(values, uniform_ground='left_early'))
        self.assertTrue(Charge.create(dict(values, uniform_ground='negligence')))

    def test_an_early_advance_is_flagged_not_refused(self):
        self.employee.sudo().hire_date = date(2026, 8, 1)
        advance = self.env['retail.salary.charge'].create({
            'employee_id': self.employee.id, 'charge_type': 'advance', 'reason_type': 'advance',
            'reason': "Advance", 'amount': 500.0, 'date': date(2026, 8, 10)})
        self.assertIn("Clause 28", advance.policy_note)

    # ------------------------------------------------------------ HR decides, not the branch

    def test_the_branch_has_violations_and_deductions_and_no_payroll_app(self):
        """the branch records violations, deductions and advances, and nothing
        else of payroll is theirs -- the two screens sit in an app of their own."""
        menus = self.env['ir.ui.menu'].with_user(self.accountant).load_menus(False)
        self.assertNotIn(self.env.ref('payroll.payroll_menu_root').id, menus['root']['children'])
        root = self.env.ref('ar_payroll.menu_deductions_root').id
        self.assertIn(root, menus['root']['children'])
        self.assertEqual(set(menus[root]['children']), {
            self.env.ref('ar_payroll.menu_violation').id,
            self.env.ref('ar_payroll.menu_salary_charge').id})

    def test_the_branch_cannot_approve_its_own_violation_or_change_one_with_hr(self):
        violation = self._violation('hierarchy', user=self.accountant)

        with self.assertRaises(UserError):
            violation.with_user(self.accountant).write({'state': 'approved'})

        violation.with_user(self.accountant).action_submit()
        with self.assertRaises(UserError):
            violation.with_user(self.accountant).write({'description': "Changed after submitting."})
        self.assertEqual(violation.state, 'to_approve')

    def test_the_branch_cannot_create_a_violation_already_decided(self):
        """write kept a branch from deciding its own violation; create let it make one decided,
        raising the count that escalates the next real penalty."""
        for values in ({'state': 'approved'}, {'state': 'refused'}, {'hr_days': 3.0}):
            with self.subTest(values=values), self.assertRaises(UserError):
                self._violation('hierarchy', user=self.accountant, **values)
        violation = self.Violation.with_user(self.accountant).with_context(
            default_state='approved', default_hr_days=3.0).create({
                'employee_id': self.employee.id, 'violation_type': 'hierarchy',
                'date': date(2026, 8, 10), 'description': "Seen by the shift supervisor."})
        self.assertEqual((violation.state, violation.hr_days), ('draft', 0.0))

    def test_the_branch_cannot_send_a_violation_to_the_gm_itself(self):
        """Approved by the General Manager, a violation is applied as whoever asked: a branch that
        named an HR officer there would have had its deduction signed in that officer's name."""
        forged = {'gm_state': 'pending', 'gm_approver': 'gm', 'gm_requested_by_id': self.hr.id}
        with self.assertRaises(UserError):
            self._violation('hierarchy', user=self.accountant, **forged)
        violation = self._violation('hierarchy', user=self.accountant)
        with self.assertRaises(UserError):
            violation.with_user(self.accountant).write(forged)
        self.assertFalse(violation.gm_state)

    def test_a_refused_violation_is_reopened_by_hr_only(self):
        violation = self._violation('hierarchy', user=self.accountant)
        violation.with_user(self.accountant).action_submit()
        violation.with_user(self.hr).refusal_reason = "Not what happened."
        violation.with_user(self.hr).action_refuse()

        with self.assertRaises(UserError):
            violation.with_user(self.accountant).action_reset_to_draft()
        violation.with_user(self.hr).action_reset_to_draft()
        self.assertEqual(violation.state, 'draft')

    def test_a_violation_waiting_for_the_gm_is_not_sent_back_to_draft(self):
        violation = self._violation('hierarchy', user=self.accountant)
        violation.with_user(self.accountant).action_submit()
        violation.sudo().write({'gm_state': 'pending', 'gm_approver': 'gm',
                                'gm_requested_by_id': self.hr.id})

        with self.assertRaises(UserError):
            violation.with_user(self.accountant).action_reset_to_draft()
        self.assertEqual(violation.state, 'to_approve')

    def test_the_gm_approving_key_does_not_make_the_branch_hr(self):
        """The key marked the General Manager's approval being applied, and any client sends it:
        a branch approved its own violation, raising the count that escalates the next one."""
        forged = {'retail_gm_approving': True}
        violation = self._violation('left_without_permission', user=self.accountant)
        as_branch = violation.with_user(self.accountant).with_context(**forged)
        with self.assertRaises(UserError):
            as_branch.action_approve()
        with self.assertRaises(UserError):
            as_branch.write({'state': 'approved'})
        with self.assertRaises(UserError):
            as_branch.write({'hr_days': 3.0})
        self.assertEqual(violation.state, 'draft')
        self.assertFalse(violation.sudo().charge_id)

    # ------------------------------------------------------------ the branch never reads the wage

    def test_the_branch_cannot_read_a_penalty_in_days_of_pay(self):
        """A penalty in days of pay costs days x the daily wage, so its amount over its days is the
        salary. The branch reads the violation and its days, never the
        deduction it raised."""
        self._approved('left_without_permission')
        Charge = self.env['retail.salary.charge']
        charge = Charge.search([('employee_id', '=', self.employee.id),
                                ('reason_type', '=', 'penalty')])
        self.assertTrue(charge.wage_derived)
        self.assertNotIn('.', charge.name, "the name carries no amount")

        self.assertFalse(Charge.with_user(self.accountant).search(
            [('employee_id', '=', self.employee.id)]))
        violation = self.Violation.with_user(self.accountant).search(
            [('employee_id', '=', self.employee.id)])
        self.assertTrue(violation, "the branch still reads its own violation")
        self.assertTrue(violation.penalty_days)
        with self.assertRaises(AccessError):
            violation.charge_id

    def test_a_deduction_the_branch_typed_in_stays_with_the_branch(self):
        charge = self.env['retail.salary.charge'].create({
            'employee_id': self.employee.id, 'charge_type': 'deduction',
            'reason_type': 'cashier_shortage', 'reason': "Till short.", 'amount': 120.0,
            'date': date(2026, 8, 10)})
        self.assertFalse(charge.wage_derived)
        self.assertIn('120.00', charge.name)
        self.assertEqual(self.env['retail.salary.charge'].with_user(self.accountant).search(
            [('id', '=', charge.id)]), charge)
