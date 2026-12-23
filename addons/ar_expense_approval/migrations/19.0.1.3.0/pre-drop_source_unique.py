"""Drop the one-request-per-source constraint before the partial index replaces it.

_source_unique allowed one request per source for ever, so a month reopened and closed again
after Finance decided could only rewrite the decided request. _source_open_unique allows one
waiting request per source instead. Dropped here because Odoo builds the new index under a new
name and leaves a constraint the code no longer declares in the table, still refusing the second
request.
"""


def migrate(cr, version):
    cr.execute("ALTER TABLE retail_expense_approval "
               "DROP CONSTRAINT IF EXISTS retail_expense_approval_source_unique")
    cr.execute("DELETE FROM ir_model_constraint "
               "WHERE name = 'retail_expense_approval_source_unique'")
    cr.execute("DELETE FROM ir_model_data WHERE model = 'ir.model.constraint' "
               "AND module = 'ar_expense_approval' "
               "AND name = 'constraint_retail_expense_approval_source_unique'")
