from odoo import api, models


class IrHttp(models.AbstractModel):
    """Hide the systray check-in button before the web client draws it.

    The button's visibility is decided twice: once from the lazy session, which is what the
    browser reads on load, and once from /hr_attendance/attendance_user_data, which it reads
    afterwards. Closing only the second leaves the button on screen for the first few seconds of
    every page load, long enough to click. Both are forced to the same answer here; why the
    button is closed at all is in controllers/systray_disabled.py.
    """
    _inherit = 'ir.http'

    @api.model
    def lazy_session_info(self):
        info = super().lazy_session_info()
        if info.get('attendance_user_data'):
            info['attendance_user_data']['display_systray'] = False
        return info
