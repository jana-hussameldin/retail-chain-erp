"""One repayment for each advance that had already been recovered, dated and linked to the payslip
that recovered it, so the residual and the no-second-advance rule read exactly as before."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    cr.execute("SELECT to_regclass('retail_amount_repaid_before_instalments')")
    if not cr.fetchone()[0]:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    cr.execute("SELECT id, amount_repaid, payslip_id, date "
               "FROM retail_amount_repaid_before_instalments")
    rows = cr.fetchall()
    Repayment = env['retail.advance.repayment']
    for advance_id, amount, payslip_id, date in rows:
        if Repayment.search_count([('advance_id', '=', advance_id)]):
            continue
        Repayment.create({'advance_id': advance_id, 'amount': amount,
                          'payslip_id': payslip_id or False, 'date': date})
    cr.execute("DROP TABLE retail_amount_repaid_before_instalments")
