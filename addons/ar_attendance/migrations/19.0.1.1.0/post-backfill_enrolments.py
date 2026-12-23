"""Turn the matches that already exist into terminal enrolments.

Before this version a punch was matched on hr.employee.barcode alone. That answer was right only
because exactly one terminal was connected; the pairing that actually identifies somebody is
(device, number on that device), and retail.device.enrolment now holds it.

Every punch already matched carries all three parts of that pairing -- device, number, employee --
so the table can be rebuilt from them exactly. Nothing is re-derived from barcode: doing that
would reintroduce the ambiguity this change removes.

Runs once, on the upgrade to 19.0.1.1.0. Note that this only happens because the manifest version
moved with it: odoo/modules/migration.py gates every script on
`installed < folder_version <= manifest`, so a script sitting under the version the manifest
already declares is skipped in silence.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    cr.execute("""
        select device_id, device_user_id, employee_id, count(*)
        from retail_attendance_punch
        where employee_id is not null
          and device_id is not null
          and device_user_id is not null
        group by device_id, device_user_id, employee_id
        order by device_id, device_user_id
    """)
    rows = cr.fetchall()
    _logger.info("retail: %s distinct (device, number, employee) pairings in matched punches",
                 len(rows))

    Enrolment = env['retail.device.enrolment'].with_context(active_test=False)
    created = skipped = conflicted = 0

    for device_id, code, employee_id, punches in rows:
        code = (code or '').strip()
        if not code:
            continue

        existing = Enrolment.search(
            [('device_id', '=', device_id), ('device_user_id', '=', code)], limit=1)
        if existing:
            if existing.employee_id.id != employee_id:
                # One number on one terminal matched to two different people historically. The
                # migration does not choose between them: it leaves the row alone and says so,
                # because guessing here would silently reassign somebody's attendance.
                conflicted += 1
                _logger.warning(
                    "retail: device %s number %s is enrolled to employee %s but %s punches are "
                    "matched to employee %s -- left for a human",
                    device_id, code, existing.employee_id.id, punches, employee_id,
                )
            else:
                skipped += 1
            continue

        Enrolment.create({
            'device_id': device_id,
            'device_user_id': code,
            'employee_id': employee_id,
            'note': "Backfilled on upgrade to 19.0.1.1.0 from %s already-matched punches." % punches,
        })
        created += 1

    _logger.info(
        "retail: enrolment backfill done -- %s created, %s already present, %s conflicting",
        created, skipped, conflicted,
    )
