"""The leave clauses of the work regulation (clauses 10-17), and the owner's decisions of
and the leave year is the calendar year from 2027, and ran from the hire
anniversary before it; unused days are carried or paid, as HR decides.
"""
import importlib.util
import os
from datetime import date, timedelta

from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .common import RetailLeaveCase


@tagged('post_install', '-at_install')
class TestLeavePolicy(RetailLeaveCase):

    def setUp(self):
        super().setUp()
        self.employee = self._employee("Policy Person")

    def _leave(self, xmlid, start, end=None, employee=None):
        return self.env['hr.leave'].with_context(leave_skip_state_check=True).create({
            'employee_id': (employee or self.employee).id,
            'holiday_status_id': self.env.ref(xmlid).id,
            'request_date_from': start,
            'request_date_to': end or start,
        })

    def _hired(self, day, **values):
        self.employee.sudo().write({'hire_date': day, **values})

    # ------------------------------------------------------------ annual leave, clause 10

    def test_nothing_is_due_before_six_months(self):
        self._hired(date(2026, 3, 1))
        self.assertEqual(self.employee._retail_annual_entitlement_on(date(2026, 8, 31)), 0.0)
        with self.assertRaises(ValidationError):
            self._leave('ar_leave.leave_type_annual', date(2026, 8, 3))

    def test_annual_leave_stays_inside_its_leave_year(self):
        """Review, one from 30 December to 3 January took January's days from the
        old year's balance."""
        self._hired(date(2020, 3, 1))
        with self.assertRaises(ValidationError):
            self._leave('ar_leave.leave_type_annual', date(2027, 12, 30), date(2028, 1, 3))
        self._leave('ar_leave.leave_type_annual', date(2027, 12, 28), date(2027, 12, 30))

    def test_the_first_year_is_proportional_from_the_sixth_month(self):
        self._hired(date(2026, 1, 1))
        self.assertEqual(self.employee._retail_annual_entitlement_on(date(2026, 7, 1)), 10.5)
        self.assertEqual(self.employee._retail_annual_entitlement_on(date(2026, 10, 1)), 15.75)

    def _migration(self, version, filename):
        # A migration folder is named after a version, which is not an importable package name.
        path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'migrations', version,
                            filename)
        spec = importlib.util.spec_from_file_location(
            'ar_leave_migration_%s' % version.replace('.', '_'), path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.migrate

    def test_the_migration_brings_a_short_first_year_up_and_leaves_an_edited_one(self):
        """Review (HR-A): the cron had already stored 19.25 on every first-year row.
        The migration corrects a row still holding exactly the old count, and leaves one HR has
        changed -- house rule 4."""
        Carryover = self.env['retail.leave.carryover'].sudo()
        self._hired(date(2025, 10, 13))
        edited = self._employee("Edited Person")
        edited.sudo().hire_date = date(2025, 10, 13)
        year = {'year_start': date(2025, 10, 13), 'year_end': date(2026, 10, 12),
                'next_year_start': date(2026, 10, 13)}
        short = Carryover.create({'employee_id': self.employee.id, 'days': 19.25, **year})
        changed = Carryover.create({'employee_id': edited.id, 'days': 15.0, **year})

        self._migration('19.0.1.9.0', 'post-first_year_carryover.py')(self.env.cr, '19.0.1.8.0')
        self.env.invalidate_all()

        self.assertEqual(short.days, 21.0)
        self.assertEqual(changed.days, 15.0, "HR's own figure is left alone")

    def test_the_first_year_reaches_its_21_days_on_its_last_day(self):
        """(HR-02): it topped out at eleven months, 19.25 days."""
        self._hired(date(2025, 10, 13))
        self.assertEqual(self.employee._retail_annual_entitlement_on(date(2026, 10, 12)), 21.0)

    def test_21_days_then_30_after_ten_years_or_at_fifty(self):
        self._hired(date(2020, 3, 10), birthday=date(1990, 1, 1))
        self.assertEqual(self.employee._retail_annual_entitlement_on(date(2026, 9, 1)), 21.0)
        self._hired(date(2015, 3, 10))
        self.assertEqual(self.employee._retail_annual_entitlement_on(date(2026, 9, 1)), 30.0)
        self._hired(date(2020, 3, 10), birthday=date(1970, 1, 1))
        self.assertEqual(self.employee._retail_annual_entitlement_on(date(2026, 9, 1)), 30.0)

    def test_the_balance_is_renewed_for_everybody_on_1_january_2027(self):
        """"""
        self._hired(date(2020, 3, 10), birthday=date(1990, 1, 1))
        year_of = self.employee._retail_leave_year_of
        self.assertEqual(year_of(date(2026, 3, 9)), (date(2025, 3, 10), date(2026, 3, 9)))
        self.assertEqual(year_of(date(2026, 9, 1)), (date(2026, 3, 10), date(2026, 12, 31)))
        self.assertEqual(year_of(date(2027, 1, 1)), (date(2027, 1, 1), date(2027, 12, 31)))
        self.assertEqual(year_of(date(2028, 2, 29)), (date(2028, 1, 1), date(2028, 12, 31)))

        taken = self._leave('ar_leave.leave_type_annual', date(2026, 12, 15))
        balance_on = self.employee._retail_annual_balance_on
        self.assertEqual(balance_on(date(2026, 12, 31)), 21.0 - taken.number_of_days)
        self.assertEqual(balance_on(date(2027, 1, 1)), 21.0, "a new balance, nothing added to it")

    def test_the_year_of_service_still_runs_from_the_hire_date(self):
        self._hired(date(2020, 3, 10))
        self.assertEqual(self.employee._retail_service_year_of(date(2027, 2, 1)),
                         (date(2026, 3, 10), date(2027, 3, 9)), "what sick pay is counted over")

    def test_a_2026_hire_gets_the_whole_2027_balance_once_six_months_are_served(self):
        self._hired(date(2026, 9, 1), birthday=date(1990, 1, 1))
        due_on = self.employee._retail_annual_entitlement_on
        self.assertEqual(due_on(date(2026, 12, 31)), 0.0)
        self.assertEqual(due_on(date(2027, 2, 28)), 0.0)
        self.assertEqual(due_on(date(2027, 3, 1)), 21.0)

    def test_the_year_of_hire_is_proportional_and_the_next_whole(self):
        self._hired(date(2027, 3, 1), birthday=date(1990, 1, 1))
        self.assertEqual(self.employee._retail_leave_year_of(date(2027, 2, 28)), (None, None))
        self.assertEqual(self.employee._retail_leave_year_of(date(2027, 9, 1)),
                         (date(2027, 3, 1), date(2027, 12, 31)))
        due_on = self.employee._retail_annual_entitlement_on
        self.assertEqual(due_on(date(2027, 9, 1)), 10.5)
        self.assertEqual(due_on(date(2027, 12, 31)), 17.5)
        self.assertEqual(due_on(date(2028, 1, 1)), 21.0)

    def test_the_30_days_come_the_day_ten_years_or_fifty_are_reached(self):
        due_on = self.employee._retail_annual_entitlement_on
        self._hired(date(2017, 2, 10), birthday=date(1990, 1, 1))
        self.assertEqual((due_on(date(2027, 2, 9)), due_on(date(2027, 2, 10))), (21.0, 30.0))
        self._hired(date(2020, 3, 10), birthday=date(1977, 5, 4))
        self.assertEqual((due_on(date(2027, 5, 3)), due_on(date(2027, 5, 4))), (21.0, 30.0))

    def test_1_january_asks_hr_about_everybody_s_2026_days(self):
        """The days left wait for HR, in no balance until then, and the night opens every row
        without an email each and without reading the rows there person by person."""
        from unittest.mock import patch
        self._hired(date(2020, 3, 10), birthday=date(1990, 1, 1))
        other = self._employee("Policy Other")
        other.sudo().write({'hire_date': date(2026, 4, 1), 'birthday': date(1995, 1, 1)})
        newcomer = self._employee("Policy Newcomer")
        newcomer.sudo().hire_date = date(2026, 11, 1)
        people = self.employee | other | newcomer
        Carryover = self.env['retail.leave.carryover']
        with patch('odoo.fields.Date.context_today', return_value=date(2027, 1, 1)), \
                patch.object(type(self.env['mail.activity']), 'action_notify',
                             side_effect=AssertionError("an email for each row")):
            Carryover._cron_close_leave_years()
            Carryover._cron_close_leave_years()
        rows = Carryover.search([('employee_id', 'in', people.ids)])
        self.assertEqual({row.employee_id: (row.year_start, row.year_end, row.days) for row in rows}, {
            self.employee: (date(2026, 3, 10), date(2026, 12, 31), 21.0),
            other: (date(2026, 4, 1), date(2026, 12, 31), 15.75)})
        self.assertEqual(set(rows.mapped('next_year_start')), {date(2027, 1, 1)})
        self.assertEqual(self.employee._retail_annual_balance_on(date(2027, 1, 1)), 21.0)

        row = rows.filtered(lambda r: r.employee_id == self.employee)
        row.decision = 'carry'
        row.action_decide()
        self.assertEqual(self.employee._retail_annual_balance_on(date(2027, 1, 1)), 42.0)

    def test_a_forgiven_leave_leaves_the_balance_at_zero(self):
        """a leave approved before the balance rule, beyond what was due,
        is forgiven rather than left as a negative balance."""
        self._hired(date(2026, 8, 14))
        self.employee.sudo().write({'hire_date': date(2020, 1, 1)})
        leave = self._leave('ar_leave.leave_type_annual', date(2026, 9, 17), date(2026, 9, 20))
        self.employee.sudo().write({'hire_date': date(2026, 8, 14)})
        on = date(2026, 10, 6)
        self.assertLess(self.employee._retail_annual_balance_on(on), 0)
        leave.sudo().retail_outside_balance = True
        self.assertEqual(self.employee._retail_annual_balance_on(on), 0.0)

    def test_a_request_beyond_the_balance_is_refused(self):
        self._hired(date(2020, 3, 10))
        with self.assertRaises(ValidationError):
            self._leave('ar_leave.leave_type_annual', date(2026, 9, 1), date(2026, 10, 15))

    def test_carried_days_add_to_the_new_year(self):
        self._hired(date(2020, 3, 10))
        self.env['retail.leave.carryover'].create({
            'employee_id': self.employee.id, 'year_start': date(2025, 3, 10),
            'year_end': date(2026, 3, 9), 'next_year_start': date(2026, 3, 10),
            'days': 4.0, 'decision': 'carry', 'state': 'decided'})
        self.assertEqual(self.employee._retail_annual_balance_on(date(2026, 9, 1)), 25.0)

    def test_the_end_of_a_leave_year_asks_hr_to_carry_or_pay(self):
        self._hired(date(2020, 3, 10))
        Carryover = self.env['retail.leave.carryover']
        from unittest.mock import patch
        with patch('odoo.fields.Date.context_today', return_value=date(2026, 3, 12)):
            Carryover._cron_close_leave_years()
            Carryover._cron_close_leave_years()
        record = Carryover.search([('employee_id', '=', self.employee.id)])
        self.assertEqual(len(record), 1, "one decision per leave year, however often it runs")
        self.assertEqual(record.days, 21.0)
        self.assertEqual(record.state, 'pending')
        with self.assertRaises(ValidationError):
            record.action_decide()
        record.decision = 'cash'
        record.action_decide()
        self.assertEqual(record.state, 'decided')

    # ------------------------------------------------------------ the other leave types

    def test_marriage_is_a_week_after_a_year_of_service(self):
        self._hired(date(2026, 1, 1))
        with self.assertRaises(ValidationError):
            self._leave('ar_leave.leave_type_marriage', date(2026, 9, 1), date(2026, 9, 3))
        self._hired(date(2020, 1, 1))
        with self.assertRaises(ValidationError):
            self._leave('ar_leave.leave_type_marriage', date(2026, 9, 1), date(2026, 9, 10))
        self.assertTrue(self._leave('ar_leave.leave_type_marriage',
                                    date(2026, 9, 1), date(2026, 9, 7)))

    def test_bereavement_is_up_to_three_days(self):
        with self.assertRaises(ValidationError):
            self._leave('ar_leave.leave_type_bereavement', date(2026, 9, 1), date(2026, 9, 4))

    def test_paternity_is_one_day_for_fathers(self):
        self.employee.sudo().sex = 'female'
        with self.assertRaises(ValidationError):
            self._leave('ar_leave.leave_type_paternity', date(2026, 9, 1))

    def test_hajj_once_after_five_years(self):
        self._hired(date(2023, 1, 1))
        with self.assertRaises(ValidationError):
            self._leave('ar_leave.leave_type_hajj', date(2026, 9, 1))
        self._hired(date(2018, 1, 1))
        self._leave('ar_leave.leave_type_hajj', date(2026, 9, 1), date(2026, 9, 20))
        with self.assertRaises(ValidationError):
            self._leave('ar_leave.leave_type_hajj', date(2027, 9, 1))

    def test_back_to_back_requests_do_not_stretch_the_cap(self):
        """Review (H1): the cap was read per request, while touching requests count as
        one leave, so 30 + 30 days of hajj passed as one time of 30."""
        self._hired(date(2018, 1, 1))
        self._leave('ar_leave.leave_type_hajj', date(2026, 9, 1), date(2026, 9, 30))
        with self.assertRaises(ValidationError):
            self._leave('ar_leave.leave_type_hajj', date(2026, 10, 1), date(2026, 10, 30))
        self._hired(date(2020, 1, 1))
        self._leave('ar_leave.leave_type_marriage', date(2026, 11, 1), date(2026, 11, 7))
        with self.assertRaises(ValidationError):
            self._leave('ar_leave.leave_type_marriage', date(2026, 11, 8), date(2026, 11, 14))
        with self.assertRaises(ValidationError):
            self._leave('ar_leave.leave_type_marriage', date(2026, 11, 5), date(2026, 11, 9))

    def test_a_february_29_hire_has_every_day_in_a_leave_year(self):
        """Review (M5): hired, fell between two leave years, so
        annual leave starting on it was taken from neither."""
        self._hired(date(2024, 2, 29))
        start, end = self.employee._retail_service_year_of(date(2028, 2, 28))
        self.assertTrue(start <= date(2028, 2, 28) <= end)
        self.assertEqual(self.employee._retail_service_year_of(date(2028, 2, 29))[0],
                         end + timedelta(days=1), "the next year starts the day after")
        start, end = self.employee._retail_leave_year_of(date(2028, 2, 28))
        leave = self._leave('ar_leave.leave_type_annual', date(2028, 2, 28))
        self.assertGreater(leave.number_of_days, 0)
        self.assertEqual(self.employee._retail_annual_taken_between(start, end),
                         leave.number_of_days)

    def test_maternity_is_at_most_120_days_three_times(self):
        self.employee.sudo().sex = 'female'
        with self.assertRaises(ValidationError):
            self._leave('ar_leave.leave_type_maternity', date(2026, 1, 1), date(2026, 5, 15))

    def test_one_maternity_leave_in_two_requests_counts_once(self):
        """Clause 11 counts times the leave is granted. One leave entered before and after the
        birth as two requests back to back used two of the three."""
        self.employee.sudo().sex = 'female'
        maternity = 'ar_leave.leave_type_maternity'
        self._leave(maternity, date(2026, 1, 1), date(2026, 1, 31))      # the first, in two
        self._leave(maternity, date(2026, 2, 1), date(2026, 3, 31))
        self._leave(maternity, date(2028, 1, 1), date(2028, 3, 31))      # the second
        self._leave(maternity, date(2030, 1, 1), date(2030, 3, 31))      # the third

        with self.assertRaises(ValidationError):
            self._leave(maternity, date(2032, 1, 1), date(2032, 3, 31))  # a fourth
