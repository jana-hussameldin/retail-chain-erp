"""The private address is customised on hr.version, where Odoo 19 keeps it.

ar_hr used to declare the governorate and the country on hr.employee. That did not adjust Odoo's
fields: it created two new stored columns beside them with no groups, and every user without HR
rights who opened Time Off's overview got an AccessError naming fields they had never asked for.
"""
import importlib.util
import os
from datetime import date

from odoo.tests import new_test_user, tagged
from odoo.tools.sql import column_exists

from .common import RetailHrCase

ADDRESS_FIELDS = ('private_state_id', 'private_country_id')


@tagged('post_install', '-at_install')
class TestPrivateAddressOnTheVersion(RetailHrCase):

    def test_the_address_has_no_column_of_its_own_on_the_employee(self):
        for name in ADDRESS_FIELDS:
            self.assertFalse(column_exists(self.env.cr, 'hr_employee', name),
                             "a second %s on hr_employee drifts from the version's" % name)
            field = self.env['hr.employee']._fields[name]
            self.assertTrue(field.inherited, "%s must come from hr.version" % name)
            self.assertIn('hr.group_hr_user', field.groups.split(','))

    def test_the_governorate_is_egyptian(self):
        version_field = self.env['hr.version']._fields['private_state_id']
        self.assertEqual(version_field.string, "Governorate")
        self.assertEqual(version_field.domain, "[('country_id.code', '=', 'EG')]")
        self.assertEqual(self.env['hr.employee']._fields['private_state_id'].string, "Governorate")

    def test_sex_offers_the_two_on_the_national_id_without_a_warning_on_every_load(self):
        """A list replacing hr's own made Odoo warn "overrides existing selection" each time the
        registry loaded."""
        field = self.env['hr.version']._fields['sex']
        self.assertEqual(field.selection, '_retail_sex_selection')
        self.assertEqual([key for key, _label in field._description_selection(self.env)],
                         ['male', 'female'])
        employee = self._create_employee()
        employee.sex = 'female'
        self.assertEqual(employee.version_id.sex, 'female')

    def test_a_new_employee_lives_in_egypt_unless_told_otherwise(self):
        egypt = self.env.ref('base.eg')
        employee = self._create_employee()

        self.assertEqual(employee.private_country_id, egypt)
        self.assertEqual(employee.version_id.private_country_id, egypt)
        self.assertEqual(
            self.env['hr.employee'].default_get(['private_country_id'])['private_country_id'],
            egypt.id, "the form opens on Egypt")

    def test_a_governorate_typed_on_the_employee_is_the_versions(self):
        giza = self.env['res.country.state'].search(
            [('country_id.code', '=', 'EG')], limit=1)
        employee = self._create_employee()

        employee.private_state_id = giza

        self.assertEqual(employee.version_id.private_state_id, giza)

    def test_a_user_without_hr_rights_is_never_handed_the_address(self):
        """Odoo fetches every readable stored field of hr.employee and refuses the whole read if
        one of them is missing from the public profile. A field nobody gated is such a field."""
        plain = new_test_user(self.env, login='rc_address_plain', groups='base.group_user')
        fetched = {
            field.name for field in
            self.env['hr.employee'].with_user(plain)._determine_fields_to_fetch()}

        self.assertFalse(fetched & set(ADDRESS_FIELDS))

    def test_time_off_overview_opens_without_hr_rights(self):
        if 'hr.leave.report.calendar' not in self.env:
            self.skipTest("Time Off is not installed")
        stray = self.env['hr.employee']._fields.get('no_fingerprint_expected')
        if stray and not stray.groups and 'no_fingerprint_expected' not in self.env[
                'hr.employee.public']._fields:
            self.skipTest("ar_attendance's no_fingerprint_expected is still readable by everyone "
                          "and breaks the same read; its own fix is what lets this run")
        employee = self._create_employee(name="Overview Employee")
        leave_type = self.env['hr.leave.type'].create({
            'name': "Overview Leave", 'requires_allocation': False,
            'leave_validation_type': 'no_validation'})
        self.env['hr.leave'].create({
            'employee_id': employee.id, 'holiday_status_id': leave_type.id,
            'request_date_from': date(2026, 9, 7), 'request_date_to': date(2026, 9, 7)})

        readers = [new_test_user(self.env, login='rc_overview_plain', groups='base.group_user')]
        if self.env.ref('ar_payroll.group_branch_accountant', raise_if_not_found=False):
            readers.append(new_test_user(
                self.env, login='rc_overview_accountant',
                groups='base.group_user,ar_payroll.group_branch_accountant'))
        spec = {'name': {}, 'employee_id': {'fields': {'display_name': {}}}, 'state': {}}
        for reader in readers:
            calendar = self.env['hr.leave.report.calendar'].with_user(reader)
            result = calendar.web_search_read([('employee_id.active', '=', True)], spec)
            self.assertTrue(result['length'], reader.login)

    # ------------------------------------------------------------------ the migration

    def _run_the_migration(self):
        path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            'migrations', '19.0.1.25.0', 'pre-move_private_address_to_version.py')
        spec = importlib.util.spec_from_file_location('move_private_address', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.migrate(self.env.cr, '19.0.1.24.0')
        self.env.invalidate_all()

    def test_the_migration_moves_what_hr_typed_and_drops_the_columns(self):
        """A database from before the fix: the values HR typed sit in hr_employee's own columns
        and the version has none, or an old one."""
        egypt = self.env.ref('base.eg')
        governorates = self.env['res.country.state'].search(
            [('country_id.code', '=', 'EG')], limit=2)
        typed, stale = governorates[0], governorates[1]
        employee = self._create_employee()
        version = employee.version_id
        self.env.flush_all()
        cr = self.env.cr
        cr.execute("ALTER TABLE hr_employee ADD COLUMN private_state_id integer, "
                   "ADD COLUMN private_country_id integer")
        cr.execute("UPDATE hr_employee SET private_state_id = %s, private_country_id = %s "
                   "WHERE id = %s", (typed.id, egypt.id, employee.id))
        cr.execute("UPDATE hr_version SET private_state_id = %s, private_country_id = NULL "
                   "WHERE id = %s", (stale.id, version.id))

        self._run_the_migration()

        self.assertEqual(version.private_state_id, typed, "the address HR saw was lost")
        self.assertEqual(version.private_country_id, egypt)
        for name in ADDRESS_FIELDS:
            self.assertFalse(column_exists(cr, 'hr_employee', name))

        self._run_the_migration()
