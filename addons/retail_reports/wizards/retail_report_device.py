"""Attendance terminals: per branch, each terminal in service, when it last delivered, what it
delivered in the period and on how many days it sent nothing, how many people are enrolled on it
and how many numbers scanned on it that belong to nobody.

A terminal is not a person's file, and no person is printed: counts only. HR, the operations
manager (who is told when a terminal goes quiet), the General Manager and senior management read
the terminal registry in ar_attendance and print it here. Scoped by the terminal's own branch, which
is not an employee's: _employee_domain does not apply, and the employee picker is not offered.

Archived scans are never counted (house rule: the 10,492 archived punches stay out of every
figure), nor are terminals taken out of service.
"""
from odoo import _, fields, models


class RetailReportDevice(models.TransientModel):
    _name = 'retail.report.device'
    _inherit = 'retail.report.wizard'
    _description = "Attendance Terminals Report"
    _report_xmlid = 'retail_reports.action_report_device'
    _report_title = "Attendance Terminals Report"
    _source_model = 'retail.biometric.device'

    def _device_domain(self):
        domain = [('active', '=', True)]
        if self.department_ids:
            domain.append(('department_id', 'in',
                           self.department_ids.sudo()._retail_subtree().ids))
        bound = self._bound_departments()
        if bound is not None:
            domain.append(('department_id', 'in', bound.ids))
        return domain

    def _sheet(self):
        devices = self._reader('retail.biometric.device').search(
            self._device_domain(), order='department_id, name')
        start, end = self._utc_bounds()
        today = fields.Date.context_today(self)
        # Silence is counted on the days already lived: a period running past today would read
        # every day still to come as a day the terminal said nothing.
        last = min(self.date_to, today)
        lived = (last - self.date_from).days + 1 if last >= self.date_from else 0
        tz = self.env.user.tz or 'Africa/Cairo'
        Punch = self._reader('retail.attendance.punch').with_context(tz=tz)
        period = [('device_id', 'in', devices.ids), ('active', '=', True),
                  ('punch_time', '>=', start), ('punch_time', '<', end)]
        punches, heard = {}, {}
        for device, day, count in Punch._read_group(
                period, ['device_id', 'punch_time:day'], ['__count']):
            punches[device.id] = punches.get(device.id, 0) + count
            if day and fields.Date.to_date(day) <= last:
                heard[device.id] = heard.get(device.id, 0) + 1
        unknown = {}
        for device, _number in Punch._read_group(
                period + [('state', '=', 'unmatched')], ['device_id', 'device_user_id']):
            unknown[device.id] = unknown.get(device.id, 0) + 1
        enrolled = dict(
            (device.id, count) for device, count in
            self._reader('retail.device.enrolment')._read_group(
                [('device_id', 'in', devices.ids), ('active', '=', True)],
                ['device_id'], ['employee_id:count_distinct']))
        rows = []
        for device in devices.sudo():
            silent = lived - heard.get(device.id, 0)
            seen = fields.Datetime.context_timestamp(self, device.last_seen).strftime(
                '%Y-%m-%d %H:%M') if device.last_seen else _("Never")
            rows.append({
                '_branch': device.department_id, 'name': device.name,
                'serial': device.serial_number or '', 'seen': seen,
                'link': self._label(device, 'link_state'),
                'punches': punches.get(device.id, 0), 'heard': heard.get(device.id, 0),
                'silent': silent, 'enrolled': enrolled.get(device.id, 0),
                'unknown': unknown.get(device.id, 0),
                '_tone': 'bad' if not device.last_seen or device.link_state == 'silent'
                else ('warn' if silent else None),
            })
        groups, totals = self._group_rows(rows, ['punches', 'enrolled', 'unknown'])
        never = len(devices.filtered(lambda device: not device.sudo().last_seen))
        stopped = len(devices.sudo().filtered(lambda device: device.link_state == 'silent'))
        totals = totals or {}
        return {
            'title': _("Attendance Terminals Report"),
            'department_line': _("Human Resources - Attendance"),
            'filters': [self._period_filter(),
                        (_("Branches"), ", ".join(self.department_ids.sudo().mapped('name'))
                         or _("All branches you may see"))],
            'cards': [
                {'label': _("Terminals in service"), 'value': len(devices)},
                {'label': _("Scans in the period"), 'value': totals.get('punches', 0)},
                {'label': _("Stopped (over a day)"), 'value': stopped,
                 'tone': 'bad' if stopped else None,
                 'sub': _("%(count)s never delivered", count=never) if never else None},
                {'label': _("Unknown numbers"), 'value': totals.get('unknown', 0),
                 'tone': 'warn' if totals.get('unknown') else None},
            ],
            'columns': [
                {'key': 'name', 'label': _("Terminal"), 'kind': 'text'},
                {'key': 'serial', 'label': _("Serial Number"), 'kind': 'text'},
                {'key': 'seen', 'label': _("Last Delivery"), 'kind': 'text'},
                {'key': 'link', 'label': _("Link Now"), 'kind': 'text'},
                {'key': 'punches', 'label': _("Scans"), 'kind': 'number'},
                {'key': 'heard', 'label': _("Days Heard"), 'kind': 'number'},
                {'key': 'silent', 'label': _("Silent Days"), 'kind': 'number'},
                {'key': 'enrolled', 'label': _("People Enrolled"), 'kind': 'number'},
                {'key': 'unknown', 'label': _("Unknown Numbers"), 'kind': 'number'},
            ],
            'groups': groups, 'totals': totals or None,
            'empty': _("No terminal in service in these branches."),
            'notes': [
                _("Scans and days are the period's, archived scans left out; a silent day is a day "
                  "of the period up to today with no scan at all. The link is now: connected "
                  "within the hour, quiet within the day, stopped beyond it or never. Unknown "
                  "numbers: numbers scanned in the period that are enrolled to nobody on that "
                  "terminal, those marked as not an employee left out."),
            ],
            'signatures': [_("Prepared by"), _("Operations Manager"), _("HR Manager")],
        }


class ReportDevice(models.AbstractModel):
    _name = 'report.retail_reports.report_device'
    _inherit = 'retail.report.parser'
    _description = "Attendance Terminals Report Values"
    _wizard_model = 'retail.report.device'
