"""Forecasts: the signs of leaving, hiring next month, overtime by the end of
the month -- each in rules a person can check by hand."""
from datetime import date, datetime, timedelta

from odoo.tests import new_test_user, tagged

from .common import RetailInsightsCase

TODAY = date(2026, 9, 1)   # the financial month 21/08 - 20/09, eleven days in


@tagged('post_install', '-at_install')
class TestForecast(RetailInsightsCase):

    def setUp(self):
        super().setUp()
        self.Forecast = self.env['retail.forecast']
        self.context = self.Anomaly._retail_context
        self.branch = self._branch("Forecast Branch")

    def _risks(self):
        return {row['name']: row for row in self.Forecast._retail_risks(TODAY, self.context())}

    def test_absence_and_rising_lateness_are_the_signs_and_each_is_said(self):
        absent = self._employee("Forecast Absent", department_id=self.branch.id)
        for n in range(1, 4):
            self._day(absent, TODAY - timedelta(days=n), state='absent')
        new = self._employee("Forecast New", department_id=self.branch.id,
                             hire_date=TODAY - timedelta(days=20))
        for n in range(1, 4):
            day = TODAY - timedelta(days=n)
            self._day(new, day, actual_check_in=self._at(day, 7), late_arrival=True)
        steady = self._employee("Forecast Steady", department_id=self.branch.id)
        self._day(steady, TODAY - timedelta(days=2), state='absent')

        risks = self._risks()
        self.assertEqual((risks["Forecast Absent"]['score'], risks["Forecast Absent"]['level']),
                         (6, 'high'))
        self.assertIn("3 days absent", risks["Forecast Absent"]['reasons'])
        self.assertEqual(risks["Forecast New"]['level'], 'watch')
        self.assertIn("late 3 times, 0 the month before", risks["Forecast New"]['reasons'])
        self.assertIn("20 days in the job", risks["Forecast New"]['reasons'])
        self.assertNotIn("Forecast Steady", risks, "one day away is not a sign")

    def test_hiring_next_month_is_the_usual_leavers_and_the_requests_waiting(self):
        for n in range(6):
            self._employee("Forecast Leaver %s" % n, department_id=self.branch.id,
                           departure_date=TODAY - timedelta(days=20 * (n + 1)), active=False)
        self._employee("Forecast Stayer", department_id=self.branch.id)
        job = self.env['hr.job'].create({'name': "Forecast Cashier"})
        request = self.env['retail.staffing.request'].create({
            'department_id': self.branch.id, 'job_id': job.id, 'quantity': 2})
        request.sudo().state = 'approved'

        row = next(row for row in self.Forecast._retail_staffing(TODAY, self.context())
                   if row['branch'] == "Forecast Branch")
        self.assertEqual((row['monthly_leavers'], row['waiting'], row['hire']), (1.0, 2, 3))
        self.assertEqual(row['staff'], 1)

    def _overtime(self, day, amount, state='approved'):
        employee = getattr(self, '_ot_person', None) or self._employee(
            "Forecast Overtime", department_id=self.branch.id)
        self._ot_person = employee
        record = self.env['hr.attendance'].create({
            'employee_id': employee.id, 'check_in': datetime.combine(day, datetime.min.time())
            + timedelta(hours=5), 'check_out': datetime.combine(day, datetime.min.time())
            + timedelta(hours=16)})
        record.sudo().write({'retail_overtime_state': state, 'retail_overtime_hours': 2,
                             'retail_overtime_amount': amount, 'retail_shift_day': day})

    def test_overtime_is_carried_to_the_months_end_against_the_usual(self):
        self._overtime(date(2026, 8, 25), 110.0)
        self._overtime(date(2026, 7, 25), 300.0)
        overtime = self.Forecast._retail_overtime(TODAY, self.context())
        row = next(row for row in overtime['rows'] if row['branch'] == "Forecast Branch")
        self.assertEqual((overtime['elapsed'], row['so_far'], row['forecast'], row['usual']),
                         (11, 110.0, 310.0, 100.0))
        self.assertTrue(row['above'])

        early = self.Forecast._retail_overtime(date(2026, 8, 22), self.context())
        self.assertTrue(early['early'])

    def test_the_page_opens_for_hr_and_not_for_a_branch_manager(self):
        hr = new_test_user(self.env, login='rc_forecast_hr',
                           groups='base.group_user,hr.group_hr_user')
        action = self.Forecast.with_user(hr).action_open()
        page = str(self.Forecast.with_user(hr).browse(action['res_id']).page)
        self.assertIn("Hiring next month", page)
        manager = new_test_user(self.env, login='rc_forecast_bm',
                                groups='base.group_user,ar_hr.group_team_leader')
        self.assertFalse(self.Forecast.with_user(manager).has_access('read'))

    def test_senior_management_sees_the_overtime_pay_as_in_the_monthly_report(self):
        """senior management reads the overtime pay in the monthly report, and
        the forecast is to agree with it."""
        self._overtime(date(2026, 8, 25), 110.0)
        viewer = new_test_user(self.env, login='rc_forecast_viewer',
                               groups='base.group_user,ar_hr.group_executive_viewer')
        self.assertTrue(self.Forecast.with_user(viewer)._retail_overtime(
            TODAY, self.context())['rows'])
        action = self.Forecast.with_user(viewer).action_open()
        page = str(self.Forecast.with_user(viewer).browse(action['res_id']).page)
        self.assertIn("Hiring next month", page)
        self.assertIn("Overtime by the end of the month", page)
        hr = new_test_user(self.env, login='rc_forecast_hr_pay',
                           groups='base.group_user,hr.group_hr_user')
        self.assertTrue(self.Forecast.with_user(hr)._retail_overtime(
            TODAY, self.context())['rows'])

    def test_overtime_pay_is_left_out_for_a_branch_manager(self):
        self._overtime(date(2026, 8, 25), 110.0)
        manager = new_test_user(self.env, login='rc_forecast_bm_pay',
                                groups='base.group_user,ar_hr.group_team_leader')
        self.assertIsNone(self.Forecast.with_user(manager)._retail_overtime(
            TODAY, self.context()))
