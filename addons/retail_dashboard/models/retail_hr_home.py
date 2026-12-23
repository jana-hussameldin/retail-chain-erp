"""HR's home: the morning on one page.

HR opened My Tasks, then the Dashboard for today's attendance, then Recruitment for the day's
interviews, then Employees to find somebody: four apps before the first call of the day. My Tasks
stays what it is for everybody, and for HR it also carries

- today's attendance in four figures, from the same rows and the same rules as the board's ring,
  so the two screens cannot disagree;
- the interviews of today and tomorrow, each opening its application;
- a search for any employee by name, code, national ID or phone;
- the screens HR opens every day as buttons beside the branch ones.

HR only: the search reaches every branch and the national ID, which rule 10 keeps from everybody
else.
"""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from odoo import _, api, models

CAIRO = ZoneInfo('Africa/Cairo')
FIND_LIMIT = 8

# (key, icon, action xmlid). An xmlid whose module is not installed is skipped by the tile check.
HR_TILES = [
    ('employees', 'fa-users', 'hr.open_view_employee_list_my'),
    ('interviews', 'fa-calendar-check-o', 'ar_recruitment.action_interview_calendar'),
    ('month_close', 'fa-lock', 'ar_attendance.action_attendance_month_close'),
]


class RetailTaskBoardHrHome(models.AbstractModel):
    _inherit = 'retail.task.board'

    @api.model
    def fetch_home(self):
        home = super().fetch_home()
        if not self.env.user.has_group('hr.group_hr_user'):
            return home
        labels = {'employees': _("Employees"), 'interviews': _("Interviews"),
                  'month_close': _("Month close")}
        tiles = [self._retail_home_tile(key, labels[key], icon, xmlid)
                 for key, icon, xmlid in HR_TILES]
        home['tiles'] = [tile for tile in tiles if tile] + home['tiles']
        home['hr'] = {'today': self._retail_hr_today(),
                      'interviews': self._retail_hr_interviews()}
        return home

    # The figure each tile counts, as the filter of today's list that shows it: the tiles open one
    # screen with the status cards on top, like overtime's, on the one the tile stands for.
    TODAY_FILTERS = {'present': 'present', 'late': 'came_late', 'not_arrived': 'not_in',
                     'absent': 'absent', 'pending': 'pending'}
    TODAY_TONES = {'present': ['fa-check', 'ok'], 'came_late': ['fa-clock-o', 'warn'],
                   'not_in': ['fa-hourglass-half', 'warn'], 'absent': ['fa-user-times', 'bad'],
                   'pending': ['fa-plug', 'manual']}

    @api.model
    def _retail_hr_today(self):
        """Present out of expected, late, not arrived and absent, each with the rows it counts."""
        Board = self.env['retail.dashboard']
        figures = Board._today_rate([])
        if not figures:
            return []
        expected = figures['expected']['value']
        rate = figures['rate']['value']
        # Today's rows the viewer may see; each tile's own condition is its filter, switched on.
        base = figures['present']['domain'][:-len(Board.TODAY_FIGURES['present'])]
        rows = [
            ('present', _("Present"), 'fa-check', 'good',
             _("%(present)s of %(expected)s · %(rate)s%%", present=figures['present']['value'],
               expected=expected, rate=rate) if rate is not None else ''),
            ('late', _("Came late"), 'fa-clock-o', 'warn', ''),
            ('not_arrived', _("Not arrived yet"), 'fa-hourglass-half', 'warn', ''),
            ('absent', _("Absent"), 'fa-user-times', 'bad', ''),
            ('pending', _("Waiting for the terminal"), 'fa-plug', 'idle', ''),
        ]
        # What each figure counts, as Zaki says it on the pointer.
        how = {
            'present': _("Everybody who scanned in today, out of those expected on a shift."),
            'late': _("Scanned in after their shift began, past the branch's minutes of grace."),
            'not_arrived': _("Their shift has begun, no scan yet, and their terminal is reporting."),
            'absent': _("Their shift has ended without a scan, and their terminal reported after it."),
            'pending': _("Not in yet, but their terminal has not reported lately: their scan may still be "
                         "on it."),
        }
        return [{
            'key': key, 'label': label, 'icon': icon, 'tone': tone, 'sub': sub, 'how': how[key],
            'value': figures[key]['value'],
            'action': {
                'type': 'ir.actions.act_window', 'name': label,
                'res_model': 'retail.attendance.today',
                'domain': base,
                'views': [[False, 'list'], [False, 'form']],
                # Every person on the first screen, in branch order: grouped by branch, the list
                # opened on folded branch headings and showed nobody.
                'context': {
                    'search_default_%s' % self.TODAY_FILTERS[key]: 1,
                    'retail_quick_filters': list(self.TODAY_FILTERS.values()),
                    'retail_quick_tones': self.TODAY_TONES,
                },
            },
        } for key, label, icon, tone, sub in rows]

    @api.model
    def _retail_hr_interviews(self):
        """Today's and tomorrow's interviews, in Cairo time, earliest first."""
        Applicant = self.env['hr.applicant']
        if not Applicant.has_access('read'):
            return []
        today = self.env['retail.dashboard']._retail_today()
        start = datetime.combine(today, time.min, tzinfo=CAIRO)
        bounds = [moment.astimezone(ZoneInfo('UTC')).replace(tzinfo=None)
                  for moment in (start, start + timedelta(days=2))]
        found = Applicant.search([
            ('retail_interview_at', '>=', bounds[0]),
            ('retail_interview_at', '<', bounds[1]),
            ('retail_interview_stage', '=', 'hr')], order='retail_interview_at')
        rows = []
        for applicant in found:
            moment = applicant.retail_interview_at.replace(
                tzinfo=ZoneInfo('UTC')).astimezone(CAIRO)
            rows.append({
                'id': applicant.id,
                'day': _("Today") if moment.date() == today else _("Tomorrow"),
                'hour': moment.strftime('%H:%M'),
                'name': applicant.partner_name or applicant.display_name,
                'job': applicant.job_id.name or '',
            })
        return rows

    @api.model
    def retail_home_find(self, term):
        """Up to eight active employees matching `term` by name, code, national ID or phone.
        HR only; anybody else gets nothing, whatever the employee rules would let them read."""
        term = (term or '').strip()
        if len(term) < 2 or not self.env.user.has_group('hr.group_hr_user'):
            return []
        domain = ['|', '|', '|', '|', ('name', 'ilike', term), ('employee_code', 'ilike', term),
                  ('identification_id', '=like', term + '%'), ('mobile_phone', 'ilike', term),
                  ('private_phone', 'ilike', term)]
        employees = self.env['hr.employee'].search(domain, limit=FIND_LIMIT, order='name')
        return [{
            'id': employee.id, 'name': employee.name, 'code': employee.employee_code or '',
            'job': employee.job_id.name or employee.job_title or '',
            'branch': employee.department_id.name or '',
        } for employee in employees]
