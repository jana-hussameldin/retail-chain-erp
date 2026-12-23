"""Every account on Cairo time: an empty timezone showed every time three
hours off."""
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestCairoTime(TransactionCase):

    def test_a_new_account_starts_on_cairo_time_unless_told_otherwise(self):
        Users = self.env['res.users'].with_context(tz=False)
        plain = Users.create({'name': "Cairo Clock", 'login': 'cairo.clock'})
        self.assertEqual(plain.tz, 'Africa/Cairo')
        chosen = Users.create({'name': "Own Clock", 'login': 'own.clock', 'tz': 'Europe/London'})
        self.assertEqual(chosen.tz, 'Europe/London')

    def test_every_existing_account_is_set_once(self):
        user = self.env['res.users'].create({'name': "Empty Clock", 'login': 'empty.clock'})
        user.partner_id.tz = False
        params = self.env['ir.config_parameter'].sudo()
        params.set_param('ar_hr.cairo_time_set', '')
        self.env['res.users']._retail_set_cairo_time()
        self.assertEqual(user.tz, 'Africa/Cairo')
        # Once: an account changed afterwards keeps its choice on the next upgrade.
        user.tz = 'Europe/London'
        self.env['res.users']._retail_set_cairo_time()
        self.assertEqual(user.tz, 'Europe/London')
