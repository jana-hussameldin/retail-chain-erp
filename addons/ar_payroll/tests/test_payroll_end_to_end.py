"""The payslip from the employee's file to the net, three real cases worked out by hand.

The financial month is 21 August to 20 September 2026, 31 days. The wage is paid over a 30-day
month whatever its length, so the daily wage is the monthly wage over 30
and a full month is 30 days. Every expected figure below is written as the arithmetic a payroll
clerk would do on paper, not copied from what the code produced.
"""
from datetime import date, timedelta
from itertools import count
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from odoo.addons.ar_payroll.models.retail_payroll_law import (
    INSURANCE_DEFAULTS, INSURANCE_PARAM, annual_income_tax, monthly_income_tax,
)

_SERIAL = count(1)
MONTH_FROM, MONTH_TO = date(2026, 8, 21), date(2026, 9, 20)


@tagged('post_install', '-at_install')
class PayrollCase(TransactionCase):

    def setUp(self):
        super().setUp()
        self.calendar = self.env['resource.calendar'].create({
            'name': "Six-Day Branch Week",
            'attendance_ids': [(5, 0, 0)] + [
                (0, 0, {'name': "Day %s" % dow, 'dayofweek': str(dow),
                        'hour_from': 9.0, 'hour_to': 18.0})
                for dow in (5, 6, 0, 1, 2, 3)],   # Saturday to Thursday
        })
        self.branch = self.env['hr.department'].create({
            'name': "Payroll E2E Branch",
            'parent_id': self.env.ref('ar_hr.branches_department').id})
        self.permanent = self.env.ref('hr.contract_type_permanent')
        self.Day = self.env['retail.attendance.day']
        self.Charge = self.env['retail.salary.charge']
        # Both are the accountant's to tick on the live database. A test that read them as they
        # stand would go red the day one is ticked, with the code unchanged; the tests that are
        # about a switch turn it on themselves.
        self.env.company.root_id.sudo().write({
            'retail_tax_gross_up': False, 'retail_require_closed_month': False})
        # The same for the social insurance figures, HR's to change: the tests run on the
        # defaults, and the ones about the settings set them themselves.
        self.env['ir.config_parameter'].sudo().search(
            [('key', 'in', [INSURANCE_PARAM % key for key in INSURANCE_DEFAULTS])]).unlink()

    def _close_attendance(self, department=None):
        """The month's attendance closed for this test's branch: a run makes no payslip for a
        branch whose month is still open. Scoped to the branch, so the
        rest of the database's days in the same weeks are not locked."""
        return self.env['retail.attendance.month.close'].sudo().create({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO,
            'department_id': (department or self.branch).id, 'state': 'closed'})

    def _employee(self, wage, start=date(2024, 1, 1), insured=False, insurance_wage=0.0,
                  transport=0.0):
        n = next(_SERIAL)
        employee = self.env['hr.employee'].create({
            'name': "Payroll Person %s" % n,
            'private_phone': '01012345678',
            'identification_id': '29901019%06d' % n,
            'department_id': self.branch.id,
            'resource_calendar_id': self.calendar.id,
            'retail_insurance_status': 'insured' if insured else 'uninsured',
            'hire_date': start,
        })
        # Deliberately NOT setting struct_id: the structure has to reach the contract on its own.
        employee.version_id.sudo().write({
            'wage': wage, 'contract_date_start': start,
            'contract_type_id': self.permanent.id,
            'resource_calendar_id': self.calendar.id,
            'retail_insurance_wage': insurance_wage,
            'retail_transport_allowance': transport,
        })
        return employee

    def _payslip(self, employee, date_from=MONTH_FROM, date_to=MONTH_TO):
        return self.env['hr.payslip'].create({
            'employee_id': employee.id, 'date_from': date_from, 'date_to': date_to})

    @staticmethod
    def _tax_in_the_ten_percent_band(monthly_taxable):
        """A month's tax while the year stays under 55,000 after the exemption: 10% of what the
        year has above the 40,000 zero band, a twelfth of it withheld."""
        year = monthly_taxable * 12 - 20000.0
        assert year <= 55000.0
        return round(max(year - 40000.0, 0.0) * 0.10 / 12, 2)

    @staticmethod
    def _lines(payslip):
        return {line.code: line.total for line in payslip.line_ids}

    def _day(self, employee, day, state, deduction_days=0.0, missing_punch=False):
        return self.Day.create({
            'employee_id': employee.id, 'date': day, 'state': state,
            'deduction_days': deduction_days, 'missing_punch': missing_punch})


