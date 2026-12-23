"""Judge again only what changed.

The hourly run used to judge every day since June 2025 in one transaction: 42 seconds in the week
it started, 186 a week later, and about nine seconds more every day, holding every open day locked
the whole time. At that pace it would have reached the cron's time limit within months, and from
then on no day would have been judged at all.

Now whatever changes an employee's attendance (a punch arriving or being matched, an attendance
formed, corrected or removed) leaves a mark: this employee, from this day. The hourly run judges
the marked employees from their earliest mark to today, in batches it commits one by one, plus
yesterday and today for everybody, because a shift ending is itself a change that nothing records.
Every night each active employee is marked from the start of the previous financial month, so
anything a mark missed (a policy edited, a leave approved) is caught within a day.

The window matches what the owner wants kept live: the previous financial month and
the current one. Nothing older is judged again by the crons; a closed month never is.
"""
import logging
from datetime import datetime, timedelta

from odoo import api, fields, models

_logger = logging.getLogger(__name__)


class RetailAttendanceRejudge(models.Model):
    _name = 'retail.attendance.rejudge'
    _description = "Attendance days waiting to be judged again"
    _order = 'id'

    employee_id = fields.Many2one('hr.employee', required=True, index=True, ondelete='cascade')
    date = fields.Date(required=True)

    @api.model
    def _mark(self, pairs):
        """[(employee id, date)]. Only ever inserted: the ingestion and the cron never wait on
        each other over the same row."""
        rows = {(employee_id, day) for employee_id, day in pairs if employee_id and day}
        if rows:
            self.sudo().create([{'employee_id': employee_id, 'date': day}
                                for employee_id, day in rows])


class RetailAttendanceDayRejudge(models.Model):
    _inherit = 'retail.attendance.day'

    EMPLOYEES_PER_BATCH = 40

    @api.model
    def _retail_local_today(self):
        tz = self.env['retail.attendance.punch']._pairing_settings()['tz']
        return datetime.now(tz).date()

    @api.model
    def _retail_live_floor(self):
        """The first day of the previous financial month: the oldest day the crons judge again."""
        company = self.env.company
        start, _end = company._retail_financial_month(self._retail_local_today())
        previous_start, _end = company._retail_financial_month(start - timedelta(days=1))
        return previous_start

    @api.model
    def _cron_rejudge(self):
        today = self._retail_local_today()
        floor = self._retail_live_floor()
        Mark = self.env['retail.attendance.rejudge'].sudo()
        marks = Mark.search([])
        earliest = {}
        for mark in marks:
            day = max(mark.date, floor)
            if day <= today:
                earliest[mark.employee_id.id] = min(day, earliest.get(mark.employee_id.id, day))
        employee_ids = sorted(earliest, key=lambda e: earliest[e])
        in_cron = bool(self.env.context.get('ir_cron_progress_id'))
        # One employee whose data the rules trip over used to fail the whole run, every hour, for
        # everybody after them: each person is judged in a savepoint, a failure is logged and
        # keeps its marks for the next run, and the rest are judged.
        Isolated = self.with_context(retail_isolate_employees=True)
        done = 0
        for index in range(0, len(employee_ids), self.EMPLOYEES_PER_BATCH):
            batch = employee_ids[index:index + self.EMPLOYEES_PER_BATCH]
            summary = Isolated._cron_build_days(
                employee_ids=batch, date_from=min(earliest[e] for e in batch), date_to=today)
            judged = [e for e in batch if e not in summary.get('failed', ())]
            Mark.search([('id', 'in', marks.ids), ('employee_id', 'in', judged)]).unlink()
            done += len(batch)
            if in_cron and self.env['ir.cron']._commit_progress(
                    len(batch), remaining=len(employee_ids) - done) <= 0:
                # Out of time: what is left keeps its marks and the cron comes straight back.
                return done
        marks.exists().filtered(lambda m: m.date < floor or m.date > today).unlink()
        # A shift that has just ended turns into an absence with nothing having changed.
        Isolated._cron_build_days(date_from=today - timedelta(days=1), date_to=today)
        _logger.info("retail rejudge: %s employees from their marks, then yesterday and "
                     "today for everybody", done)
        return done

    @api.model
    def _cron_mark_live_window(self):
        """The nightly net under the marks: everybody, from the start of the previous month.

        Also where a leaver's terminal numbers are given back once their last day has passed --
        a departure recorded ahead of time could not do it then without turning the days still
        left into absences."""
        floor = self._retail_live_floor()
        # Leavers too, while their last day is inside the window: a departure date corrected on
        # an archived person's form has to be judged again like anybody else's days.
        employees = self.env['hr.employee'].sudo().with_context(active_test=False).search([
            '|', ('active', '=', True), ('departure_date', '>=', floor)])
        self.env['retail.attendance.rejudge']._mark((e.id, floor) for e in employees)
        self.env['hr.employee']._retail_archive_departed_enrolments()


