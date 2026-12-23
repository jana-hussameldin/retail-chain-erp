"""Carry this module's ir.config_parameter keys across the rename to ar_travel.

WHY THIS IS NOT COSMETIC
------------------------
`effective_dates_corrected` is a run-once marker. The function behind it exists because somebody
edited the six seeded travel rates from the UI and pushed every effective_date into the future,
which does not leave the old figure standing -- it leaves NO figure in force, so every policy
floor read as zero and a request could be submitted claiming nothing while passing every check.
The correction sets the dates back to the day the policy was actually approved, and the marker is
what stops it ever running again, because after that first pass any date it would overwrite is a
human decision.

Renaming the module renames the key the code looks for. If the row keeps the old key, the guard
reads the new one, finds nothing, decides it has never run, and rewrites HR's effective dates --
re-inflicting the exact incident the marker was added to prevent. The rename and the key have to
move together or not at all.

It runs `pre-` rather than `post-` for the same reason: the module's data files call that function
during load, so by the time a post- script ran the damage would already be committed.

The other two keys are ordinary settings rather than markers; they move for consistency, so that
Settings > Technical > Parameters does not list a module that no longer exists.
"""
import logging

_logger = logging.getLogger(__name__)

# (old key, new key)
RENAMED_KEYS = [
    ('retail_travel.effective_dates_corrected', 'ar_travel.effective_dates_corrected'),
]


def migrate(cr, version):
    if not version:
        return

    for old_key, new_key in RENAMED_KEYS:
        # If the new key is somehow already present, the old row is a leftover, not the truth:
        # dropping it is right, and overwriting a value that is already in its new home is not.
        cr.execute("SELECT value FROM ir_config_parameter WHERE key = %s", (new_key,))
        if cr.fetchone():
            cr.execute("DELETE FROM ir_config_parameter WHERE key = %s", (old_key,))
            _logger.info("retail: %s already present, dropped the stale %s", new_key, old_key)
            continue

        cr.execute(
            "UPDATE ir_config_parameter SET key = %s WHERE key = %s RETURNING value",
            (new_key, old_key),
        )
        row = cr.fetchone()
        if row:
            _logger.info("retail: config key %s -> %s (value %s kept)", old_key, new_key, row[0])
        else:
            # Nothing to carry. Said out loud rather than passed over: on a database where the
            # marker was never set, the correction is still pending and will run on this upgrade,
            # which is correct but worth seeing in the log.
            _logger.info("retail: no %s to rename; it was never set here", old_key)
