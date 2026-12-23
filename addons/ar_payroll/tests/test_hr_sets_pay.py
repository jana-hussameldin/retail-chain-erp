"""HR types the wage and the contract dates."""
from lxml import etree

from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestHrSetsPay(TransactionCase):

    def _payroll_setup_page(self, user):
        arch = self.env['hr.employee'].with_user(user).get_view(view_type='form')['arch']
        return etree.fromstring(arch).xpath("//page[@name='retail_payroll_setup']")

    def test_the_payroll_setup_page_opens_to_an_hr_officer(self):
        # Under hr.group_hr_manager the page reached the administrator alone, and the General
        # Manager's hold on a wage change -- which an approver skips -- was reached by nobody.
        officer = new_test_user(self.env, login='rc_pay_hr', groups='hr.group_hr_user')
        page = self._payroll_setup_page(officer)
        self.assertTrue(page)
        fields = page[0].xpath(".//field/@name")
        self.assertIn('wage', fields)
        self.assertIn('contract_date_start', fields)
        self.assertFalse(page[0].xpath(".//field[@name='wage']/@readonly"))

    def test_the_page_stays_closed_to_a_team_leader(self):
        manager = new_test_user(self.env, login='rc_pay_bm',
                                groups='ar_hr.group_team_leader')
        self.assertFalse(self._payroll_setup_page(manager))

    def test_an_hr_officer_completes_an_empty_file_at_once(self):
        officer = new_test_user(self.env, login='rc_pay_hr2', groups='hr.group_hr_user')
        employee = self.env['hr.employee'].create({
            'name': "Pay Setup Person", 'private_phone': '01012345678',
            'identification_id': '29801029900901'})
        version = employee.version_id.with_user(officer)
        version.write({'wage': 7000.0, 'contract_date_start': '2026-01-01'})
        self.assertEqual(employee.version_id.wage, 7000.0)
        self.assertEqual(str(employee.version_id.contract_date_start), '2026-01-01')
        self.assertFalse(self.env['retail.wage.change'].search_count(
            [('version_id', '=', employee.version_id.id)]), "a first wage is data entry")