@tagged('post_install', '-at_install')
class TestThreePayslips(PayrollCase):

    def test_a_month_is_thirty_days_whatever_its_length(self):
        """31 days here, 28 from 21 February to 20 March 2027: both are the whole wage, and a day
        is the wage over 30 in both -- not over the 26 working days the schedule has."""
        employee = self._employee(wage=6000.0)

        long_month = self._payslip(employee)
        short_month = self._payslip(employee, date(2027, 2, 21), date(2027, 3, 20))

        for payslip in (long_month, short_month):
            with self.subTest(days=(payslip.date_to - payslip.date_from).days + 1):
                self.assertEqual((payslip.retail_cycle_working_days,
                                  payslip.retail_paid_working_days), (30, 30))
                self.assertAlmostEqual(payslip.retail_daily_rate, 200.0)
                self.assertAlmostEqual(self._lines(payslip)['BASIC'], 6000.0)

    def test_insured_employee_who_started_mid_month(self):
        """Started 3 September: 3 to 20 September is 18 calendar days, Fridays included, so 18
        days are paid out of 30, the transport allowance the same."""
        employee = self._employee(wage=7800.0, start=date(2026, 9, 3), insured=True,
                                  insurance_wage=5000.0, transport=300.0)

        payslip = self._payslip(employee)
        lines = self._lines(payslip)

        daily = 7800.0 / 30                      # 260.00
        basic = daily * 18                       # 4,680.00
        transport = 300.0 / 30 * 18              # 180.00
        gross = basic + transport                # 4,860.00
        insurance = 5000.0 * 0.11                # 550.00
        employer = 5000.0 * 0.1875               # 937.50
        annual = (gross - insurance) * 12 - 20000.0   # 31,720 -- inside the zero band
        self.assertEqual(annual_income_tax(annual), 0.0)
        net = gross - insurance                  # 4,310.00

        self.assertEqual(payslip.retail_paid_working_days, 18)
        self.assertAlmostEqual(lines['BASIC'], basic)
        self.assertAlmostEqual(lines['TRANSPORT'], transport)
        self.assertAlmostEqual(lines['GROSS'], gross)
        self.assertAlmostEqual(lines['SIEE'], -insurance)
        self.assertAlmostEqual(lines['SIER'], employer)
        self.assertNotIn('TAX', lines)
        self.assertAlmostEqual(lines['NET'], net)
        self.assertEqual(payslip.retail_contract_type_id, self.permanent)

    def test_uninsured_employee_on_a_full_month_pays_tax_by_bracket(self):
        employee = self._employee(wage=26000.0)

        payslip = self._payslip(employee)
        lines = self._lines(payslip)

        annual = 26000.0 * 12 - 20000.0          # 292,000
        tax_year = (0.0 * 40000 + 0.10 * 15000 + 0.15 * 15000 + 0.20 * 130000
                    + 0.225 * (292000 - 200000))  # 50,450
        tax = round(tax_year / 12, 2)             # 4,204.17
        self.assertAlmostEqual(tax, 4204.17)

        self.assertAlmostEqual(lines['BASIC'], 26000.0)
        self.assertNotIn('SIEE', lines)
        self.assertNotIn('SIER', lines)
        self.assertAlmostEqual(lines['TAX'], tax, "shown for information, positive like SIER")
        self.assertAlmostEqual(lines['NET'], 26000.0, "tax never reduces net -- the company bears it")

    def test_late_absent_and_forgotten_punch_each_on_its_own_line(self):
        """Daily wage 200. One absence (1.5 days), one late day at a quarter, one forgotten
        punch at a half, one warning that costs nothing, and a 100 penalty the accountant
        recorded. Insured on 2,000, which is under the 2026 minimum of 2,700."""
        employee = self._employee(wage=6000.0, insured=True, insurance_wage=2000.0)
        self._day(employee, date(2026, 8, 24), 'absent', 1.5)
        self._day(employee, date(2026, 8, 25), 'deduction', 0.25)
        self._day(employee, date(2026, 8, 26), 'deduction', 0.5, missing_punch=True)
        self._day(employee, date(2026, 8, 27), 'warning', 0.0)
        # Outside the month: must not count.
        self._day(employee, date(2026, 8, 20), 'absent', 1.5)
        penalty = self.Charge.create({
            'employee_id': employee.id, 'charge_type': 'deduction', 'reason_type': 'penalty',
            'reason': "Left the till open.", 'amount': 100.0, 'date': date(2026, 9, 1)})
        penalty.state = 'approved'

        payslip = self._payslip(employee)
        lines = self._lines(payslip)

        daily = 6000.0 / 30                      # 200
        absence = 1.5 * daily                    # 300
        late = 0.25 * daily                      # 50
        missing = 0.5 * daily                    # 100
        insurance = 2700.0 * 0.11                # 297 -- the minimum, not 2,000
        deductions = absence + late + missing + 100.0 + insurance

        self.assertAlmostEqual(lines['ABS'], -absence)
        self.assertAlmostEqual(lines['LATE'], -late)
        self.assertAlmostEqual(lines['MISSP'], -missing)
        self.assertAlmostEqual(lines['PEN'], -100.0)
        self.assertAlmostEqual(lines['SIEE'], -insurance)
        self.assertAlmostEqual(lines['SIER'], 2700.0 * 0.1875)
        self.assertNotIn('CAP', lines)
        self.assertAlmostEqual(lines['NET'], 6000.0 - deductions)