class HrAttendanceRejudge(models.Model):
    _inherit = 'hr.attendance'

    @api.model
    def _cron_calculate_overtime_live(self):
        """The hourly overtime run, over the previous and current financial month. It went over
        every undecided record ever made, and would have grown the way the day judging did.

        It re-stamps first: the run is the one place every module is loaded and the multiplier
        setting is read as it stands, so a decided figure follows a change of rule here even when
        nothing else told it to (an upgrade queues this run for exactly that)."""
        floor = self.env['retail.attendance.day']._retail_live_floor()
        self._retail_restamp_overtime_multiplier()
        return self._cron_calculate_overtime(date_from=floor - timedelta(days=1))

    _RETAIL_JUDGED_FIELDS = {'employee_id', 'check_in', 'check_out', 'retail_shift_day'}

    def _retail_mark(self):
        local = self.with_context(tz=str(
            self.env['retail.attendance.punch']._pairing_settings()['tz']))
        pairs = []
        for attendance in self:
            day = attendance.retail_shift_day
            if not day and attendance.check_in:
                day = fields.Datetime.context_timestamp(local, attendance.check_in).date()
            pairs.append((attendance.employee_id.id, day))
        self.env['retail.attendance.rejudge']._mark(pairs)

    @api.model_create_multi
    def create(self, vals_list):
        attendances = super().create(vals_list)
        attendances._retail_mark()
        return attendances

    def write(self, vals):
        if self._RETAIL_JUDGED_FIELDS & set(vals):
            self._retail_mark()
            result = super().write(vals)
            self._retail_mark()
            return result
        return super().write(vals)

    def unlink(self):
        self._retail_mark()
        return super().unlink()


class RetailAttendancePunchRejudge(models.Model):
    _inherit = 'retail.attendance.punch'

    def _retail_mark(self):
        # The day before too: a scan after midnight can belong to the night shift that began it.
        tz = self._pairing_settings()['tz']
        pairs = []
        for punch in self.filtered('employee_id'):
            local = fields.Datetime.context_timestamp(
                self.with_context(tz=str(tz)), punch.punch_time).date()
            pairs.append((punch.employee_id.id, local - timedelta(days=1)))
        # A terminal delivering again settles the days that waited for it, its absentees' too:
        # nobody else's scan leaves a mark on the day of a person who never scanned.
        devices = self.mapped('device_id')
        if devices:
            days = {fields.Datetime.context_timestamp(
                self.with_context(tz=str(tz)), punch.punch_time).date() for punch in self}
            waiting = self.env['retail.attendance.day'].sudo().search([
                ('state', '=', 'awaiting_device'),
                ('date', '>=', min(days) - timedelta(days=1)), ('date', '<=', max(days)),
                ('employee_id.enrolment_ids.device_id', 'in', devices.ids)])
            pairs += [(record.employee_id.id, record.date) for record in waiting]
        self.env['retail.attendance.rejudge']._mark(pairs)

    @api.model_create_multi
    def create(self, vals_list):
        punches = super().create(vals_list)
        punches._retail_mark()
        return punches

    def write(self, vals):
        result = super().write(vals)
        if {'employee_id', 'state', 'punch_time'} & set(vals) \
                and not self.env.context.get('retail_marks_after'):
            self._retail_mark()
        return result

    def _resolve_employee(self):
        # Matching writes the owner and the state of each scan one at a time, and each write left a
        # mark of its own: two inserts per scan, 2,000 for a batch of 1,000. The same marks, left
        # once when the matching is done.
        super(RetailAttendancePunchRejudge,
              self.with_context(retail_marks_after=True))._resolve_employee()
        self._retail_mark()
