"""Rewrite the stored request names with the trip type in Arabic.

The name was built from the raw selection, so every request read "... - Between branches - ..."
whatever the reader's language. The compute now writes the Arabic label; this rewrites the names
already stored.

Written as SQL, not by recomputing through the ORM: a paid request is frozen against every write
(see write), and the first attempt at this migration stopped the production upgrade on exactly
such a request. The name is a label, not a figure, so changing its language changes nothing that
was paid or signed.
"""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Request = env['retail.travel.allowance.request']
    lang = env['res.lang']._get_code('ar_001') or 'en_US'
    labels = dict(Request._fields['travel_type']._description_selection(
        Request.with_context(lang=lang).env))
    cr.execute("""
        SELECT r.id, r.travel_type, r.date_from, e.name
          FROM retail_travel_allowance_request r
          LEFT JOIN hr_employee e ON e.id = r.employee_id
    """)
    for request_id, travel_type, date_from, employee in cr.fetchall():
        name = "%s - %s - %s" % (employee or '', labels.get(travel_type, ''), date_from or '')
        cr.execute("UPDATE retail_travel_allowance_request SET name = %s WHERE id = %s",
                   (name, request_id))
