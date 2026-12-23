"""What the integration of the fix rounds added between two groups' files."""
from odoo.tests import tagged

from .common import SalesMirrorCase


@tagged('post_install', '-at_install')
class TestIntegration(SalesMirrorCase):

    def test_a_shortage_found_at_a_count_opens_alone(self):
        loss = self.page('loss')
        short = self.kpi(loss, 'count_short')
        # The only count settlement of the made-up chain found 35 missing at Giza: 35 found short,
        # never money below zero; the netted card is a difference, shown signed.
        self.assertEqual(short['value'], 35.0)
        opened = self.drill(short['drill'])
        self.assertAlmostEqual(sum(r['net'] for r in opened['rows']), 35.0, places=2)
        self.assertEqual((self.kpi(loss, 'count')['value'], self.kpi(loss, 'count')['kind']), (-35.0, 'signed_amount'))

    def test_our_margin_is_read_against_how_reliable_the_chains_is(self):
        facts = self.page('own')['facts']
        # One cheese line of four carries a carton's cost in October: a quarter of the chain's lines.
        self.assertIn('chain_bad', facts)
        self.assertIsNotNone(facts['chain_bad'])
