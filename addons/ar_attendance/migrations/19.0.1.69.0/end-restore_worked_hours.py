"""The attendances whose hours read 0:00 with a check-in and a later check-out, worked out again, in every month (: a closed month is still read once it is closed).

An open month's attendance is worked out through the ORM, and its days judged again, so every
figure that follows from the hours follows. A closed month's figures went to payroll: its hours
are written alone, on the attendance and on its day, and nothing that was paid moves.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    Attendance = env['hr.attendance'].with_context(active_test=False)
    cr.execute("""
        SELECT id FROM hr_attendance
         WHERE check_in IS NOT NULL AND check_out > check_in
           AND coalesce(worked_hours, 0) = 0
    """)
    lost = Attendance.browse([row[0] for row in cr.fetchall()])
    if not lost:
        return
    Close = env['retail.attendance.month.close']
    Day = env['retail.attendance.day']
    closed, open_ = Attendance, Attendance
    for attendance in lost:
        day = attendance.retail_shift_day or attendance.check_in.date()
        if Close._retail_locked_days(attendance.employee_id, [day]):
            closed |= attendance
        else:
            open_ |= attendance

    for attendance in closed:
        hours = attendance._get_worked_hours_in_range(attendance.check_in, attendance.check_out)
        cr.execute("UPDATE hr_attendance SET worked_hours = %s WHERE id = %s",
                   (hours, attendance.id))
    if closed:
        cr.execute("""
            UPDATE retail_attendance_day d
               SET worked_hours = s.hours
              FROM (SELECT retail_day_id AS day_id, sum(worked_hours) AS hours
                      FROM hr_attendance
                     WHERE retail_day_id IN (SELECT retail_day_id FROM hr_attendance
                                                  WHERE id IN %s)
                  GROUP BY retail_day_id) s
             WHERE d.id = s.day_id
        """, (tuple(closed.ids),))
        env.invalidate_all()

    if open_:
        env.add_to_compute(Attendance._fields['worked_hours'], open_)
        open_.flush_recordset(['worked_hours'])
        for employee in open_.employee_id:
            mine = open_.filtered(lambda a: a.employee_id == employee)
            days = [a.retail_shift_day or a.check_in.date() for a in mine]
            Day._retail_rejudge_from(employee, min(days), max(days))
    env.flush_all()
    _logger.info("retail attendance: worked hours restored on %s attendances "
                 "(%s in closed months)", len(lost), len(closed))