@tagged('post_install', '-at_install')
class TestPayslipRules(PayrollCase):

    def test_penalties_above_five_days_wage_are_given_back(self):
        """Twelve half-day lateness deductions = 6 days of penalty against a 5-day cap."""
        employee = self._employee(wage=6000.0)            # 200 a day
        for offset in range(12):
            self._day(employee, MONTH_FROM + timedelta(days=1 + offset), 'deduction', 0.5)

        lines = self._lines(self._payslip(employee))

        self.assertAlmostEqual(lines['LATE'], -1200.0)
        self.assertAlmostEqual(lines['CAP'], 200.0)       # 1,200 - 5 x 200
        # 5,000 a month is 40,000 a year after the exemption: still inside the zero band.
        self.assertNotIn('TAX', lines)
        self.assertAlmostEqual(lines['NET'], 6000.0 - 1000.0)

    def test_only_the_half_day_penalty_of_an_absence_counts_toward_the_cap(self):
        employee = self._employee(wage=6000.0)
        for offset in range(8):                            # 8 x 0.5 = 4 penalty days
            self._day(employee, MONTH_FROM + timedelta(days=1 + offset), 'absent', 1.5)

        lines = self._lines(self._payslip(employee))

        self.assertAlmostEqual(lines['ABS'], -8 * 1.5 * 200.0)
        self.assertNotIn('CAP', lines)

    def test_an_advance_is_repaid_one_instalment_per_month(self):
        employee = self._employee(wage=10400.0)
        advance = self.Charge.create({
            'employee_id': employee.id, 'charge_type': 'advance', 'reason_type': 'advance',
            'reason': "School fees.", 'amount': 1000.0, 'date': date(2026, 9, 1),
            'installment_count': 2})
        advance.state = 'approved'

        first = self._payslip(employee)
        self.assertAlmostEqual(self._lines(first)['ADV'], -500.0)
        first.action_payslip_done()
        self.assertAlmostEqual(advance.residual, 500.0)
        self.assertEqual(advance.state, 'approved')

        second = self._payslip(employee, date(2026, 9, 21), date(2026, 10, 20))
        self.assertAlmostEqual(self._lines(second)['ADV'], -500.0)
        second.action_payslip_done()
        self.assertAlmostEqual(advance.residual, 0.0)
        self.assertEqual(advance.state, 'posted')

        third = self._payslip(employee, date(2026, 10, 21), date(2026, 11, 20))
        self.assertNotIn('ADV', self._lines(third))

    def test_nothing_from_last_month_reaches_this_one(self):
        employee = self._employee(wage=5200.0)
        self._day(employee, date(2026, 8, 19), 'absent', 1.5)
        charge = self.Charge.create({
            'employee_id': employee.id, 'charge_type': 'deduction',
            'reason_type': 'cashier_shortage', 'reason': "Short.", 'amount': 50.0,
            'date': date(2026, 8, 20)})
        charge.state = 'approved'

        lines = self._lines(self._payslip(employee))

        self.assertNotIn('ABS', lines)
        self.assertNotIn('PEN', lines)
        self.assertAlmostEqual(lines['NET'], 5200.0, "tax never reduces net -- the company bears it")

    def test_hr_waiving_a_day_takes_it_off_the_open_payslip_and_records_why(self):
        employee = self._employee(wage=6000.0)
        day = self._day(employee, date(2026, 8, 25), 'deduction', 0.5)
        payslip = self._payslip(employee)
        self.assertAlmostEqual(self._lines(payslip)['LATE'], -100.0)

        wizard = self.env['retail.deduction.waive.wizard'].create(
            {'day_id': day.id, 'reason': "The branch terminal was down that morning."})
        wizard.action_waive()

        self.assertNotIn('LATE', self._lines(payslip))
        waiver = self.env['retail.deduction.waiver'].search([('day_id', '=', day.id)])
        self.assertEqual(waiver.reason, "The branch terminal was down that morning.")
        self.assertEqual(waiver.waived_by, self.env.user)
        self.assertEqual(waiver.days_waived, 0.5)
        self.assertEqual(day.deduction_days, 0.5, "the rule's own verdict stays on the day")

    def test_an_hr_waiver_takes_effect_at_once_and_the_general_manager_is_told(self):
        """HR's correction reaches the payslip the moment it is made and the
        General Manager is told rather than asked; refusing one puts the deduction back."""
        employee = self._employee(wage=6000.0)
        day = self._day(employee, date(2026, 8, 25), 'deduction', 0.5)
        payslip = self._payslip(employee)
        hr_user = self._user_in('hr.group_hr_user', 'rc_waiver_gm_hr')
        gm = self._user_in('ar_hr.group_ceo', 'rc_waiver_gm_gm')
        Users = type(self.env['res.users'])

        with patch.object(Users, '_retail_tell_general_manager') as told:
            self.env['retail.deduction.waive.wizard'].with_user(hr_user).create(
                {'day_id': day.id, 'reason': "The terminal was down."}).action_waive()
        waiver = self.env['retail.deduction.waiver'].search([('day_id', '=', day.id)])

        self.assertEqual(waiver.state, 'confirmed')
        self.assertEqual(told.call_count, 1, "he is told, not asked")
        self.assertNotIn('LATE', self._lines(payslip), "the correction does not wait for him")
        # Since HR decides waivers too, never on its own deduction; the General Manager, who may
        # still do anything HR does, refuses one as before.
        with self.assertRaises(UserError):
            waiver.with_user(self._user_in('base.group_user', 'rc_waiver_gm_staff')).action_refuse()

        action = waiver.with_user(gm).action_refuse()
        Wizard = self.env['retail.gm.refuse.wizard'].with_user(gm)
        Wizard.browse(action['res_id']).write({'note': "The terminal log says otherwise."})
        Wizard.browse(action['res_id']).action_refuse()

        self.assertEqual(waiver.state, 'refused')
        self.assertEqual(waiver.decided_by_id, gm)
        self.assertAlmostEqual(self._lines(payslip)['LATE'], -100.0,
                               msg="his refusal is what puts the deduction back")

    def test_hr_confirms_a_payslip_and_one_sent_for_approval_waits_for_hr(self):
        """payslips were paid once the General Manager approved them. Since
        HR's Confirm pays it; one sent by somebody who does not decide HR's work --
        here a reader holding HR's group only to watch -- waits for HR, and refused it goes back
        with the note."""
        if not self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False):
            self.skipTest("retail_dashboard is not installed, so nobody is watch-only")
        hr_user = self._user_in('hr.group_hr_user', 'rc_gm_slip_hr')
        payroll = self._user_in('hr.group_hr_user', 'rc_gm_slip_watch')
        payroll.group_ids = [(4, self.env.ref('retail_dashboard.group_watch_only').id)]

        mine = self._payslip(self._employee(wage=5200.0))
        mine.with_user(hr_user).action_payslip_done()
        self.assertEqual(mine.state, 'done', "HR pays it alone")
        self.assertFalse(mine.retail_gm_state)

        payslip = self._payslip(self._employee(wage=5200.0))
        payslip.with_user(payroll).action_payslip_done()
        self.assertNotEqual(payslip.state, 'done')
        self.assertEqual(payslip.retail_gm_state, 'pending')
        self.assertIn('payslips_to_approve', [t['key'] for t in self.env[
            'retail.task.board'].with_user(hr_user).fetch_tasks()])

        action = payslip.with_user(hr_user).action_retail_gm_refuse()
        self.env['retail.gm.refuse.wizard'].with_user(hr_user).browse(
            action['res_id']).write({'note': "Check the transport line first."})
        self.env['retail.gm.refuse.wizard'].with_user(hr_user).browse(
            action['res_id']).action_refuse()
        self.assertEqual(payslip.retail_gm_state, 'refused')
        self.assertEqual(payslip.retail_gm_note, "Check the transport line first.")

        payslip.with_user(payroll).action_payslip_done()
        payslip.with_user(hr_user).action_retail_gm_approve()
        self.assertEqual(payslip.state, 'done')
        self.assertEqual(payslip.retail_gm_state, 'approved')

    def test_hr_changes_a_wage_at_once_and_it_is_on_record(self):
        """changing a wage waited for the General Manager. Since
        HR changes it at once, and the change is kept."""
        employee = self._employee(wage=5200.0)
        hr_user = self._user_in('hr.group_hr_user', 'rc_wage_gm_hr')
        version = employee.sudo().version_id

        version.with_user(hr_user).write({'wage': 6000.0})

        self.assertEqual(version.wage, 6000.0)
        change = self.env['retail.wage.change'].search([('version_id', '=', version.id)])
        self.assertEqual((change.old_wage, change.new_wage, change.gm_state),
                         (5200.0, 6000.0, 'approved'))

    def test_the_general_manager_s_buttons_are_on_the_waivers_list(self):
        """A second list view under the same id, loaded after this one, replaced it with a bare
        copy: the General Manager lost Confirm and Refuse on the list he decides from."""
        arch = self.env.ref('ar_payroll.view_deduction_waiver_list').arch
        for name in ('action_confirm', 'action_refuse', 'state', 'waived_on'):
            self.assertIn(name, arch)

    def test_a_waiver_needs_a_reason_and_cannot_touch_a_confirmed_payslip(self):
        employee = self._employee(wage=5200.0)
        day = self._day(employee, date(2026, 8, 25), 'deduction', 0.5)
        with self.assertRaises(UserError):
            self.env['retail.deduction.waiver'].create({'day_id': day.id, 'reason': " "})

        payslip = self._payslip(employee)
        payslip.action_payslip_done()
        with self.assertRaises(UserError):
            self.env['retail.deduction.waiver'].create(
                {'day_id': day.id, 'reason': "Too late."})

    def test_a_deduction_line_opens_every_warning_and_violation_behind_it(self):
        employee = self._employee(wage=6000.0)
        self._day(employee, date(2026, 8, 25), 'warning', 0.0)
        self._day(employee, date(2026, 8, 26), 'deduction', 0.25)
        self._day(employee, date(2026, 8, 27), 'deduction', 0.5, missing_punch=True)
        payslip = self._payslip(employee)
        line = payslip.line_ids.filtered(lambda l: l.code == 'LATE')

        action = line.action_retail_details()
        detail = self.env[action['res_model']].browse(action['res_id'])
        days = detail.day_ids.with_context(action['context'])

        self.assertEqual(len(days), 2, "the warning and the deduction, not the forgotten punch")
        self.assertEqual(sum(days.mapped('retail_deduction_amount')), 50.0)
        self.assertEqual(detail.legal_reference, line.retail_legal_reference)
        self.assertIn('138-143', detail.legal_reference)

    def test_the_detail_shows_what_the_payslip_carries_after_a_waiver(self):
        """a deduction waived from the detail screen kept the old figure at the
        head of the screen. Recomputing the payslip replaces its lines; the figure follows."""
        employee = self._employee(wage=6000.0)
        waived = self._day(employee, date(2026, 8, 25), 'deduction', 0.5)
        self._day(employee, date(2026, 8, 26), 'deduction', 0.25)
        payslip = self._payslip(employee)
        line = payslip.line_ids.filtered(lambda l: l.code == 'LATE')
        action = line.action_retail_details()
        detail = self.env[action['res_model']].browse(action['res_id'])
        self.assertAlmostEqual(detail.total, -150.0)

        self.env['retail.deduction.waive.wizard'].create(
            {'day_id': waived.id, 'reason': "The terminal was down."}).action_waive()
        detail.invalidate_recordset()
        self.assertFalse(line.exists(), "the recompute replaced the line the screen opened on")
        self.assertAlmostEqual(detail.total, -50.0)
        self.assertEqual(detail.payslip_id, payslip)

    def test_the_lateness_detail_reads_the_permission_balance_before_the_deductions(self):
        """Owner's rule: the balance is read first, the days it covered at zero cost
        second, the days that actually cost money third."""
        employee = self._employee(wage=5200.0)
        self.env['retail.branch.policy'].create({'department_id': self.branch.id})
        covered = self._day(employee, date(2026, 8, 22), 'permission', 0.0)
        covered.write({'permission_used': True, 'permission_minutes_charged': 60,
                       'permission_balance_left': 180})
        self._day(employee, date(2026, 8, 25), 'warning', 0.0)
        deducted = self._day(employee, date(2026, 8, 26), 'deduction', 0.25)
        payslip = self._payslip(employee)
        line = payslip.line_ids.filtered(lambda l: l.code == 'LATE')

        action = line.action_retail_details()
        detail = self.env[action['res_model']].browse(action['res_id'])

        self.assertTrue(detail.show_permission_summary)
        self.assertEqual(detail.permission_balance_minutes, 240)
        self.assertEqual(detail.permission_used_minutes, 60)
        self.assertEqual(detail.permission_left_minutes, 180)
        self.assertEqual(detail.permission_day_ids, covered)
        self.assertEqual(set(detail.day_ids.ids), {deducted.id} | set(
            self.Day.search([('employee_id', '=', employee.id), ('state', '=', 'warning')]).ids))

    def test_the_lateness_detail_counts_no_permission_on_an_unconfirmed_roster(self):
        """The slip reads the balance the way the day engine and the employee card do."""
        employee = self._employee(wage=5200.0)
        self.env['retail.branch.policy'].create({'department_id': self.branch.id})
        confirmed = self._day(employee, date(2026, 8, 22), 'permission', 0.0)
        confirmed.write({'permission_used': True, 'permission_minutes_charged': 60})
        unconfirmed = self._day(employee, date(2026, 8, 23), 'permission', 0.0)
        unconfirmed.write({'permission_used': True, 'permission_minutes_charged': 90,
                           'roster_unapproved': True})
        self._day(employee, date(2026, 8, 26), 'deduction', 0.25)
        payslip = self._payslip(employee)
        line = payslip.line_ids.filtered(lambda l: l.code == 'LATE')

        action = line.action_retail_details()
        detail = self.env[action['res_model']].browse(action['res_id'])

        self.assertEqual(detail.permission_used_minutes, 60)
        self.assertEqual(detail.permission_left_minutes, 180)
        self.assertEqual(
            detail.permission_used_minutes,
            self.Day._permission_minutes_used_in_month(employee, date(2026, 8, 31),
                                                       include_day=True))

    def test_lines_other_than_lateness_never_show_the_permission_summary(self):
        employee = self._employee(wage=5200.0)
        self._day(employee, date(2026, 8, 25), 'absent', 1.5)
        payslip = self._payslip(employee)
        line = payslip.line_ids.filtered(lambda l: l.code == 'ABS')

        action = line.action_retail_details()
        detail = self.env[action['res_model']].browse(action['res_id'])

        self.assertFalse(detail.show_permission_summary)
        self.assertFalse(detail.permission_day_ids)

    # ------------------------------------------------------------------ excluding a line by hand

    def test_tax_can_no_longer_be_excluded_since_it_never_reduces_net(self):
        """Owner's rule: tax stopped being a deduction from net at all, so the
        exclusion mechanism -- built for a figure that had no record of its own to refuse -- has
        nothing left to do for it."""
        employee = self._employee(wage=26000.0)
        payslip = self._payslip(employee)
        self.assertGreater(self._lines(payslip)['TAX'], 0, "a real tax line, just not a deduction")

        with self.assertRaises(UserError):
            self.env['retail.payslip.line.exclusion'].create({
                'payslip_id': payslip.id, 'code': 'TAX', 'reason': "Trying anyway"})

    def test_hr_excluding_insurance_zeroes_it_and_adds_it_back_to_the_net(self):
        employee = self._employee(wage=26000.0, insured=True, insurance_wage=26000.0)
        payslip = self._payslip(employee)
        before = self._lines(payslip)
        self.assertLess(before['SIEE'], 0, "there is a real insurance line to exclude")

        self.env['retail.payslip.line.exclusion'].create({
            'payslip_id': payslip.id, 'code': 'SIEE',
            'reason': "Correcting an error carried from last month."})

        after = self._lines(payslip)
        self.assertEqual(after.get('SIEE', 0.0), 0.0)
        self.assertAlmostEqual(after['NET'], before['NET'] - before['SIEE'])

    def test_excluding_insurance_does_not_touch_the_tax_figure(self):
        """Owner's rule: only the excluded line moves. Nothing else does."""
        employee = self._employee(wage=26000.0, insured=True, insurance_wage=26000.0)
        payslip = self._payslip(employee)
        before = self._lines(payslip)
        self.assertLess(before['SIEE'], 0, "there is a real insurance line to exclude")
        self.assertGreater(before['TAX'], 0, "and a real tax line that must not move")

        self.env['retail.payslip.line.exclusion'].create({
            'payslip_id': payslip.id, 'code': 'SIEE', 'reason': "Test"})

        after = self._lines(payslip)
        self.assertEqual(after.get('SIEE', 0.0), 0.0)
        self.assertEqual(after['TAX'], before['TAX'])
        self.assertAlmostEqual(after['NET'], before['NET'] - before['SIEE'])

    def test_excluding_a_line_needs_a_reason_and_hr(self):
        employee = self._employee(wage=26000.0, insured=True, insurance_wage=26000.0)
        payslip = self._payslip(employee)
        with self.assertRaises(UserError):
            self.env['retail.payslip.line.exclusion'].create(
                {'payslip_id': payslip.id, 'code': 'SIEE', 'reason': " "})

        stranger = self.env['res.users'].create({'name': "No HR", 'login': 'rc_excl_no_hr'})
        with self.assertRaises(UserError):
            self.env['retail.payslip.line.exclusion'].with_user(stranger).create(
                {'payslip_id': payslip.id, 'code': 'SIEE', 'reason': "Trying anyway"})

    def test_a_code_this_payslip_does_not_compute_is_refused(self):
        employee = self._employee(wage=26000.0)
        payslip = self._payslip(employee)
        with self.assertRaises(UserError):
            self.env['retail.payslip.line.exclusion'].create(
                {'payslip_id': payslip.id, 'code': 'NOT_A_REAL_CODE', 'reason': "Test"})

    def test_a_confirmed_payslips_lines_cannot_be_excluded(self):
        employee = self._employee(wage=26000.0, insured=True, insurance_wage=26000.0)
        payslip = self._payslip(employee)
        payslip.action_payslip_done()
        with self.assertRaises(UserError):
            self.env['retail.payslip.line.exclusion'].create(
                {'payslip_id': payslip.id, 'code': 'SIEE', 'reason': "Too late"})

    def test_an_exclusion_survives_a_recompute(self):
        employee = self._employee(wage=26000.0, insured=True, insurance_wage=26000.0)
        payslip = self._payslip(employee)
        self.env['retail.payslip.line.exclusion'].create({
            'payslip_id': payslip.id, 'code': 'SIEE', 'reason': "Test"})

        payslip.compute_sheet()

        self.assertEqual(self._lines(payslip).get('SIEE', 0.0), 0.0)

    def test_an_exclusion_cannot_be_edited_or_deleted_by_hand(self):
        """unlink keeps a su escape hatch, the same as a deduction waiver's -- for a genuine
        correction script, never for a person in the interface, so this checks it the way an HR
        user actually would: not as the superuser the test runner defaults to."""
        employee = self._employee(wage=26000.0, insured=True, insurance_wage=26000.0)
        payslip = self._payslip(employee)
        exclusion = self.env['retail.payslip.line.exclusion'].create({
            'payslip_id': payslip.id, 'code': 'SIEE', 'reason': "Test"})
        hr_user = self._user_in('hr.group_hr_user', 'rc_excl_hr_user')

        # AccessError from the access-rights table (no write/unlink for anybody, HR included) is the
        # first line; the UserError inside write/unlink themselves is the second, for a sudo call
        # that bypassed the first. Either is the record staying immutable.
        with self.assertRaises(Exception):
            exclusion.with_user(hr_user).write({'reason': "Changed my mind"})
        with self.assertRaises(Exception):
            exclusion.with_user(hr_user).unlink()

    def _user_in(self, group, login):
        return self.env['res.users'].create({
            'name': login, 'login': login,
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id, self.env.ref(group).id])],
        })

    def test_the_penalties_line_opens_the_entries_behind_it(self):
        employee = self._employee(wage=5200.0)
        charge = self.Charge.create({
            'employee_id': employee.id, 'charge_type': 'deduction', 'reason_type': 'penalty',
            'reason': "Left the till open.", 'amount': 100.0, 'date': date(2026, 9, 1)})
        charge.state = 'approved'
        payslip = self._payslip(employee)

        action = payslip.line_ids.filtered(lambda l: l.code == 'PEN').action_retail_details()

        self.assertEqual(self.env[action['res_model']].browse(action['res_id']).charge_ids,
                         charge)

    def test_manual_adjustments_with_their_reasons(self):
        employee = self._employee(wage=5200.0)
        payslip = self._payslip(employee)
        payslip.write({'retail_adjustment_ids': [
            (0, 0, {'kind': 'addition', 'amount': 200.0, 'reason': "Inventory night."}),
            (0, 0, {'kind': 'deduction', 'amount': 80.0, 'reason': "Uniform replacement."})]})

        lines = self._lines(payslip)

        self.assertAlmostEqual(lines['ADJ_ADD'], 200.0)
        self.assertAlmostEqual(lines['ADJ_DED'], -80.0)
        self.assertAlmostEqual(lines['GROSS'], 5400.0)
        tax = self._tax_in_the_ten_percent_band(5400.0 - 80.0)   # 32.00
        self.assertAlmostEqual(lines['TAX'], tax, "shown for information, positive like SIER")
        self.assertAlmostEqual(lines['NET'], 5400.0 - 80.0, "tax never reduces net")

    def test_insurance_can_be_switched_on_for_the_month_on_the_payslip(self):
        employee = self._employee(wage=5200.0, insured=False, insurance_wage=4000.0)
        payslip = self._payslip(employee)
        self.assertNotIn('SIEE', self._lines(payslip))

        payslip.retail_insured = True

        self.assertAlmostEqual(self._lines(payslip)['SIEE'], -440.0)

    def test_an_insured_payslip_without_an_insurance_wage_is_not_confirmed(self):
        employee = self._employee(wage=5200.0, insured=True)
        payslip = self._payslip(employee)

        self.assertTrue(payslip.retail_missing_data)
        with self.assertRaises(UserError):
            payslip.action_payslip_done()


