"""Two things the switch to a permission balance in minutes leaves behind.

The 15-minute grace period first: every branch was seeded with 16, so the value is moved only where
it is still the seeded one. A branch whose grace HR has set to something else on purpose is not
touched.

Then the days already judged. They spent permissions by count, so nothing on them says how many
minutes that was, and a month that straddles the change would otherwise start its balance from
zero while carrying permissions already taken. One permission is one hour of balance. The days are
recalculated by the scheduled rebuild anyway; this is for the ones that never are again -- a month
that gets closed.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return

    cr.execute("UPDATE retail_branch_policy SET grace_minutes = 15 WHERE grace_minutes = 16")
    _logger.info("grace period moved from the seeded 16 to 15 on %s policies", cr.rowcount)

    cr.execute("""
        UPDATE retail_attendance_day
           SET permission_minutes_charged = 60
         WHERE permission_used AND COALESCE(permission_minutes_charged, 0) = 0
    """)
    _logger.info("%s days that spent a permission were given one hour of balance", cr.rowcount)
