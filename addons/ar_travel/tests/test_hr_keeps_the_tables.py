"""HR keeps the tariffs and the rates: adds, changes, archives, never deletes."""
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestHrKeepsTheTables(TransactionCase):

    def setUp(self):
        super().setUp()
        # hr.group_hr_manager holds nobody but the administrator, so under it the 27 tariffs HR
        # owes could never have been typed by HR.
        self.officer = new_test_user(self.env, login='rc_hr_tables', groups='hr.group_hr_user')

    def test_an_hr_officer_enters_a_tariff_and_cannot_delete_it(self):
        Tariff = self.env['retail.governorate.tariff'].with_user(self.officer)
        row = Tariff.create({'name': 'HR Governorate', 'tariff': 45.0,
                             'effective_date': '2026-01-01'})
        row.write({'tariff': 50.0})
        self.assertEqual(row.tariff, 50.0)
        with self.assertRaises(AccessError):
            row.unlink()
        row.write({'active': False})
        self.assertFalse(row.active)

    def test_an_hr_officer_changes_a_rate_and_cannot_delete_it(self):
        Rate = self.env['retail.travel.rate'].with_user(self.officer)
        row = Rate.create({'name': 'HR rate', 'code': 'HR_KEEPS_RATE', 'value_type': 'money',
                           'amount': 120.0, 'effective_date': '2026-01-01'})
        row.write({'amount': 130.0})
        self.assertEqual(row.amount, 130.0)
        with self.assertRaises(AccessError):
            row.unlink()

    def test_a_branch_manager_still_only_reads_them(self):
        manager = new_test_user(self.env, login='rc_bm_tables',
                                groups='ar_hr.group_team_leader')
        with self.assertRaises(AccessError):
            self.env['retail.governorate.tariff'].with_user(manager).create({
                'name': 'Branch Governorate', 'tariff': 1.0, 'effective_date': '2026-01-01'})
