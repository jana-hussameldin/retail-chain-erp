"""The forgotten-punch queue, each day marked with its likely cause.

A forgotten punch is the person's -- a warning, then a quarter day, then half -- unless HR decides
the scan was lost and confirms the day by hand. What HR asks first is whether the terminal was
working: if nobody else at the branch scanned around the time this one is missing, the terminal
was most likely off or cut from its power, and the day is a candidate for confirming; if others
scanned and this person did not, it is most likely the person.

A suggestion only, never a decision: the day is judged by the rules either way, and only HR's
confirmation changes it.
"""
from bisect import bisect_left
from datetime import timedelta

from odoo import api, fields, models

# Long enough to take in the colleagues on the same shift, short enough not to reach the next one.
QUIET_WINDOW = timedelta(minutes=45)


class RetailAttendanceDayTriage(models.Model):
    _inherit = 'retail.attendance.day'

    missing_punch_cause = fields.Selection(
        [('terminal', "Probably the terminal"), ('person', "Probably the person")],
        string="Likely cause", compute='_compute_missing_punch_cause',
        search='_search_missing_punch_cause',
        help="For a forgotten punch: whether anybody else scanned on the branch's terminals "
             "within 45 minutes of the missing scan. Nobody did -- the terminal was probably off. "
             "Others did -- it was probably the person. A suggestion for HR, not a decision.")

    def _retail_missing_moment(self):
        """When the scan that is missing was due: the shift's start or its end."""
        self.ensure_one()
        if self.missing_side == 'check_in':
            return self.expected_start
        return self.expected_end

    @api.depends('missing_punch', 'expected_start', 'expected_end', 'department_id')
    def _compute_missing_punch_cause(self):
        forgotten = self.filtered('missing_punch')
        (self - forgotten).missing_punch_cause = False
        if not forgotten:
            return
        Device = self.env['retail.biometric.device'].sudo().with_context(active_test=False)
        Punch = self.env['retail.attendance.punch'].sudo()
        # One read of each branch's scans for all its days: a count per forgotten day made the
        # "probably the terminal / the person" filter a query for every open day.
        by_branch = {}
        for day in forgotten:
            moment = day._retail_missing_moment()
            branch = day.sudo().department_id
            if not moment or not branch:
                day.missing_punch_cause = False
                continue
            by_branch.setdefault(branch, []).append((day, moment))
        for branch, days in by_branch.items():
            devices = Device.search([('department_id', 'child_of', branch.id)])
            if not devices:
                for day, _moment in days:
                    day.missing_punch_cause = False
                continue
            moments = [moment for _day, moment in days]
            scans = sorted(
                (punch['punch_time'], punch['employee_id'] and punch['employee_id'][0])
                for punch in Punch.search_read([
                    ('device_id', 'in', devices.ids),
                    ('punch_time', '>=', min(moments) - QUIET_WINDOW),
                    ('punch_time', '<=', max(moments) + QUIET_WINDOW)],
                    ['punch_time', 'employee_id']))
            times = [time for time, _employee in scans]
            for day, moment in days:
                others = False
                for time, employee in scans[bisect_left(times, moment - QUIET_WINDOW):]:
                    if time > moment + QUIET_WINDOW:
                        break
                    if employee != day.employee_id.id:
                        others = True
                        break
                day.missing_punch_cause = 'person' if others else 'terminal'

    def _search_missing_punch_cause(self, operator, value):
        if operator not in ('=', '!=', 'in', 'not in'):
            return [('id', '=', False)]
        wanted = {value} if isinstance(value, str) or value is False else set(value)
        days = self.sudo().search([('missing_punch', '=', True), ('is_closed', '=', False)])
        matching = days.filtered(lambda d: d.missing_punch_cause in wanted).ids
        if operator in ('=', 'in'):
            return [('id', 'in', matching)]
        return [('id', 'not in', matching)]
