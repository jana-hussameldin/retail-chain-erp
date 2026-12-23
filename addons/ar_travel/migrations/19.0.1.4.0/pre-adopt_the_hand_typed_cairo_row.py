"""Adopt the Cairo row somebody typed by hand into the seeded governorate list.

The tariff table held whatever HR had priced so far: one row, entered from the interface, with an
approved fare and no external id. This version seeds all twenty-seven governorates, Cairo among
them, so without this the data file would create a second Cairo beside the first. Two rows of one
name with different effective dates is worse than a duplicate -- _in_force takes the later date,
which is the seeded row carrying no fare, and the approved figure disappears behind something
that looks exactly like it.

WHY THIS IS SQL AND NOT THE ORM
A pre-migration runs before its own module's models are in the registry. Odoo rebuilds the
registry on every upgrade and walks the modules in dependency order, and for each one it runs the
pre-migrations FIRST, then loads the module's Python, then its data. So at this point
retail.governorate.tariff -- a model this very module defines -- does not exist yet, and
asking the environment for it raises KeyError. It did, on production.

Moving the work to a post-migration would fix the KeyError and break the purpose: the data file
loads in between, so the seeded Cairo would already have been created and there would be two.
Before the data file is the only moment this can happen, and SQL is what works there. The table
and its columns are already in the database -- this module has been installed for weeks -- so
nothing here depends on the registry at all.

`name` is a translated column, which in Odoo 19 means jsonb keyed by language. The rename walks
the keys and replaces only the ones still holding the misspelling, so a row somebody has already
corrected in one language keeps that correction in the others.

Guarded and idempotent: it does nothing once the external id exists, and nothing if there is no
hand-typed row to adopt.
"""
import logging

_logger = logging.getLogger(__name__)

XMLID_MODULE = 'ar_travel'
XMLID_NAME = 'gov_cairo'
MODEL = 'retail.governorate.tariff'
TABLE = 'retail_governorate_tariff'
TYPED = 'قاهره'
CORRECT = 'القاهرة'


def migrate(cr, version):
    if not version:
        return

    cr.execute(
        "SELECT 1 FROM ir_model_data WHERE module = %s AND name = %s",
        (XMLID_MODULE, XMLID_NAME))
    if cr.fetchone():
        return

    cr.execute(
        "SELECT id, name ->> 'en_US' FROM %s WHERE name ->> 'en_US' IN (%%s, %%s) ORDER BY id "
        "LIMIT 1" % TABLE,
        (TYPED, CORRECT))
    row = cr.fetchone()
    if not row:
        return

    record_id, current_name = row
    if current_name == TYPED:
        cr.execute(
            "UPDATE %s SET name = ("
            "    SELECT jsonb_object_agg(key, CASE WHEN value = %%s THEN %%s ELSE value END)"
            "    FROM jsonb_each_text(name)"
            ") WHERE id = %%s" % TABLE,
            (TYPED, CORRECT, record_id))

    cr.execute(
        "INSERT INTO ir_model_data (module, name, model, res_id, noupdate, create_uid, write_uid,"
        " create_date, write_date) VALUES (%s, %s, %s, %s, true, 1, 1, now(), now())",
        (XMLID_MODULE, XMLID_NAME, MODEL, record_id))

    _logger.info(
        "adopted the hand-typed Cairo row (id %(id)s) as %(module)s.%(name)s, keeping its fare",
        {'id': record_id, 'module': XMLID_MODULE, 'name': XMLID_NAME})