@tagged('post_install', '-at_install')
class TestTheStructureReachesEveryone(PayrollCase):

    def test_a_contract_that_existed_before_the_structure_gets_it_and_its_payslip_lines(self):
        """The production failure: every employee who existed before the structure was made
        compulsory had an empty struct_id, and every payslip came out with zero lines."""
        employee = self._employee(wage=5200.0)
        employee.version_id.sudo().write({'struct_id': False})
        payslip = self._payslip(employee)
        payslip.line_ids.unlink()

        self.env['hr.payroll.structure']._retail_attach_to_every_contract()

        self.assertEqual(employee.version_id.struct_id,
                         self.env.ref('ar_payroll.structure_retail'))
        self.assertAlmostEqual(self._lines(payslip)['BASIC'], 5200.0)
        self.assertAlmostEqual(self._lines(payslip)['NET'], 5200.0, "tax never reduces net")

    def test_compute_payslip_leaves_it_recomputable_while_waiting(self):
        employee = self._employee(wage=6000.0)
        payslip = self._payslip(employee)
        payslip.compute_sheet()
        self.assertEqual(payslip.state, 'verify')

        self._day(employee, date(2026, 8, 25), 'deduction', 0.5)
        payslip.write({'date_to': MONTH_TO})
        payslip._retail_recompute_lines()

        self.assertAlmostEqual(self._lines(payslip)['LATE'], -100.0)

    def test_a_payslip_belongs_to_the_employees_own_company(self):
        employee = self._employee(wage=5200.0)
        branch_company = self.env['res.company'].create({'name': "Payroll E2E Branch Co"})
        employee.sudo().company_id = branch_company

        payslip = self._payslip(employee)

        self.assertEqual(payslip.company_id, branch_company)

    def test_several_payslips_are_confirmed_together(self):
        """Confirming from the list sends them all at once; OCA's method alone raised
        "Expected singleton" on that."""
        payslips = self._payslip(self._employee(wage=5200.0)) | self._payslip(
            self._employee(wage=7800.0))

        payslips.action_payslip_done()

        self.assertEqual(set(payslips.mapped('state')), {'done'})
        self.assertTrue(all(payslips.mapped('number')))

    def test_the_line_names_read_in_arabic_whoever_computed_them(self):
        self.env['res.lang']._activate_lang('ar_001')
        self.env['hr.payroll.structure']._retail_sync_rules()
        payslip = self._payslip(self._employee(wage=5200.0))   # computed in English here

        basic = payslip.line_ids.filtered(lambda l: l.code == 'BASIC')

        self.assertEqual(basic.with_context(lang='ar_001').name, "الأجر الأساسي")
        self.assertEqual(basic.with_context(lang='en_US').name, "Basic Wage")

    def test_the_structure_carries_every_line(self):
        codes = set(self.env.ref('ar_payroll.structure_retail').rule_ids.mapped('code'))

        self.assertEqual(codes, {
            'BASIC', 'TRANSPORT', 'OT', 'ADJ_ADD', 'BONUS', 'INCENTIVE', 'LEAVE_CASH',
            'HOLIDAY_CASH', 'GROSS', 'ABS', 'UNPAID', 'SICK', 'LATE', 'MOTAMMEM', 'MANUAL',
            'MISSP', 'PEN', 'CAP', 'ADJ_DED', 'ADV', 'SIEE', 'TAX', 'NET', 'SIER'})

    def test_the_structure_belongs_to_every_branch_company(self):
        """Computing a payslip inside a branch company failed on reading the structure, which
        belonged to the parent company only."""
        structure = self.env.ref('ar_payroll.structure_retail')
        self.assertFalse(structure.company_id)
        self.assertFalse(structure.rule_ids.filtered('company_id'))
        self.assertFalse(structure.rule_ids.category_id.filtered('company_id'))

    def test_the_employer_share_is_not_on_the_employees_payslip(self):
        rule = self.env.ref('ar_payroll.rule_insurance_employer')

        self.assertFalse(rule.appears_on_payslip)


