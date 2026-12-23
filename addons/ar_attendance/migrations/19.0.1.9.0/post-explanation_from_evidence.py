"""Recover the evidence behind 1657 stored sentences, then throw the sentences away.

`explanation` used to be a stored Text holding a rendered sentence, so its language was fixed at
calculation time. Every existing row was English and no amount of translating the catalogue could
reach it -- and a closed month is never recalculated, so those rows would have stayed English for
good. The field is now built when it is read, from evidence stored alongside the figures.

The new columns have to be filled for rows that already exist, or every old day would render a
sentence missing its reason and quoting a zero grace period.

Almost everything is recoverable from data already on the row: which step was charged follows from
deduction_days, and the policy numbers come from the policy the day was judged under. The one
thing that was ONLY ever recorded in prose is why a permission did not cover the day, so it is
read back out of the prose -- which is safe here precisely because this text was machine-generated
by us and never edited: the four phrases are ours and they are exact.

The old column is dropped afterwards. Left in place it would be a second, staler answer to the
same question sitting next to the real one, and the next person to write a report would find it
first.
"""
import logging

_logger = logging.getLogger(__name__)

# The four phrases the old code emitted, mapped back to the reason that produced them.
REFUSAL_PHRASES = (
    ('at most', 'too_long'),
    ('same day cannot both be covered', 'two_in_a_day'),
    ('requested in advance', 'needs_request'),
)


def migrate(cr, version):
    cr.execute("""
        select 1 from information_schema.columns
         where table_name = 'retail_attendance_day' and column_name = 'explanation'
    """)
    if not cr.fetchone():
        _logger.info("retail attendance: no stored explanation column; nothing to recover")
        return

    # --- the policy numbers the sentences quote, stamped onto the day as they stood
    cr.execute("""
        update retail_attendance_day d
           set grace_minutes_applied     = coalesce(p.grace_minutes, 0),
               permissions_allowed       = coalesce(p.permissions_per_month, 0),
               permission_limit_applied  = coalesce(p.permission_max_minutes, 0)
          from retail_branch_policy p
         where d.policy_id = p.id
    """)
    stamped = cr.rowcount

    # --- which rung was charged, from the figure itself
    cr.execute("""
        update retail_attendance_day
           set deduction_step = case
                 when deduction_days = 0.5  then 'half'
                 when deduction_days = 0.25 then 'quarter'
                 else 'actual' end
         where state = 'deduction' and deduction_step is null
    """)
    stepped = cr.rowcount

    # --- the reason a permission was refused, read back out of the sentence that reported it
    cr.execute("""
        select id, explanation from retail_attendance_day
         where state in ('warning', 'deduction')
           and coalesce(missing_punch, false) = false
           and permission_refusal is null
    """)
    buckets = {}
    for row_id, text in cr.fetchall():
        reason = 'no_balance'
        for phrase, code in REFUSAL_PHRASES:
            if phrase in (text or ''):
                reason = code
                break
        buckets.setdefault(reason, []).append(row_id)

    for reason, ids in buckets.items():
        cr.execute(
            "update retail_attendance_day set permission_refusal = %s where id in %s",
            (reason, tuple(ids)))

    cr.execute("alter table retail_attendance_day drop column explanation")

    _logger.info(
        "retail attendance: explanation is now built on read -- %s days stamped with the "
        "policy they were judged under, %s given a deduction step, %s given a refusal reason "
        "(%s), and the stored column dropped",
        stamped, stepped, sum(len(v) for v in buckets.values()),
        ", ".join("%s=%s" % (k, len(v)) for k, v in sorted(buckets.items())))
