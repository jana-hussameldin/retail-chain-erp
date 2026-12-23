"""Give the scans already parked for review the reason the engine now asks for.

The engine used to find a scan waiting on a late check-out by looking for its own Arabic sentence
in error_message; it now asks review_reason. The scans parked before this version carry the
sentence only, so the reason is read back out of it -- safe for the same reason the explanation
migration was: the sentences are ours, machine-written and never edited, and each begins the same
way whatever the day or shift inside it.
"""
import logging

_logger = logging.getLogger(__name__)

# (how the stored sentence starts, the reason that produced it). The first one is exact.
SENTENCES = (
    ('لا يوجد انصراف بعد هذه البصمة', 'no_check_out'),
    ('يوم راحة (%', 'rest_day'),
    ('لا توجد وردية محددة ليوم %', 'no_shift'),
    ('لا يوجد انصراف مطابق يوم %', 'no_pair_same_day'),
    ('البصمة قبل بداية وردية %', 'before_shift'),
    ('لا يوجد انصراف ضمن وردية %', 'outside_shift'),
    ('تعذّر إنشاء الحضور:%', 'create_failed'),
)


def migrate(cr, version):
    if not version:
        return
    total = 0
    for pattern, reason in SENTENCES:
        cr.execute("""
            UPDATE retail_attendance_punch
               SET review_reason = %s
             WHERE state = 'review' AND review_reason IS NULL AND error_message LIKE %s
        """, (reason, pattern))
        total += cr.rowcount
    _logger.info("retail: review reason recovered for %s parked scan(s)", total)