@tagged('post_install', '-at_install')
class TestIncomeTaxBrackets(TransactionCase):
    """Law 91/2005, Article 8, as amended by Law 7/2024 -- annual taxable income after the
    EGP 20,000 personal exemption."""

    def test_inside_the_zero_band(self):
        self.assertEqual(annual_income_tax(40000.0), 0.0)

    def test_ordinary_brackets(self):
        # 15,000 x 10% + 15,000 x 15% + 30,000 x 20%
        self.assertAlmostEqual(annual_income_tax(100000.0), 1500.0 + 2250.0 + 6000.0)

    def test_exactly_600000_keeps_every_band(self):
        self.assertAlmostEqual(annual_income_tax(600000.0),
                               1500.0 + 2250.0 + 26000.0 + 45000.0 + 50000.0)

    def test_above_600000_loses_the_zero_band(self):
        # 55,000 x 10%, then 15,000 x 15%, 130,000 x 20%, 200,000 x 22.5%, 250,000 x 25%
        self.assertAlmostEqual(annual_income_tax(650000.0),
                               5500.0 + 2250.0 + 26000.0 + 45000.0 + 62500.0)

    def test_above_1200000_the_first_1200000_at_25_percent(self):
        self.assertAlmostEqual(annual_income_tax(1500000.0),
                               1200000.0 * 0.25 + 300000.0 * 0.275)

    def test_the_monthly_withholding_is_a_twelfth_after_the_personal_exemption(self):
        self.assertAlmostEqual(monthly_income_tax(10000.0),
                               round(annual_income_tax(10000.0 * 12 - 20000.0) / 12, 2))
