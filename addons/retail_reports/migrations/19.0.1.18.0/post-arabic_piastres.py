"""Amounts in words ended in the English "Piastres" on the Arabic overtime sheet, payslips report,
HR letter and bank letter: Odoo ships the pound's own name in Arabic and not its hundredth."""


def migrate(cr, version):
    cr.execute("""
        UPDATE res_currency
           SET currency_subunit_label = currency_subunit_label || '{"ar_001": "قرش"}'::jsonb
         WHERE name = 'EGP' AND COALESCE(currency_subunit_label->>'ar_001', 'Piastres') = 'Piastres'
           AND EXISTS (SELECT 1 FROM res_lang WHERE code = 'ar_001' AND active)""")
