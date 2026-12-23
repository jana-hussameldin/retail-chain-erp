"""Carry this module's ir.config_parameter keys across the rename to ar_attendance.

The one that must not be lost is `overtime_defaults_seeded`. It guards the pass that decides
which branch policies are entitled to overtime, and entitlement is a BOOLEAN -- which is exactly
why a marker is used here instead of the usual "only touch it if it still holds the seeded value"
guard. False can mean "the seeding function wrote it" or "somebody switched this branch off on
purpose", and nothing in the value itself tells the two apart. Lose the marker and the next
upgrade re-seeds entitlement over a decision a person made.

The rest are settings, and losing one is not neutral either: the pairing engine reads
duplicate_window_seconds to decide whether two scans twelve seconds apart are one arrival or two,
and falling back to the coded default silently changes how a real day is interpreted.

Two keys here are already dead -- night_shift_max_hours and night_shift_start_hour, left behind
when the pairing rule stopped asking "is this a night shift?" and started asking "is this inside
the scheduled shift window?". They are renamed rather than deleted, because a refactor moving
identities is not the place to decide that somebody's data is rubbish. They are reported instead,
so the decision to drop them is taken deliberately and separately.

pre- rather than post-: the module's data files run the seeding functions during load, so a post-
script would arrive after the re-seeding it exists to prevent.
"""
import logging

_logger = logging.getLogger(__name__)

RENAMED_KEYS = [
    # Run-once marker. Losing this re-seeds overtime entitlement over HR's own choices.
    ('retail_attendance.overtime_defaults_seeded', 'ar_attendance.overtime_defaults_seeded'),
    # Live settings the engines read at runtime.
    ('retail_attendance.duplicate_window_seconds', 'ar_attendance.duplicate_window_seconds'),
    ('retail_attendance.open_punch_grace_hours', 'ar_attendance.open_punch_grace_hours'),
    ('retail_attendance.shift_length_warning_hours', 'ar_attendance.shift_length_warning_hours'),
    ('retail_attendance.timezone', 'ar_attendance.timezone'),
    ('retail_attendance.employees_per_run', 'ar_attendance.employees_per_run'),
]

# Settings whose code was removed; carried across so nothing is silently deleted, and named here
# so the leftover is visible rather than mysterious.
DEAD_KEYS = [
    ('retail_attendance.night_shift_max_hours', 'ar_attendance.night_shift_max_hours'),
    ('retail_attendance.night_shift_start_hour', 'ar_attendance.night_shift_start_hour'),
]


def migrate(cr, version):
    if not version:
        return

    carried = []
    for old_key, new_key in RENAMED_KEYS + DEAD_KEYS:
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
            carried.append(new_key)
            _logger.info("retail: config key %s -> %s (value %s kept)", old_key, new_key, row[0])

    _logger.info("retail: %d attendance config keys carried across the rename", len(carried))

    dead_present = []
    for _old, new_key in DEAD_KEYS:
        cr.execute("SELECT 1 FROM ir_config_parameter WHERE key = %s", (new_key,))
        if cr.fetchone():
            dead_present.append(new_key)
    if dead_present:
        _logger.warning(
            "retail: %s are settings whose code was removed with the night-shift pairing rule. "
            "They were renamed rather than deleted; dropping them is a separate decision.",
            ", ".join(dead_present))
