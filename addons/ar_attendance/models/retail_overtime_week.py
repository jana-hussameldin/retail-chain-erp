from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from odoo import _, api, fields, models
from odoo.tools import format_date

from .clock import format_clock


def _hours_minutes(minutes):
    return '%d:%02d' % divmod(int(round(minutes or 0)), 60)


class HrAttendanceOvertimeWeek(models.Model):
    """The week around an overtime day, on the overtime screen.

    One row a day, Saturday to Friday -- the week the weekly rest is counted on
    (_retail_rest_days_not_taken): the shift the roster asked for, the first and last scan,
    the hours, and what the day was (late, on leave, on an errand, confirmed by hand). A worked
    day is counted the way the rest-day rule counts it, a closed attendance on that shift day, so
    the "7 of 7" read here is the same seven the overtime was raised on.
    """
    _inherit = 'hr.attendance'

    retail_overtime_week = fields.Json(
        compute='_compute_retail_overtime_week', string="The Week")

    @api.depends_context('lang')
    @api.depends('employee_id', 'retail_shift_day', 'check_in')
    def _compute_retail_overtime_week(self):
        for attendance in self:
            attendance.retail_overtime_week = attendance.sudo()._retail_overtime_week()

    def _retail_overtime_day_of(self, tz):
        return self.retail_shift_day or (self.check_in and self.check_in.replace(
            tzinfo=ZoneInfo('UTC')).astimezone(tz).date())

    def _retail_overtime_week(self):
        self.ensure_one()
        tz = self.env['retail.attendance.punch']._pairing_settings()['tz']
        day = self._retail_overtime_day_of(tz)
        if not (self.employee_id and day):
            return False
        # Back to the Saturday on or before the day: Monday is 0, Saturday 5.
        saturday = day - timedelta(days=(day.weekday() - 5) % 7)
        week = [saturday + timedelta(days=offset) for offset in range(7)]
        local = lambda moment: moment.replace(tzinfo=ZoneInfo('UTC')).astimezone(tz)
        clock = lambda moment: format_clock(self.env, local(moment)) if moment else False

        # A day either side, as the rule: a night shift's check-in can fall on the day before.
        attendances = self.search([
            ('employee_id', '=', self.employee_id.id),
            ('check_in', '>=', datetime.combine(saturday - timedelta(days=1), time.min)),
            ('check_in', '<', datetime.combine(week[-1] + timedelta(days=2), time.min))],
            order='check_in')
        ids_by_day = {}
        for record in attendances:
            ids_by_day.setdefault(record._retail_overtime_day_of(tz), []).append(record.id)
        by_day = {date: self.browse(ids) for date, ids in ids_by_day.items()}
        days = {d.date: d for d in self.env['retail.attendance.day'].search([
            ('employee_id', '=', self.employee_id.id), ('date', 'in', week)])}

        rows, total, worked_days, rest_named = [], 0, 0, []
        for date in week:
            mine = by_day.get(date, self.browse())
            closed = mine.filtered('check_out')
            record = days.get(date)
            # From the scans, check-in to check-out, as the overtime tile's "from 8:51 worked":
            # Odoo's worked_hours takes the calendar's lunch out, which the branch never sees.
            minutes = sum((a.check_out - a.check_in).total_seconds() for a in closed) / 60
            total += minutes
            worked_days += bool(closed)
            source = record.shift_source if record else False
            if source == 'rest':
                rest_named.append(date)
            rows.append({
                'date': fields.Date.to_string(date),
                'label': format_date(self.env, date, date_format='EEEE d'),
                'shift': self._retail_overtime_week_shift(record, clock),
                'in': clock(mine[:1].check_in) if mine else False,
                'out': clock(closed[-1:].check_out) if closed else False,
                'worked': _hours_minutes(minutes) if closed else False,
                'tags': self._retail_overtime_week_tags(date == day, record, mine),
                'this': date == day,
                'muted': bool(record and record.state in ('leave', 'mission') and not closed),
            })
        return {
            'title': _("The week: %(first)s → %(last)s", first=format_date(
                self.env, saturday, date_format='EEEE d MMMM'), last=format_date(
                self.env, week[-1], date_format='EEEE d MMMM')),
            'worked': _("Worked %(days)s of 7 days", days=worked_days),
            'all_worked': worked_days == 7,
            'rest': _("The roster's rest: %(days)s", days=', '.join(
                format_date(self.env, date, date_format='EEEE d') for date in rest_named))
            if rest_named else _("The roster named no rest day"),
            'total': _hours_minutes(total),
            'rows': rows,
        }

    def _retail_overtime_week_shift(self, record, clock):
        if not record:
            return '—'
        if record.shift_source == 'rest':
            return _("Rest")
        if record.expected_start and record.expected_end:
            return '%s – %s' % (clock(record.expected_start), clock(record.expected_end))
        return dict(record._fields['shift_source']._description_selection(self.env)).get(
            record.shift_source) or '—'

    def _retail_overtime_week_tags(self, is_this, record, mine):
        """[{kind, text}] for a day: what it was, in the words the rest of the screens use. The
        kinds are the colours: this (the overtime's own day), ok, warn, bad, hand, muted."""
        tags = []
        if is_this:
            tags.append({'kind': 'this', 'text': _("This day · the weekly rest")
                         if self.retail_overtime_rest_day else _("This day")})
        state = record.state if record else False
        if state == 'leave':
            tags.append({'kind': 'muted', 'text': _("On leave")})
        if state == 'mission' or (record and record.mission_id):
            tags.append({'kind': 'muted', 'text': _("On an official errand")})
        if state == 'absent':
            tags.append({'kind': 'bad', 'text': _("Absent")})
        if state == 'awaiting_device':
            tags.append({'kind': 'muted', 'text': _("Waiting for the terminal")})
        if state == 'rest' and not mine:
            tags.append({'kind': 'muted', 'text': _("Rest")})
        if record and record.late_arrival:
            tags.append({'kind': 'warn', 'text': _("Late %(minutes)s min", minutes=record.late_minutes)})
        if record and record.early_leave_minutes > (record.grace_minutes_applied or 0):
            tags.append({'kind': 'warn', 'text': _("Left %(minutes)s min early",
                                                   minutes=record.early_leave_minutes)})
        if record and record.missing_punch:
            tags.append({'kind': 'bad', 'text': _("A scan is missing")})
        if mine.filtered('retail_manually_confirmed'):
            tags.append({'kind': 'hand', 'text': _("Confirmed by hand")})
        extra = sum(mine.filtered(lambda a: a.retail_overtime_hours > 0).mapped(
            'retail_overtime_minutes'))
        if extra and not is_this:
            tags.append({'kind': 'ok', 'text': _("Overtime %(hours)s", hours=_hours_minutes(extra))})
        if not tags:
            tags.append({'kind': 'ok', 'text': _("On time")} if mine.filtered('check_out')
                        else {'kind': 'muted', 'text': _("No record")})
        return tags

    def action_overtime_week_scans(self, date):
        """The terminal's scans behind one row of the week: the shift day itself, widened to the
        check-in before it and the check-out after it, so a night shift shows whole."""
        self.ensure_one()
        tz = self.env['retail.attendance.punch']._pairing_settings()['tz']
        day = fields.Date.to_date(date)
        utc = lambda moment: moment.astimezone(ZoneInfo('UTC')).replace(tzinfo=None)
        since = utc(datetime.combine(day, time.min, tzinfo=tz))
        until = utc(datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz))
        for record in self.sudo().search([('employee_id', '=', self.employee_id.id),
                                          ('retail_shift_day', '=', day)]):
            since = min(since, record.check_in)
            until = max(until, record.check_out or until)
        return {
            'type': 'ir.actions.act_window',
            'name': _("Scans of %(day)s", day=format_date(self.env, day, date_format='EEEE d MMMM')),
            'res_model': 'retail.attendance.punch',
            'view_mode': 'list,form',
            'views': [(False, 'list'), (False, 'form')],
            'domain': [('employee_id', '=', self.employee_id.id),
                       ('punch_time', '>=', since), ('punch_time', '<=', until)],
            'context': {'create': False},
        }
