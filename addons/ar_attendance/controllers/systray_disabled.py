"""Close the top-bar check-in button.

THE DECISION
Attendance here is what the terminals recorded. The systray button is a second way for
hr.attendance rows to appear -- a person clicking a clock in the corner of the web client --
and the two answers do not agree: the clock records the moment somebody opened Odoo, the reader
records the moment they walked in. Worse, hr.attendance refuses overlapping records for one
employee, so a self check-in left open can stop the pairing cron filing the real punch. There
was one such open record in the live database.

So the fingerprint is the only way in, with ONE exception, and it is deliberate: an attendance
that a person decides on, through the manual route in retail_manual_attendance.py. That one
is limited to HR, requires a written reason, and stamps who decided and
when -- so "where did this record come from" always has an answer. The systray button answers
that question with "somebody clicked something", which is the difference.

WHAT IS CLOSED
`display_systray` is forced false rather than being left to the company setting it normally
comes from: the setting is reachable from Settings and a toggle nobody remembers flipping would
put the button back. And the write endpoint refuses regardless, because hiding a button is not
the same as closing the route behind it -- a stale browser tab still has it.

The read endpoint stays open. It reports hours worked today and is what the rest of the web
client asks for; it creates nothing.
"""
from odoo import _, http
from odoo.addons.hr_attendance.controllers.main import HrAttendance
from odoo.exceptions import UserError


class RetailSystrayDisabled(HrAttendance):

    @http.route('/hr_attendance/systray_check_in_out', type="jsonrpc", auth="user")
    def systray_attendance(self, latitude=False, longitude=False):
        raise UserError(_(
            "Attendance is recorded by the branch fingerprint readers, so checking in from here "
            "is switched off.\n\n"
            "If a scan is missing, HR can confirm the day by hand from the "
            "punch it stands in for -- that route records who decided and why."))

    @http.route('/hr_attendance/attendance_user_data', type="jsonrpc", auth="user", readonly=True)
    def user_attendance_data(self):
        data = super().user_attendance_data()
        if data:
            data['display_systray'] = False
        return data
