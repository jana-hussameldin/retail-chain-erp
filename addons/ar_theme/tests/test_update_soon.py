"""The people inside the system are told a few minutes before an update starts."""
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tools.misc import file_open
from odoo.tools.translate import code_translations

from odoo.addons.ar_theme.models.retail_update_notice import GRACE, PARAM


@tagged('post_install', '-at_install')
class TestUpdateSoon(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Notice = self.env['retail.update.notice']
        # A copy of the real database may carry the notice of its last update.
        self.env['ir.config_parameter'].sudo().set_param(PARAM, False)

    def test_nothing_is_pending_until_an_update_is_announced(self):
        self.assertFalse(self.Notice._pending())

    def test_an_announcement_is_handed_out_with_the_seconds_left(self):
        at = self.Notice._announce(5)
        pending = self.Notice._pending()
        self.assertEqual(pending['id'], fields.Datetime.to_string(at))
        self.assertAlmostEqual(pending['left'], 300, delta=5)

    def test_it_reaches_every_open_page_over_the_bus(self):
        sent = []
        with patch.object(type(self.env['bus.bus']), '_sendone',
                          lambda bus, target, kind, message: sent.append((target, kind, message))):
            self.Notice._announce(5)
        self.assertEqual(len(sent), 1)
        target, kind, message = sent[0]
        self.assertEqual((target, kind), ('broadcast', 'retail_update_soon'))
        self.assertAlmostEqual(message['left'], 300, delta=5)

    def test_it_ends_by_itself_after_the_announced_minute(self):
        """Nothing takes the notice down: a deploy that stopped half way leaves no bar behind."""
        now = fields.Datetime.now()
        Parameter = self.env['ir.config_parameter'].sudo()
        Parameter.set_param(PARAM, fields.Datetime.to_string(now - timedelta(seconds=GRACE - 30)))
        self.assertLess(self.Notice._pending()['left'], 0)
        Parameter.set_param(PARAM, fields.Datetime.to_string(now - timedelta(seconds=GRACE + 30)))
        self.assertFalse(self.Notice._pending())

    def test_the_backend_carries_the_bar(self):
        paths = [path for path, *_ in self.env['ir.asset']._get_asset_paths('web.assets_backend', {})]
        for name in ('update_soon.js', 'update_soon.xml', 'update_soon.scss'):
            self.assertTrue(
                any(path.endswith('ar_theme/static/src/update_soon/' + name) for path in paths), name)

    def test_the_bar_listens_to_the_bus_and_reads_the_session(self):
        with file_open('ar_theme/static/src/update_soon/update_soon.js') as script:
            source = script.read()
        self.assertIn('bus_service.subscribe("retail_update_soon", takeNotice)', source)
        self.assertIn('takeNotice(session.retail_update_soon)', source)
        self.assertIn('registry.category("main_components").add("retail_update_soon"', source)

    def test_the_bar_is_in_arabic(self):
        translations = {
            message['id']: message['string']
            for message in code_translations.get_web_translations('ar_theme', 'ar_001')['messages']}
        for message in (
                "The system will be updated at %(time)s for a few minutes. "
                "Save your work before then.",
                "The update is starting now and takes a few minutes.",
                "Update at %(time)s. Save your work.",
                "%(time)s left",
                "Got it"):
            self.assertIn(message, translations)
            self.assertNotEqual(translations[message], message)
        self.assertIn('%(time)s', translations["%(time)s left"])


@tagged('post_install', '-at_install')
class TestUpdateSoonSession(HttpCase):

    def test_a_page_opened_in_between_is_told_too(self):
        self.env['ir.config_parameter'].sudo().set_param(PARAM, False)
        self.authenticate('admin', 'admin')
        info = self.make_jsonrpc_request('/web/session/get_session_info')
        self.assertIs(info['retail_update_soon'], False)
        self.env['retail.update.notice']._announce(5)
        info = self.make_jsonrpc_request('/web/session/get_session_info')
        self.assertAlmostEqual(info['retail_update_soon']['left'], 300, delta=10)
