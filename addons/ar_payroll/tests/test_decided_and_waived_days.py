"""The day shows one final result, as the payslip reads it: a late day
whose quarter day HR had waived still read «أيام الخصم 0.25» and
with no sign of the waiver, and HR looked in vain for «اعتماد يوم كامل» on it.

Two rostered days of the financial month of 21 August 2026, each 46 minutes late (06:46 UTC is
09:46 in Cairo for a 09:00 shift) with no permission balance: the first is the warning, the second
a quarter day."""
from datetime import date

from odoo.tests import tagged

from .test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase

LATE_DAYS = (date(2026, 8, 24), date(2026, 8, 25))


@tagged('post_install', '-at_install')
class TestDecidedAndWaivedDays(PayrollCase):

    def setUp(self):
        super().setUp()
        self.employee = self._employee(wage=6000.0)
        self.hr = self.env['res.users'].create({
            'name': "Final Result HR", 'login': 'rc_final_result_hr',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('hr.group_hr_user').id])]})
        shift = self.env['retail.shift.type'].create({
            'name': 'Final Result 09-17', 'code': 'FINAL_%s' % self.employee.id,
            'shift_family': 'fixed', 'hour_from': 9.0, 'hour_to': 17.0,
            'effective_date': '2024-01-01'})
        Policy = self.env['retail.branch.policy']
        Policy.search([('department_id', '=', self.branch.id)]).unlink()
        Policy.create({'department_id': self.branch.id, 'shift_policy': 'roster',
                       'rest_dayofweek': '4', 'grace_minutes': 15,
                       'permission_balance_minutes': 0})
        device = self.env['retail.biometric.device'].create({
            'name': "Final Result Terminal", 'serial_number': 'FINALRESULT01',
            'department_id': self.branch.id})
        self.env['retail.device.enrolment'].create({
            'device_id': device.id, 'device_user_id': 'F1', 'employee_id': self.employee.id})
        Punch = self.env['retail.attendance.punch']
        for day in LATE_DAYS:
            self.env['retail.shift.roster'].create({
                'employee_id': self.employee.id, 'date': day, 'shift_type_id': shift.id})
            for time in ('06:46:00', '14:00:00'):
                Punch.create({'device_id': device.id, 'device_user_id': 'F1',
                              'punch_time': '%s %s' % (day, time)})
        Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self.Day._cron_build_days(employee_ids=self.employee.ids)
        self.late = self.Day.search([('employee_id', '=', self.employee.id),
                                     ('date', '=', LATE_DAYS[1])])
        self.assertEqual((self.late.state, self.late.deduction_days), ('deduction', 0.25))
        self.assertEqual(self.late.final_deduction_days, 0.25)

    def test_a_waived_day_shows_nothing_deducted_and_who_waived_it(self):
        self.env['retail.deduction.waiver'].with_user(self.hr).create({
            'day_id': self.late.id, 'reason': "The whole shift was worked"})

        self.assertEqual(self.late.deduction_days, 0.25, "the rules' verdict stays on the day")
        self.assertEqual(self.late.final_deduction_days, 0.0)
        self.assertEqual(self.late.final_banner,
                         "Deduction waived by Final Result HR — The whole shift was worked")
        self.assertIn("waived by Final Result HR, nothing deducted", self.late.ladder_step)
        self.assertIn("The whole shift was worked", self.late.explanation)
        payslip = self._payslip(self.employee)
        self.assertFalse(self._lines(payslip).get('LATE'), "the payslip counts it once: never")

    def test_the_month_map_opens_the_day_with_its_rule_and_the_waiver(self):
        """a press on the map shows how the deduction was reached."""
        Map = self.env['retail.attendance.month.map'].with_user(self.hr)
        opened = lambda: next(
            day for day in Map.retail_month_person(self.employee.id, '2026-08-25')['days']
            if day['id'] == self.late.id)
        day = opened()
        self.assertEqual((day['deducted'], day['step']), (0.25, self.late.ladder_step))
        self.assertEqual(day['law'], [self.late.retail_legal_reference])
        self.assertIn({'label': "Late", 'value': "46 min"}, day['facts'])
        self.env['retail.deduction.waiver'].with_user(self.hr).create({
            'day_id': self.late.id, 'reason': "The whole shift was worked"})
        day = opened()
        self.assertEqual(day['deducted'], 0.0)
        self.assertIn("The whole shift was worked", day['hr'])
        # The rule is for an absence without permission, not for one HR accepted.
        self.late.sudo().write({'state': 'absent', 'deduction_days': 1.0})
        self.assertTrue(opened()['law'])
        self.late.sudo().hr_decision = 'excused'
        self.assertFalse(opened()['law'])

    def test_the_month_close_and_the_report_count_the_final_figure(self):
        """the close's «أيام الخصم» and the attendance report give the number
        the day shows."""
        def close_total():
            return self.env['retail.attendance.month.close'].sudo().new({
                'date_from': MONTH_FROM, 'date_to': MONTH_TO,
                'department_id': self.branch.id}).deduction_days_total

        def reported():
            report = self.env['retail.attendance.report'].create({
                'date_from': MONTH_FROM, 'date_to': MONTH_TO,
                'department_ids': [(6, 0, self.branch.ids)]})
            return report._report_values()['branches'][0]['people'][0]['deduction_days']

        self.assertEqual((close_total(), reported()), (0.25, 0.25))
        self.env['retail.deduction.waiver'].with_user(self.hr).create({
            'day_id': self.late.id, 'reason': "The whole shift was worked"})
        self.assertEqual((close_total(), reported()), (0.0, 0.0))

    def test_hr_decides_a_waived_day_otherwise_and_the_waiver_goes(self):
        """HR may decide any choice on a waived day, with no General Manager
        step; anything but a full day present takes the waiver back in HR's name, and taking the
        decision back does not bring the waiver back."""
        waiver = self.env['retail.deduction.waiver'].with_user(self.hr).create({
            'day_id': self.late.id, 'reason': "The whole shift was worked"})

        self.late.with_user(self.hr)._retail_set_hr_decision(
            'deduction', "Left two hours early as well", 0.5)

        self.assertEqual((waiver.state, waiver.decided_by_id), ('refused', self.hr))
        self.assertIn("Left two hours early as well", waiver.gm_note)
        self.assertEqual(self.late.final_deduction_days, 0.5)
        self.assertEqual(self.late.final_banner,
                         "HR decision: Manual deduction — Left two hours early as well")
        payslip = self._payslip(self.employee)
        self.assertAlmostEqual(self._lines(payslip)['MANUAL'], -100.0, msg="half of 200")
        self.assertFalse(self._lines(payslip).get('LATE'), "its own line, not lateness")

        self.late.with_user(self.hr).action_hr_decision_revert()

        self.assertEqual(waiver.state, 'refused', "taking the decision back keeps it gone")
        self.assertEqual(self.late.final_deduction_days, 0.25)

    def test_present_over_a_waiver_keeps_it(self):
        waiver = self.env['retail.deduction.waiver'].with_user(self.hr).create({
            'day_id': self.late.id, 'reason': "The whole shift was worked"})
        self.late.with_user(self.hr)._retail_set_hr_decision('present', "At work all day")
        self.assertEqual(waiver.state, 'confirmed')
        self.assertEqual(self.late.final_deduction_days, 0.0)

    def test_present_on_a_rostered_late_day_deducts_nothing(self):
        payslip = self._payslip(self.employee)
        self.assertAlmostEqual(self._lines(payslip)['LATE'], -50.0, msg="a quarter of 200")

        self.late.with_user(self.hr)._retail_set_hr_decision(
            'present', "The branch manager confirms the whole shift was worked")

        self.assertEqual((self.late.state, self.late.final_deduction_days), ('ok', 0.0))
        self.assertEqual(self.late.hr_system_result, "Deduction, 0.25 day(s) deducted")
        self.assertTrue(self.late.final_banner.startswith("HR decision: Present, full day"))
        payslip.compute_sheet()
        self.assertFalse(self._lines(payslip).get('LATE'))

    def test_the_upgrade_works_out_the_final_figure_of_days_already_waived(self):
        """The field is filled while ar_attendance loads, before the waiver takes anything off it:
        a day waived before the upgrade kept its deduction there until 1.45.0 works it out
        again."""
        import importlib.util
        import os
        day = self.env['retail.attendance.day'].create({
            'employee_id': self.employee.id, 'date': date(2026, 8, 26), 'state': 'deduction',
            'deduction_days': 0.25})
        self.env['retail.deduction.waiver'].create(
            {'day_id': day.id, 'reason': "The whole shift was worked."})
        self.env.flush_all()
        # As the upgrade left it: the rules' figure, the waiver not taken off.
        self.env.cr.execute("UPDATE retail_attendance_day SET final_deduction_days = 0.25 "
                            "WHERE id = %s", (day.id,))
        self.env.invalidate_all()
        self.assertEqual(day.final_deduction_days, 0.25)

        path = os.path.join(os.path.dirname(__file__), os.pardir, 'migrations', '19.0.1.45.0',
                            'post-final_figure_of_waived_days.py')
        spec = importlib.util.spec_from_file_location('final_figure_of_waived_days', path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        migration.migrate(self.env.cr, '19.0.1.44.0')
        self.env.invalidate_all()

        self.assertEqual(day.final_deduction_days, 0.0)
