from datetime import timedelta

from odoo import _, api, fields, models


class RetailDepartureSuggest(models.TransientModel):
    """Who has stopped coming, offered to HR on the departures screen: turnover is high and the
    person who walks out rarely says so. Only offered -- nothing is archived until HR confirms."""
    _inherit = 'retail.departure'

    SILENT_DAYS = 7

    def action_suggest_absent(self):
        self.ensure_one()
        cutoff = fields.Datetime.now() - timedelta(days=self.SILENT_DAYS)
        listed = self.line_ids.employee_id
        employees = self.env['hr.employee'].search([('enrolment_ids', '!=', False),
                                                    ('id', 'not in', listed.ids)])
        last_scans = self.env['retail.attendance.punch'].sudo()._read_group(
            [('employee_id', 'in', employees.ids)], ['employee_id'], ['punch_time:max'])
        # Away on approved leave during the silent week is not walking out: a mother on her
        # maternity leave was offered as absconded with the rest.
        today = fields.Date.context_today(self)
        on_leave = set()
        for back in range(self.SILENT_DAYS + 1):
            on_leave |= self.env['hr.employee']._retail_on_leave_ids(
                employees, today - timedelta(days=back))
        reason = self.env.ref('ar_hr.departure_reason_absconded', raise_if_not_found=False)
        lines = []
        for employee, last in sorted(last_scans, key=lambda row: row[1]):
            if last and last < cutoff and employee.id not in on_leave:
                lines.append((0, 0, {
                    'employee_id': employee.id, 'departure_date': last.date(),
                    'reason_id': reason.id if reason else False,
                    'note': _("Last scan: %(when)s", when=fields.Date.to_string(last.date())),
                }))
        self.line_ids = lines
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'view_mode': 'form', 'target': 'new', 'name': _("Departures")}


class HrDepartureWizardAttendance(models.TransientModel):
    """Leaving takes the person off the attendance side as well.

    Here, on Odoo's own departure wizard, because every way out runs through it: the Departures
    screen runs it for each line, the archive button opens it, and a cleared resignation calls
    it. Hooking any one of those screens instead would leave the other two doors open."""
    _inherit = 'hr.departure.wizard'

    def action_register_departure(self):
        result = super().action_register_departure()
        self.employee_ids._retail_leave_attendance()
        return result


class HrEmployeeDeparture(models.Model):
    _inherit = 'hr.employee'

    def write(self, vals):
        # HR corrects the last day on an archived leaver's own form, never through the wizard
        # again, and the days between the new and the old date stayed rostered and absent.
        moved = self.browse()
        if 'departure_date' in vals:
            new = fields.Date.to_date(vals['departure_date'])
            moved = self.sudo().filtered(lambda employee: employee.departure_date != new)
        result = super().write(vals)
        if moved:
            moved._retail_leave_attendance()
        return result

    def _retail_leave_attendance(self):
        """No shift after the last day, no terminal number feeding somebody who has gone, and the
        days already judged after the last day taken away again.

        The roster is usually entered weeks ahead, and the departure recorded after the person
        stopped coming, so every rostered day after it had become an absence of a day and a half
        -- a leaver's last payslip went negative. The days are removed by judging them again
        once the shifts are gone: anything with no scan of theirs is not a working day any more.

        The terminal numbers are archived only once the last day has passed: until then the
        person still scans in and out, and an archived number would turn those days into
        absences. The nightly run archives the rest (_retail_archive_departed_enrolments).
        """
        today = fields.Date.context_today(self)
        Roster = self.env['retail.shift.roster'].sudo().with_context(
            retail_defer_pairing=True)
        Day = self.env['retail.attendance.day'].sudo()
        for employee in self.sudo().with_context(active_test=False):
            last = employee.departure_date
            if not last:
                continue
            Roster.search([('employee_id', '=', employee.id), ('date', '>', last)]).unlink()
            if last < today:
                employee.enrolment_ids.filtered('active').write({'active': False})
            Day._cron_build_days(employee_ids=employee.ids, date_from=last + timedelta(days=1))

    def _retail_return_attendance(self, left_on, hr_user):
        """Back through an approved return: the terminal numbers given back on leaving are
        theirs again. A number given to somebody else since (the row reassigned: a number is one
        person on its terminal) is found from their own punches, and HR is asked to enrol them
        again.

        The return may be recorded weeks after the person came back. The scans they made
        meanwhile waited as unknown numbers: giving the number back matches them, and the days
        since they left are marked to be judged again on the next hourly run."""
        result = super()._retail_return_attendance(left_on, hr_user)
        Enrolment = self.env['retail.device.enrolment'].sudo().with_context(
            active_test=False)
        if left_on:
            Enrolment.search([
                ('employee_id', 'in', self.ids), ('active', '=', False),
                ('write_date', '>=', fields.Datetime.to_datetime(left_on)),
            ]).write({'active': True})
            self.env['retail.attendance.rejudge']._mark(
                (employee.id, left_on + timedelta(days=1)) for employee in self)
        scanned = self.env['retail.attendance.punch'].sudo()._read_group(
            [('employee_id', 'in', self.ids)], ['employee_id', 'device_id', 'device_user_id'])
        if not scanned:
            return result
        held = {(e.device_id, e.device_user_id): e.employee_id for e in Enrolment.search([
            ('active', '=', True), ('device_id', 'in', [row[1].id for row in scanned]),
            ('device_user_id', 'in', [row[2] for row in scanned])])}
        for employee, device, number in scanned:
            holder = held.get((device, number))
            if holder and holder != employee:
                employee.activity_schedule(
                    'mail.mail_activity_data_todo', user_id=hr_user.id,
                    summary=_("Re-enrol on terminal %(terminal)s", terminal=device.name),
                    note=_("%(name)s is back at work. Number %(number)s on %(terminal)s, theirs "
                           "before they left, is %(holder)s's now: give them a number again.",
                           name=employee.name, number=number, terminal=device.name,
                           holder=holder.name))
        return result

    @api.model
    def _retail_archive_departed_enrolments(self):
        """A number reassigned on the terminal keeps feeding whoever still holds it here: the
        punches, the attendance and the deductions go to a person nobody sees in the employee
        list any more. Every leaver whose last day has passed gives their numbers back."""
        today = fields.Date.context_today(self)
        gone = self.sudo().with_context(active_test=False).search([
            ('departure_date', '!=', False), ('departure_date', '<', today)])
        enrolments = gone.enrolment_ids.filtered('active')
        enrolments.write({'active': False})
        return enrolments
