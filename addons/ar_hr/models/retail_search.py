"""One search: Ctrl+K opens one box
anywhere in the system, and what is typed finds the people, each opening their file. It is HR's:
the sales are searched for on the Smart Sales screen alone. Everything is read with the reader's own rights: what they may
not open is not found ("كل حاجة على قد صلاحياتك بس")."""
from datetime import datetime, time
from zoneinfo import ZoneInfo

from odoo import api, fields, models
from odoo.exceptions import AccessError
from odoo.fields import Domain

CAIRO, UTC = ZoneInfo('Africa/Cairo'), ZoneInfo('UTC')
# At most this many people under the heading.
EMPLOYEE_ROWS = 6


class RetailSearch(models.AbstractModel):
    _name = 'retail.search'
    _description = "One search for everything"

    @api.model
    def search_everything(self, term):
        """[{'key', 'label', 'rows': [{'title', 'sub', 'icon', 'initial', 'action'}]}], the groups that
        found something, in the order of _search_sources. A word of one letter finds nothing but a
        number."""
        term = (term or '').strip()
        if len(term) < 2 and not term.isdecimal():
            return []
        groups = []
        for source in self._search_sources():
            groups += [group for group in source(term) if group['rows']]
        return groups

    def _search_sources(self):
        return [self._search_employees]

    def _search_employees(self, term):
        """The people, by name (every word, in any order) or staff number, as the reader may see them:
        their file where they may open it, the public card everyone has otherwise. Senior management
        are left out of every list but the administrator's, as on the employee lists."""
        _ = self.env._
        words = Domain.AND([Domain('name', 'ilike', word) for word in term.split()])
        domain = words | Domain('employee_code', '=ilike', term)
        if not self.env.user._is_system():
            domain &= Domain('retail_is_executive', '=', False)
        found = None
        # The file where the reader may open it -- its record rules decide whom -- else the card
        # everyone has. A reader may hold the model and not the fields read here (an administrator
        # with no HR group): the read says so, and the public card answers instead.
        for Employee in (self.env['hr.employee'], self.env['hr.employee.public']):
            if not Employee.has_access('read'):
                continue
            found = Employee.search(domain, limit=EMPLOYEE_ROWS, order='name')
            try:
                found.read(['name', 'job_title', 'job_id', 'department_id'])
            except AccessError:
                found = None
                continue
            break
        if not found:
            return []
        first_in = self._first_punch_today(found.ids)
        rows = []
        for employee in found:
            branch = employee.department_id._retail_branch() if employee.department_id else None
            punched = first_in.get(employee.id)
            rows.append({
                'title': employee.name,
                'sub': ' · '.join(filter(None, [
                    employee.job_title or employee.job_id.name,
                    (branch or employee.department_id).name if employee.department_id else None,
                    _("first punch today %(time)s", time=self._egyptian_clock(punched)) if punched else None,
                ])),
                'initial': (employee.name or '?')[:1],
                'action': {'type': 'ir.actions.act_window', 'res_model': found._name, 'res_id': employee.id,
                           'views': [[False, 'form']], 'target': 'current'},
            })
        return [{'key': 'employees', 'label': _("Employees"), 'rows': rows}]

    def _first_punch_today(self, employee_ids):
        """{employee id: their first check-in today, Cairo time}, for those the reader may see the
        attendance of; nothing at all for a reader who may not read attendance, or without the
        attendance app (ar_hr does not depend on it)."""
        if not employee_ids or 'hr.attendance' not in self.env:
            return {}
        start = datetime.combine(fields.Date.context_today(self), time.min, CAIRO).astimezone(UTC).replace(tzinfo=None)
        try:
            attendances = self.env['hr.attendance'].search(
                [('employee_id', 'in', employee_ids), ('check_in', '>=', start)], order='check_in')
        except AccessError:
            return {}
        first = {}
        for attendance in attendances:
            first.setdefault(attendance.employee_id.id,
                             attendance.check_in.replace(tzinfo=UTC).astimezone(CAIRO))
        return first

    @api.model
    def _egyptian_clock(self, moment):
        """9:14 م: the 12-hour clock with ص/م, as everything here reads a time."""
        hour = moment.hour % 12 or 12
        return "%d:%02d %s" % (hour, moment.minute, "ص" if moment.hour < 12 else "م")
