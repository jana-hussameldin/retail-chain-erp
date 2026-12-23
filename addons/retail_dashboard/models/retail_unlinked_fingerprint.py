"""The page behind the "no fingerprint number" card.

The card opened a bare list of names: nobody could tell from it where the person works, which
terminal they should be on, or which of the numbers the terminals already report is theirs. This
page puts that on one card per person -- branch, job, since when, the terminals of their branch,
and the numbers on those terminals that belong to nobody -- and links the one HR picks there and
then. The person leaves the page and the card's figure drops with them.

Read with the viewer's own rights, like the rest of the board: everybody who sees the card sees
the people and their branch's terminals; the unknown numbers are HR's (ar_attendance gives them
to HR alone), and so is linking.
"""
from zoneinfo import ZoneInfo

from odoo import _, api, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import format_date

from odoo.addons.ar_attendance.models.retail_unknown_numbers import CLEAR_LEAD


class RetailDashboardUnlinked(models.AbstractModel):
    _inherit = 'retail.dashboard'

    @api.model
    def fetch_unlinked_fingerprints(self, filters=None):
        """{'employees': [...], 'unknown_count', 'can_link'} for the page, in the card's scope."""
        Employee = self.env['hr.employee']
        employees = Employee.search(self._no_fingerprint_domain(self._employee_domain(filters)),
                                    order='name')
        branches = self.env['hr.department'].search(self._branch_domain())
        Device = self.env['retail.biometric.device']
        devices = Device.search([]) if Device.has_access('read') else Device
        Number = self.env['retail.unknown.number']
        numbers = Number.search([('ignored', '=', False), ('device_id', 'in', devices.ids)]) \
            if Number.has_access('read') else Number
        link_labels = dict(Device._fields['link_state']._description_selection(self.env))
        today = self._retail_today()
        tz = self.env['ar.daily.attendance']._local_timezone()
        Punch = self.env['retail.attendance.punch']
        memo, owner_of = {}, {}

        # The hire date is HR's field; others on the page go without it.
        is_hr = self.env.user.has_group('hr.group_hr_user')

        def local_day(moment):
            return moment.replace(tzinfo=ZoneInfo('UTC')).astimezone(tz).date()                 if moment else False

        def probable_owner(number):
            key = (number.device_id.id, number.device_user_id)
            if key not in owner_of:
                found = Punch._retail_suggest_owners(number.device_id, number.device_user_id,
                                                         memo)
                clear = found and (len(found) == 1 or found[0][1] - found[1][1] >= CLEAR_LEAD)
                owner_of[key] = found[0][0].id if clear else False
            return owner_of[key]

        rows = []
        for employee in employees:
            chain = employee.department_id
            ancestors = self.env['hr.department']
            while chain:
                ancestors |= chain
                chain = chain.parent_id
            branch = (ancestors & branches)[:1] or employee.department_id
            section = employee.department_id
            place = self._branch_label(branch) if branch else ''
            if section and section != branch:
                place = '%s / %s' % (place, section.name) if place else section.name
            own_devices = devices.filtered(lambda device: device.department_id in ancestors)
            hired = employee.hire_date if is_hr else False
            rows.append({
                'id': employee.id,
                'name': employee.name,
                'job': employee.job_id.name or employee.job_title or '',
                'branch_id': branch.id,
                'branch': self._branch_label(branch) if branch else _("No branch"),
                'place': place,
                'hired': format_date(self.env, hired, date_format='d MMMM y') if hired else '',
                'days': _("%(days)s days", days=(today - hired).days) if hired else '',
                'devices': [{
                    'id': device.id,
                    'name': device.name,
                    'state': device.link_state,
                    'state_label': link_labels.get(device.link_state, ''),
                } for device in own_devices],
                'numbers': [{
                    'id': number.id,
                    'device_id': number.device_id.id,
                    'device': number.device_id.name,
                    'code': number.device_user_id,
                    'scans': number.punch_count,
                    'seen': self._unknown_number_seen(number, local_day),
                    'probable': probable_owner(number) == employee.id,
                } for number in numbers.filtered(lambda n: n.device_id in own_devices)
                    .sorted(lambda n: (-n.punch_count, n.device_user_id))],
            })
        for row in rows:
            # His likely number first, then the busiest.
            row['numbers'].sort(key=lambda number: not number['probable'])
        return {
            'employees': rows,
            'unknown_count': len(numbers),
            'can_link': is_hr and not self.env.user.has_group('ar_view_only.group_view_only'),
        }

    @api.model
    def _unknown_number_seen(self, number, local_day):
        """'Main door · 23 scans · 3 October – 21 October', one sentence for the translator."""
        first, last = (format_date(self.env, local_day(moment), date_format='d MMMM')
                       for moment in (number.first_seen, number.last_seen))
        return _("%(device)s · %(count)s scans · %(when)s", device=number.device_id.name,
                 count=number.punch_count,
                 when=last if first == last else '%s – %s' % (first, last))

    @api.model
    def link_fingerprint(self, employee_id, device_id, code):
        """Record `code` on the terminal as the employee's number; the scans waiting under it are
        attached at once (the enrolment does that by itself). Returns how many were."""
        self._check_can_link()
        employee = self.env['hr.employee'].browse(int(employee_id)).exists()
        device = self.env['retail.biometric.device'].browse(int(device_id)).exists()
        code = (code or '').strip()
        if not employee or not device or not code:
            raise UserError(_("Choose the number and the terminal first."))
        Punch = self.env['retail.attendance.punch'].sudo()
        waiting = [('device_id', '=', device.id), ('device_user_id', '=', code),
                   ('state', 'in', ('unmatched', 'ignored'))]
        before = Punch.search_count(waiting)
        self.env['retail.device.enrolment']._retail_enrol(device, code, employee)
        attached = before - Punch.search_count(waiting)
        # The board read a minute ago still holds the old figure; it is read afresh instead.
        type(self)._retail_overview_cache.clear()
        return {
            'attached': attached,
            'message': _("Number %(code)s on %(device)s is now %(name)s's: %(count)s waiting scans "
                         "attached to them.", code=code, device=device.name, name=employee.name,
                         count=attached),
        }

    @api.model
    def mark_no_fingerprint_expected(self, employee_id):
        """The person is not meant to scan at any terminal: they leave the page and the card."""
        self._check_can_link()
        employee = self.env['hr.employee'].browse(int(employee_id)).exists()
        if employee:
            employee.no_fingerprint_expected = True
            type(self)._retail_overview_cache.clear()
        return True

    @api.model
    def _check_can_link(self):
        if not self.env.user.has_group('hr.group_hr_user'):
            raise AccessError(_("Only HR links a fingerprint number to an employee."))
