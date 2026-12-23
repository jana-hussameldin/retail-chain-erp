"""Remove the ir.model rows left behind by the retired payroll approval.

The previous script deleted the external IDs of the models it removed. That orphans rather than
deletes: the ir.model rows stayed, with no xmlid, and Odoo reported them on every load as
"declared but cannot be loaded". It is the same mistake that left a dead menu on screen earlier
the same day, made again within hours, which is why the rule is now written down twice.

Done in SQL rather than through the ORM because ir.model.fields.unlink refuses with "This column
contains module data and cannot be removed!" for fields a module declared -- a guard that is right
when a module still exists and unhelpful when it does not.

The distinction from the mistake being fixed: this removes the RECORD, its fields, and their
external IDs together. Deleting the xmlid alone is what created the orphan.
"""
import logging

_logger = logging.getLogger(__name__)

GONE = (
    'retail.payroll.approval',
    'retail.payroll.approval.line',
    'retail.payroll.refusal.wizard',
)


def migrate(cr, version):
    cr.execute("select id, model from ir_model where model in %s", (GONE,))
    rows = cr.fetchall()
    if not rows:
        _logger.info("retail payroll: no orphaned model rows to remove")
        return
    model_ids = tuple(r[0] for r in rows)

    cr.execute("select id from ir_model_fields where model in %s", (GONE,))
    field_ids = tuple(r[0] for r in cr.fetchall())

    if field_ids:
        cr.execute("""delete from ir_model_data
                       where model = 'ir.model.fields' and res_id in %s""", (field_ids,))
        cr.execute("delete from ir_model_fields where id in %s", (field_ids,))

    cr.execute("""delete from ir_model_data
                   where model = 'ir.model' and res_id in %s""", (model_ids,))
    cr.execute("""delete from ir_model_access where model_id in %s""", (model_ids,))
    cr.execute("""delete from ir_rule where model_id in %s""", (model_ids,))
    cr.execute("delete from ir_model where id in %s", (model_ids,))

    _logger.warning(
        "retail payroll: removed %s orphaned model row(s) and %s field row(s) left by the "
        "retired approval: %s. Record, fields and external IDs together -- deleting the xmlid "
        "alone is what created the orphan in the first place.",
        len(model_ids), len(field_ids), [r[1] for r in rows])
