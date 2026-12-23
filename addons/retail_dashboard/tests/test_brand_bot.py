import base64
import io

from PIL import Image

from odoo.tests import TransactionCase, tagged


def _png(colour):
    out = io.BytesIO()
    Image.new('RGB', (4, 4), colour).save(out, 'PNG')
    return base64.b64encode(out.getvalue())


@tagged('post_install', '-at_install')
class TestBrandBot(TransactionCase):

    def test_the_bot_wears_the_parent_company_logo_not_a_branch_one(self):
        main = self.env.ref('base.main_company')
        main.logo = _png('red')
        branch = self.env['res.company'].create({'name': "Brand Bot Branch", 'sequence': -1,
                                                 'logo': _png('blue')})
        self.assertEqual(self.env['res.company'].search([], limit=1), branch)

        self.env['retail.task.board']._retail_brand_bot()

        bot = self.env.ref('base.partner_root')
        self.assertEqual(bot.image_128, main.partner_id.image_128)
