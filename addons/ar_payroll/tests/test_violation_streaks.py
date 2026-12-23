"""Clause 26 over a run longer than the cron's 30-day window, and a violation's penalty once it
is decided."""
from datetime import date, timedelta

from freezegun import freeze_time

from odoo.tests import TransactionCase, tagged

from .test_violation import TestViolation


@tagged('post_install', '-at_install')
class TestViolationStreaks(TransactionCase):
    # TestViolation's helpers without its tests, which a subclass would run a second time.
    _employee = TestViolation._employee
    _user_in = TestViolation._user_in
    _violation = TestViolation._violation
    _approved = TestViolation._approved

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self.env['hr.department'].create({'name': "Streak Branch",
                                                        'parent_id': root.id})
        self.structure = self.env.ref('ar_payroll.structure_retail')
        self.employee = self._employee(wage=9000.0)
        self.hr = self._user_in('hr.group_hr_user', 'streak.hr')
        self.Violation = self.env['retail.violation']

    def _warnings(self, kind):
        return self.Violation.search_count([('employee_id', '=', self.employee.id),
                                            ('violation_type', '=', kind)])

    def test_a_long_run_of_absences_is_warned_of_once(self):
        """The window used to drag the run's start forward a day at a time; once it passed the
        first warning's date, the same absence raised a fresh warning every few days."""
        Day = self.env['retail.attendance.day'].sudo()
        first = date(2026, 6, 1)
        for i in range(70):
            Day.create({'employee_id': self.employee.id, 'date': first + timedelta(days=i),
                        'state': 'rest' if i % 7 == 6 else 'absent'})
        for offset in (13, 40, 45, 50, 55, 60, 66):
            with freeze_time(first + timedelta(days=offset)):
                self.Violation._cron_continuous_absence()
        self.assertEqual(self._warnings('absence_5_days'), 1)
        self.assertEqual(self._warnings('absence_10_days'), 1)

    def test_a_new_run_after_a_day_at_work_is_warned_of_again(self):
        Day = self.env['retail.attendance.day'].sudo()
        first = date(2026, 6, 1)
        for i in range(14):
            Day.create({'employee_id': self.employee.id, 'date': first + timedelta(days=i),
                        'state': 'ok' if i == 6 else 'absent'})
        with freeze_time(first + timedelta(days=14)):
            self.Violation._cron_continuous_absence()
        self.assertEqual(self._warnings('absence_5_days'), 2)

    def test_a_warning_whose_absences_were_excused_is_withdrawn(self):
        """The trial October close: the days were classified as errands, and
        the warnings raised over them still waited for HR and held their branches out of the
        payroll run."""
        Day = self.env['retail.attendance.day'].sudo()
        first = date(2026, 6, 1)
        days = [Day.create({'employee_id': self.employee.id, 'date': first + timedelta(days=i),
                            'state': 'absent'}) for i in range(5)]
        with freeze_time(first + timedelta(days=6)):
            self.Violation._cron_continuous_absence()
        warning = self.Violation.search([('employee_id', '=', self.employee.id),
                                         ('violation_type', '=', 'absence_5_days')])
        self.assertEqual(warning.state, 'to_approve')

        self.assertFalse(self.Violation._retail_withdraw_unfounded_absence_warnings(
            self.employee), "the run is still there")
        self.assertEqual(warning.state, 'to_approve')

        days[2].write({'state': 'mission'})
        withdrawn = self.Violation._retail_withdraw_unfounded_absence_warnings(self.employee)

        self.assertEqual(withdrawn, warning)
        self.assertEqual(warning.state, 'refused')
        self.assertTrue(warning.refusal_reason)

    def test_a_warning_a_person_recorded_is_left_alone(self):
        Day = self.env['retail.attendance.day'].sudo()
        day = Day.create({'employee_id': self.employee.id, 'date': date(2026, 6, 3),
                          'state': 'ok'})
        warning = self.Violation.sudo().create({
            'employee_id': self.employee.id, 'date': day.date,
            'violation_type': 'absence_5_days', 'state': 'to_approve',
            'description': "Recorded by HR."})
        self.Violation._retail_withdraw_unfounded_absence_warnings(self.employee)
        self.assertEqual(warning.state, 'to_approve')

    def test_the_approved_violation_asks_nobody_again_for_its_deduction(self):
        """HR's approval of the violation is the decision, and its deduction
        is approved on that same signature, whatever its days."""
        violation = self._approved('assault')
        self.assertEqual(violation.state, 'approved')
        self.assertFalse(violation.charge_id.operations_required)
        self.assertFalse(violation.charge_id.gm_required)
        self.assertEqual(violation.charge_id.approved_hr_by, self.hr)
        self.assertEqual(violation.charge_id.state, 'approved')
