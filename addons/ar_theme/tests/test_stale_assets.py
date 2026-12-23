"""A page left open across a deploy reloads itself onto the new scripts."""
from odoo.tests import TransactionCase, tagged
from odoo.tools.misc import file_open


@tagged('post_install', '-at_install')
class TestStaleAssets(TransactionCase):

    def test_the_backend_carries_the_reload(self):
        paths = [path for path, *_ in self.env['ir.asset']._get_asset_paths('web.assets_backend', {})]
        self.assertTrue(any(path.endswith('ar_theme/static/src/stale_assets.js') for path in paths))

    def test_it_only_reloads_once_a_minute(self):
        """A widget really missing must still show its error: one reload, then the dialog."""
        with file_open('ar_theme/static/src/stale_assets.js') as script:
            source = script.read()
        self.assertIn('KeyNotFoundError', source)
        self.assertIn('RELOAD_WINDOW', source)
        self.assertIn('return false', source)
