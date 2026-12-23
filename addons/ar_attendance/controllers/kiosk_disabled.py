"""Close Odoo's attendance kiosk.

The kiosk is a tablet left in a doorway that staff tap to check themselves in. That is not how
attendance is collected here: the terminals do it, and the branch agent posts the result. Leaving
the kiosk reachable means a second, competing way for hr.attendance rows to appear -- and because
hr.attendance refuses overlapping records per employee, a self check-in can make the pairing cron
unable to file a real punch.

The screen is the smaller half of the reason. These endpoints ship with `auth='public'` and are
guarded only by the company's kiosk token, which lives in a URL and is meant to sit open on an
unattended tablet:

    /hr_attendance/set_badge writes hr.employee.barcode for any employee id
    /hr_attendance/create_employee creates an hr.employee from a name
    /hr_attendance/get_employees_without_badge lists employees

`set_badge` matters more here than it does in a stock installation: a badge number is one half of
what retail.device.enrolment uses to decide whose attendance a scan is. And `create_employee`
became easier to reach the moment the national ID stopped being required at model level -- a
constraint that used to refuse a name-only employee now allows one.

So the whole kiosk surface is closed, not only the page. Nothing here touches the hr.attendance
model, the systray, or anything the pairing cron depends on.

The top-bar check-in button is a different feature -- `auth='user'`, for logged-in staff rather
than a public tablet -- and was left alone here on the grounds that it needed its own decision.
That decision has since been taken and lives in systray_disabled.py: it is closed too, for the
same reason the kiosk is, and the manual route is what remains for a day somebody has to decide
by hand.
"""
from odoo import http
from odoo.addons.hr_attendance.controllers.main import HrAttendance
from odoo.http import request

# Same shape for every refused JSON endpoint. Deliberately not an exception: the kiosk front end
# would render a traceback dialog, and there is no kiosk here to render it.
_DISABLED = {'status': 'error', 'error': 'kiosk_disabled'}


class RetailKioskDisabled(HrAttendance):
    """Every kiosk route, answered as if it were not there.

    404 rather than a message, for the page routes: a message would confirm the URL exists and
    invite somebody to look for a way round it.
    """

    # ---------------------------------------------------------------- the page

    @http.route(["/hr_attendance/<token>"], type='http', auth='public', website=True, sitemap=False)
    def open_kiosk_mode(self, token, from_trial_mode=False):
        return request.not_found()

    @http.route('/hr_attendance/kiosk_mode_menu/<int:company_id>', auth='user', type='http')
    def kiosk_menu_item_action(self, company_id):
        return request.not_found()

    # ---------------------------------------------------------------- the endpoints behind it

    @http.route('/hr_attendance/get_employees_without_badge', type='jsonrpc', auth='public')
    def get_employees_without_badge(self, token, name=None, limit=20):
        return _DISABLED

    @http.route('/hr_attendance/set_badge', type='jsonrpc', auth='public')
    def set_badge(self, employee_id, badge, token):
        return _DISABLED

    @http.route('/hr_attendance/create_employee', type='jsonrpc', auth='public')
    def create_employee(self, name, token):
        return False

    @http.route('/hr_attendance/attendance_employee_data', type="jsonrpc", auth="public")
    def employee_attendance_data(self, token, employee_id):
        return _DISABLED

    @http.route('/hr_attendance/attendance_barcode_scanned', type="jsonrpc", auth="public")
    def attendance_barcode_scanned(self, barcode, token):
        return _DISABLED

    @http.route('/hr_attendance/manual_selection', type="jsonrpc", auth="public")
    def manual_selection(self, token, employee_id, pin_code):
        return _DISABLED

    @http.route('/hr_attendance/employees_infos', type="jsonrpc", auth="public")
    def employees_infos(self, token, **kwargs):
        return _DISABLED

    @http.route('/hr_attendance/set_settings', type="jsonrpc", auth="public")
    def set_settings(self, token, **kwargs):
        return _DISABLED

    @http.route('/hr_attendance/kiosk_keepalive', auth='user', type='jsonrpc')
    def kiosk_keepalive(self):
        return {}
