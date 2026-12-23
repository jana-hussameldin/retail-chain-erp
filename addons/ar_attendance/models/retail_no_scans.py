"""Somebody on a terminal who has stopped scanning.

The absence engine judges a day only against a shift: the roster at a branch, the fixed shift at
head office. A branch employee left off the roster who stops coming has no day to be absent on, so
nothing ever asks about him, and payroll pays every active employee of the branch. The run of
absences (ar_leave, retail.absence.streak) is the alert for the rostered; this is the one for
everybody the terminals know, roster or not: no scan for NO_SCAN_DAYS days while the terminal he is
enrolled on is working. A task for HR, which only asks: often somebody who
has left without a word, sometimes a terminal that lost his finger.
"""
from datetime import datetime, time, timedelta

from odoo import _, api, fields, models

# Days with no scan before the task asks: a week, so a rest day and a short leave never do.
NO_SCAN_DAYS = 7


class HrEmployeeNoScans(models.Model):
    _inherit = 'hr.employee'

    @api.model
    def _retail_no_scans(self, days=NO_SCAN_DAYS):
        """Active employees enrolled on a working terminal who have not scanned for `days` days.

        Left out: the senior management and anybody HR marked as having no fingerprint; somebody
        hired, or enrolled, inside the window; somebody whose every terminal is itself silent (the
        silent-terminal task says that); and anybody on leave or an errand inside the window, or
        with attendance entered by hand there."""
        today = fields.Date.context_today(self)
        start = today - timedelta(days=days)
        since = datetime.combine(start, time.min)
        domain = [('active', '=', True), ('retail_is_executive', '=', False),
                  ('no_fingerprint_expected', '=', False), ('departure_date', '=', False),
                  ('enrolment_ids', '!=', False)]
        employees = self.sudo().search(domain).filtered(lambda e: e._retail_hired_on() <= start)
        if not employees:
            return self.browse()
        Device = self.env['retail.biometric.device'].sudo()
        silent = set(Device.search(Device._silent_domain()).ids)
        enrolments = self.env['retail.device.enrolment'].sudo().search([
            ('employee_id', 'in', employees.ids), ('device_id.active', '=', True)])
        enrolled, enrolled_late = {}, set()
        for enrolment in enrolments:
            if enrolment.create_date >= since:
                enrolled_late.add(enrolment.employee_id.id)
            enrolled.setdefault(enrolment.employee_id.id, set()).add(enrolment.device_id.id)
        # Not silent: some terminal that matters for them (their own branch's, when they are
        # enrolled there too) is working. Somebody also enrolled at another branch whose own
        # terminal is off is the silent-terminal task's, not this one's.
        live = set(enrolments.device_id.filtered(
            lambda device: device.last_seen and device.id not in silent).ids)
        working = {employee_id for employee_id, (terminals, _every) in
                   self._retail_terminals_that_matter(employees, today, enrolled).items()
                   if terminals & live}
        employees = employees.filtered(lambda e: e.id in working and e.id not in enrolled_late)
        if not employees:
            return self.browse()

        def who(model, where):
            return {employee.id for [employee] in self.env[model].sudo()._read_group(
                [('employee_id', 'in', employees.ids)] + where, ['employee_id'])}

        seen = who('retail.attendance.punch', [('punch_time', '>=', since)])
        seen |= who('hr.attendance', [('check_in', '>=', since)])
        seen |= who('retail.attendance.mission',
                    [('state', '!=', 'cancelled'), ('date_to', '>=', start), ('date_from', '<=', today)])
        if 'hr.leave' in self.env:
            seen |= who('hr.leave', [('state', 'not in', ('refuse', 'cancel')),
                                     ('request_date_to', '>=', start),
                                     ('request_date_from', '<=', today)])
        return employees.filtered(lambda e: e.id not in seen)


class RetailTaskBoardNoScans(models.AbstractModel):
    _inherit = 'retail.task.board'

    @api.model
    def _retail_tasks(self):
        tasks = super()._retail_tasks()
        if not self.env.user.has_group('hr.group_hr_user'):
            return tasks
        people = self.env['hr.employee']._retail_no_scans()
        if people:
            tasks.append({
                'key': 'no_scans', 'label': _("Not scanned for %(days)s days", days=NO_SCAN_DAYS),
                'sub': _("On a working terminal, yet not one scan: still working here?"),
                'model': 'hr.employee', 'domain': [('id', 'in', people.ids)],
                'icon': 'fa-user-times', 'sequence': 4, 'tone': 'danger', 'action': None,
                'context': None, 'count': len(people)})
        return tasks

    @api.model
    def _retail_task_guides(self):
        guides = super()._retail_task_guides()
        guides['no_scans'] = self._guide(
            _("People enrolled on a terminal that works, with not one scan for %(days)s days and "
              "no leave or errand: often somebody who has left without a word.", days=NO_SCAN_DAYS),
            [_("Ask the branch whether the person still comes."),
             _("Left: record the departure from the employee's form."),
             _("Still working: re-enrol the finger on the terminal, or set “Fingerprint” to "
               "“No fingerprint” if they really have none.")],
            _("A person leaves this list with their next scan, a leave or an errand, or once the "
              "departure is recorded."))
        return guides
