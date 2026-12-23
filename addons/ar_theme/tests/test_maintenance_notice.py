"""Somebody working while a release goes out is told the system is being updated, not that the
connection was lost."""
from odoo.tests import TransactionCase, tagged
from odoo.tools.misc import file_open
from odoo.tools.translate import code_translations


@tagged('post_install', '-at_install')
class TestMaintenanceNotice(TransactionCase):

    def _source(self):
        with file_open('ar_theme/static/src/maintenance_notice.js') as script:
            return script.read()

    def test_the_backend_carries_the_notice(self):
        paths = [path for path, *_ in self.env['ir.asset']._get_asset_paths('web.assets_backend', {})]
        self.assertTrue(
            any(path.endswith('ar_theme/static/src/maintenance_notice.js') for path in paths))

    def test_it_stands_in_front_of_odoos_own_notice(self):
        """One notice, not two: it has to be asked before «Connection lost», which is at 98."""
        source = self._source()
        self.assertIn('sequence: 97', source)
        self.assertIn('ConnectionLostError', source)

    def test_only_the_maintenance_page_is_called_an_update(self):
        """A 503 that is not the release's page, or no answer at all, keeps Odoo's wording."""
        source = self._source()
        self.assertIn('response.status === 503', source)
        self.assertIn('MAINTENANCE_MARK = "retail-maintenance"', source)
        self.assertIn('Connection lost. Trying to reconnect...', source)

    def test_the_notice_is_in_arabic(self):
        translations = {
            message['id']: message['string']
            for message in code_translations.get_web_translations('ar_theme', 'ar_001')['messages']}
        for message in (
                "The system is being updated and will be back in a few minutes. "
                "Everything already saved is safe.",
                "The system is back. Carry on."):
            self.assertIn(message, translations)
            self.assertNotEqual(translations[message], message)
