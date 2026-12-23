from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestPoundSymbol(TransactionCase):

    def test_the_pound_reads_in_arabic_after_the_figure(self):
        """after the figure, not Odoo's «LE». Written by a <function>
        because base seeds the currency noupdate and a record with its id is skipped."""
        pound = self.env.ref('base.EGP')
        self.assertEqual((pound.symbol, pound.position), ('ج.م', 'after'))
