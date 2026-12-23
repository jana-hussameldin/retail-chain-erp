"""Move the governorate and the country of the private address back onto hr.version.

WHAT WAS BROKEN
Odoo 19 keeps the private address on hr.version and shows it on hr.employee through _inherits.
ar_hr relabelled the governorate and defaulted the country to Egypt by declaring both fields on
hr.employee, which did not customise Odoo's fields: it made two new stored columns on hr_employee,
with no groups, beside the real ones on hr_version. The employee form read and wrote the new
columns, the version kept its own, and any user without HR rights who opened Time Off's overview
got an AccessError for fields that were never meant to reach them.

WHAT THIS DOES
The employee form is where HR typed the address, so the hr_employee value is the one HR saw. It
goes onto the employee's current version, and onto any other version of theirs that has none.
Then the stray columns are dropped rather than left empty: a dead column with data in it is an
invitation to read it again.

Raw SQL, because a pre-migration runs before ar_hr's models are loaded. Pre and not post, so the
columns are gone before the new field definitions are set up.
"""
import logging

from odoo.tools.sql import SQL, column_exists

_logger = logging.getLogger(__name__)

COLUMNS = ('private_state_id', 'private_country_id')


def migrate(cr, version):
    if not version:
        return

    for column in COLUMNS:
        if not column_exists(cr, 'hr_employee', column):
            continue
        cr.execute(SQL(
            """
            UPDATE hr_version AS v
               SET %(column)s = e.%(column)s
              FROM hr_employee AS e
             WHERE v.employee_id = e.id
               AND e.%(column)s IS NOT NULL
               AND v.%(column)s IS DISTINCT FROM e.%(column)s
               AND (v.%(column)s IS NULL OR v.id = e.current_version_id)
            """,
            column=SQL.identifier(column),
        ))
        _logger.info("ar_hr: %s moved from hr_employee to %d version row(s)", column, cr.rowcount)
        cr.execute(SQL("ALTER TABLE hr_employee DROP COLUMN %s", SQL.identifier(column)))
