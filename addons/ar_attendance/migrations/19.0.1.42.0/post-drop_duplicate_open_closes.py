"""Delete the duplicate drafts the new overlap rule would otherwise trip over.

From this version two closes of one branch may not share a day in any state. The constraint runs
on every change of state, so a duplicate that got in before -- two open head-office closes of the
same month -- would make "Close the Month" fail on both, and HR officers cannot delete one.

Only a close that is still open and holds no day is deleted: that is a draft nobody has acted on,
and the one it duplicates covers the same days. Anything sent to the GM, closed, or holding days is
kept, and preferred as the survivor. A dropped draft's note is appended to the one kept.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    Close = env['retail.attendance.month.close']
    cr.execute("SELECT DISTINCT close_id FROM retail_attendance_day WHERE close_id IS NOT NULL")
    holding = {row[0] for row in cr.fetchall()}

    closes = Close.search([], order='id')
    # The survivor of each overlap is whichever comes first here, so the closes that must stay
    # are seen before any draft that could be dropped against them.
    ordered = sorted(closes, key=lambda c: (c.state == 'open', c.id not in holding, c.id))
    kept, dropped = [], Close
    for close in ordered:
        twin = next((k for k in kept
                     if k.department_id == close.department_id
                     and k.date_from <= close.date_to and k.date_to >= close.date_from), None)
        if twin is None or close.state != 'open' or close.id in holding:
            if twin is not None:
                _logger.warning("retail: close %s still overlaps close %s and was kept: it is "
                                "not an empty draft", close.id, twin.id)
            kept.append(close)
            continue
        if close.note and close.note.strip() not in (twin.note or ''):
            twin.note = '\n\n'.join(filter(None, [twin.note, close.note.strip()]))
        _logger.info("retail: dropping open close %s (%s), a duplicate of close %s",
                     close.id, close.display_name, twin.id)
        dropped |= close
    dropped.unlink()
