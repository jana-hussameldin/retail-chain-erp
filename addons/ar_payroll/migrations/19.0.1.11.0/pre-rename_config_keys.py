"""Carry this module's ir.config_parameter keys across the rename to ar_payroll.

Six keys, and four of them are run-once markers -- which is what makes this the sharpest edge in
the whole rename. A marker's entire job is to answer "have I already done this?", and it answers
by key. Rename the module without moving the row and every one of them answers "no":

  charges_rule_linked / overtime_rule_linked / lateness_rule_linked
      re-attach CHARGES, OT and LATE to the salary structure. The link lives in a many2many on a
      record inside a noupdate block, so it cannot be expressed in the data file -- these
      functions exist precisely because the rule was created, was correct, and did nothing. Re-
      running them would re-attach a rule HR had deliberately detached, and would do it silently
      on the next upgrade after that, and the one after.

  unused_apps_hidden
      re-hides Calendar, Discuss, Leaves and Tests. Leaves is hidden because the leave module is
      deferred and its policy is not approved, so a visible app invites somebody to record leave
      against rules that do not exist yet. Re-running it would reverse a deliberate decision to
      open an app, without anybody being told.

The remaining two (days_per_month, advance_max_percent) are ordinary settings. They still move,
because a value left under the old key is a value the code no longer reads: advance_max_percent
would fall back to its coded default and the 20%-of-basic advance ceiling would quietly become
whatever the constant says instead of what the company set.

pre- rather than post-: the module's data files call these functions during load, so a post-
script would run after the re-linking had already happened.
"""
import logging

_logger = logging.getLogger(__name__)

RENAMED_KEYS = [
    # Run-once markers. Losing these re-runs a decision.
    ('retail_payroll.charges_rule_linked', 'ar_payroll.charges_rule_linked'),
    ('retail_payroll.overtime_rule_linked', 'ar_payroll.overtime_rule_linked'),
    ('retail_payroll.lateness_rule_linked', 'ar_payroll.lateness_rule_linked'),
    ('retail_payroll.unused_apps_hidden', 'ar_payroll.unused_apps_hidden'),
    # Settings. Losing these silently reverts them to the coded default.
    ('retail_payroll.days_per_month', 'ar_payroll.days_per_month'),
    ('retail_payroll.advance_max_percent', 'ar_payroll.advance_max_percent'),
]


def migrate(cr, version):
    if not version:
        return

    carried = 0
    for old_key, new_key in RENAMED_KEYS:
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
            carried += 1
            _logger.info("retail: config key %s -> %s (value %s kept)", old_key, new_key, row[0])
        else:
            _logger.info("retail: no %s to rename; it was never set here", old_key)

    _logger.info("retail: %d of %d payroll config keys carried across the rename",
                 carried, len(RENAMED_KEYS))
