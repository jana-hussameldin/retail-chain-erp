"""amount_repaid stops being a stored figure a payslip wrote and becomes the sum of the repayment
records (one per instalment). The upgrade recomputes it from records that do not exist yet, so the
figure already recovered is set aside here and turned into a repayment in post-migrate."""


def migrate(cr, version):
    cr.execute("""
        CREATE TABLE IF NOT EXISTS retail_amount_repaid_before_instalments AS
        SELECT id, amount_repaid, payslip_id, date
          FROM retail_salary_charge
         WHERE charge_type = 'advance' AND COALESCE(amount_repaid, 0) > 0
    """)
