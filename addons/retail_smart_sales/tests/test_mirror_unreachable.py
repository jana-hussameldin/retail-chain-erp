"""A sales mirror that cannot be reached says so in plain words, and keeps the driver's text, which
names hosts and users, for the server log."""
from unittest.mock import patch

import psycopg2

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.retail_smart_sales.models.core import db, unreachable


@tagged('post_install', '-at_install')
class TestMirrorUnreachable(TransactionCase):

    def test_the_reader_is_not_shown_the_driver_text(self):
        failure = psycopg2.OperationalError(
            'connection to server at "10.0.0.9", port 5433 failed: password authentication '
            'failed for user "retail_sales"')
        with patch.object(db.psycopg2, 'connect', side_effect=failure), \
                self.assertLogs(db._logger.name, level='WARNING') as logged, \
                self.assertRaises(UserError) as raised:
            with db.sales_cursor('host=10.0.0.9 dbname=retail_sales', self.env):
                pass
        message = str(raised.exception)
        self.assertIn("cannot be reached right now", message)
        for leaked in ('10.0.0.9', 'password', 'retail_sales', '5433'):
            self.assertNotIn(leaked, message)
        self.assertIn('password authentication failed', logged.output[0])

    def test_a_mirror_down_is_its_own_error_the_screen_shows_on_a_card(self):
        # The screen tells it apart from any other refusal by its class.
        with self.assertRaises(db.SalesDataUnreachable):
            with db.sales_cursor('', self.env):
                pass
        with patch.object(db.psycopg2, 'connect', side_effect=psycopg2.OperationalError('down')), \
                self.assertLogs(db._logger.name, level='WARNING'), self.assertRaises(db.SalesDataUnreachable):
            with db.sales_cursor('host=10.0.0.9', self.env):
                pass


@tagged('post_install', '-at_install')
class TestTellTheAdministrator(TransactionCase):
    """«بلّغ الأدمن» on that card: OdooBot tells every administrator once in half an hour."""

    def _chats(self, admin):
        return self.env['mail.message'].sudo().search([
            ('model', '=', 'discuss.channel'), ('author_id', '=', self.env.ref('base.partner_root').id),
            ('res_id', 'in', self.env['discuss.channel'].sudo().search([
                ('channel_type', '=', 'chat'), ('channel_member_ids.partner_id', '=', admin.partner_id.id)]).ids),
            ('body', 'ilike', 'Marketing Reader')])

    def test_the_administrators_are_told_once_whoever_asks(self):
        admin = new_test_user(self.env, login='gss_down_admin', groups='base.group_user,base.group_system')
        reader = new_test_user(self.env, login='gss_down_reader', name='Marketing Reader',
                               groups='base.group_user,retail_smart_sales.group_marketing')
        self.env['ir.config_parameter'].sudo().search([('key', '=', unreachable.TOLD_PARAM)]).unlink()
        Sales = self.env['retail.smart.sales'].with_user(reader)
        self.assertTrue(Sales.report_unreachable())
        self.assertEqual(len(self._chats(admin)), 1)
        self.assertFalse(Sales.report_unreachable(), "told a moment ago: not again")
        self.assertEqual(len(self._chats(admin)), 1)

    def test_somebody_with_no_sales_page_cannot_send_it(self):
        staff = new_test_user(self.env, login='gss_down_staff', groups='base.group_user')
        with self.assertRaises(AccessError):
            self.env['retail.smart.sales'].with_user(staff).report_unreachable()
