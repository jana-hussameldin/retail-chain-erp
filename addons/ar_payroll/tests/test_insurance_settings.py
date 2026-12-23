"""The social insurance figures HR keeps.

One set of figures, carried on from month to month and year to year as it is: January's payslips
are computed on it like any other month's, and when the Authority or the law changes a figure, HR
changes it in Payroll > Social Insurance Settings. It applies only to the employees marked insured.
"""
from datetime import date

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import new_test_user, tagged

from .test_payroll_end_to_end import PayrollCase

JANUARY_FROM, JANUARY_TO = date(2026, 12, 21), date(2027, 1, 20)


@tagged('post_install', '-at_install')
class TestInsuranceSettings(PayrollCase):

    def setUp(self):
        super().setUp()
        self.Settings = self.env['retail.insurance.settings']
        self.hr = new_test_user(self.env, login='rc_insurance_settings_hr',
                                groups='base.group_user,hr.group_hr_user')

    def _save(self, user, **figures):
        Settings = self.Settings.with_user(user)
        settings = Settings.create(dict(Settings.default_get(list(Settings._fields)), **figures))
        settings.action_save()

    def _computed(self, employee, date_from=JANUARY_FROM, date_to=JANUARY_TO):
        payslip = self._payslip(employee, date_from, date_to)
        payslip.compute_sheet()
        return payslip

    def test_the_settings_start_on_the_2026_figures(self):
        expected = {'wage_min': 2700.0, 'wage_max': 16700.0,
                    'employee_rate': 11.0, 'employer_rate': 18.75}
        self.assertEqual(self.env['retail.payroll.law']._insurance_settings(), expected)
        shown = self.Settings.with_user(self.hr).default_get(list(expected))
        self.assertEqual({key: shown[key] for key in expected}, expected)

    def test_january_carries_on_the_figures_and_is_confirmed(self):
        employee = self._employee(wage=6000.0, insured=True, insurance_wage=2000.0)
        payslip = self._computed(employee)
        lines = self._lines(payslip)
        self.assertAlmostEqual(lines['SIEE'], -2700.0 * 0.11)
        self.assertAlmostEqual(lines['SIER'], 2700.0 * 0.1875)
        self.assertNotIn('bounds', payslip.retail_missing_data or '')
        payslip.action_payslip_done()
        self.assertEqual(payslip.state, 'done')

    def test_hr_changes_the_figures_and_the_next_payslips_use_them(self):
        self._save(self.hr, wage_min=3000.0, wage_max=18000.0,
                   employee_rate=12.0, employer_rate=19.0)
        low = self._employee(wage=6000.0, insured=True, insurance_wage=2000.0)
        high = self._employee(wage=25000.0, insured=True, insurance_wage=25000.0)

        low_lines = self._lines(self._computed(low))
        self.assertAlmostEqual(low_lines['SIEE'], -3000.0 * 0.12)
        self.assertAlmostEqual(low_lines['SIER'], 3000.0 * 0.19)
        high_payslip = self._computed(high)
        self.assertAlmostEqual(self._lines(high_payslip)['SIEE'], -18000.0 * 0.12)
        reference = high_payslip.line_ids.filtered(lambda l: l.code == 'SIEE')
        self.assertIn('12%', reference.retail_legal_reference)
        self.assertIn(self.hr.name, self.Settings.with_user(self.hr).new({}).last_change)

    def test_a_confirmed_payslip_keeps_the_figures_it_was_confirmed_on(self):
        employee = self._employee(wage=6000.0, insured=True, insurance_wage=4000.0)
        payslip = self._computed(employee)
        payslip.action_payslip_done()
        self._save(self.hr, employee_rate=12.0, employer_rate=19.0)
        self.assertAlmostEqual(self._lines(payslip)['SIEE'], -4000.0 * 0.11)
        # And its line still names the rates it was worked out on.
        payslip.line_ids.invalidate_recordset(['retail_legal_reference'])
        references = {line.code: line.retail_legal_reference for line in payslip.line_ids}
        self.assertIn('11%', references['SIEE'])
        self.assertIn('18.75%', references['SIER'])

    def test_an_uninsured_employee_pays_no_insurance_whatever_the_settings(self):
        self._save(self.hr, wage_min=3000.0)
        lines = self._lines(self._computed(self._employee(wage=6000.0)))
        self.assertFalse(lines.get('SIEE'))
        self.assertFalse(lines.get('SIER'))

    def test_figures_that_cannot_be_right_are_refused(self):
        with self.assertRaises(ValidationError):
            self._save(self.hr, wage_min=5000.0, wage_max=4000.0)
        with self.assertRaises(ValidationError):
            self._save(self.hr, employee_rate=110.0)
        self.assertEqual(self.env['retail.payroll.law']._insurance_settings()['wage_min'],
                         2700.0)

    def test_only_hr_changes_them(self):
        staff = new_test_user(self.env, login='rc_insurance_settings_staff',
                              groups='base.group_user')
        with self.assertRaises(AccessError):
            self._save(staff, wage_min=1.0)

    def test_the_upgrade_takes_this_years_bounds_and_keeps_a_later_years(self):
        import importlib.util
        from odoo.modules.module import get_module_path
        path = '%s/migrations/19.0.1.38.0/post-insurance_settings.py' % get_module_path('ar_payroll')
        spec = importlib.util.spec_from_file_location('ar_payroll_insurance_settings_migration', path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        Parameter = self.env['ir.config_parameter'].sudo()
        for key, value in (('min_2026', '2800'), ('max_2026', '16900'), ('min_2099', '9000'), ('max_2099', '90000')):
            Parameter.set_param('ar_payroll.insurance_wage_%s' % key, value)
        migration.migrate(self.env.cr, '19.0.1.37.0')
        self.assertEqual(Parameter.get_param('ar_payroll.insurance_wage_min'), '2800')
        self.assertEqual(Parameter.get_param('ar_payroll.insurance_wage_max'), '16900')
        self.assertFalse(Parameter.get_param('ar_payroll.insurance_wage_min_2026'))
        self.assertEqual(Parameter.get_param('ar_payroll.insurance_wage_min_2099'), '9000',
                         "HR set it ahead: kept for HR to enter when that year begins")
