"""Rewrite the stored deduction and advance names with the type in Arabic.

Same fix as the travel requests: the name was built from the raw English selection. The compute
now writes the Arabic label; this recomputes the names already stored. A charge already carried by
a payslip is frozen against edits, which is why the column is written directly: the name is a
label, not a figure, and changing its language changes nothing anybody signed.
"""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Charge = env['retail.salary.charge']
    lang = env['res.lang']._get_code('ar_001') or 'en_US'
    labels = dict(Charge._fields['charge_type']._description_selection(
        Charge.with_context(lang=lang).env))
    for charge in Charge.search([]):
        name = "%s - %s - %.2f" % (charge.employee_id.name or '',
                                   labels.get(charge.charge_type, ''), charge.amount or 0.0)
        cr.execute("UPDATE retail_salary_charge SET name = %s WHERE id = %s",
                   (name, charge.id))
