# Retail Chain - a fixed HR test dataset for one payroll cycle.
#
# The local database the sales work runs on holds almost no HR transactions, so most reports of the
# Reports app print "nothing in this period" when they are checked. This fills ONE financial month
# (the 21st to the 20th, res.company._retail_financial_month) for the branches and employees
# already there: rosters, terminal scans that pair into attendance and are judged by the engine
# (lateness, absence, forgotten scans, overtime), permissions and errands, annual, sick and unpaid
# leave, violations, deductions and an advance, a waiver, a transfer and a cover, a resignation with
# its clearance, tasks and directives, a wage change, official-holiday cash, travel, applicants, and
# the cycle's payslips confirmed -- through the modules' own methods, so every record is one the
# screens could have made.
#
# LOCAL DATABASES ONLY. Run through `odoo-bin shell`, with the database name repeated as the
# confirmation:
#
#   HR_DEMO_CONFIRM=retail_local odoo-bin shell -c local/odoo.conf -d retail_local \
#       --no-http < tools/hr_demo_data.py
#   HR_DEMO=remove HR_DEMO_CONFIRM=retail_local odoo-bin shell ... < tools/hr_demo_data.py
#
# On Windows (PowerShell): $env:HR_DEMO_CONFIRM = "retail_local" before the same command.
# HR_DEMO_CYCLE=YYYY-MM-DD picks the cycle containing that day (default: today's). Days still to
# come in the cycle get a roster but no scans. The reports that count by the day a record was made
# (applicants, tasks, wage changes, holiday cash) only see today's cycle.
#
# What it refuses (house rules 1 and 5, docs/ENGINEERING.md):
#   * a database named like production (retail_staging, anything with prod/staging/live in it),
#     or any run whose HR_DEMO_CONFIRM is not the database's own name;
#   * any database where an attendance month is closed, or where confirming a payslip would need one
#     closed (retail_require_closed_month): this never closes a month, and never calls a close;
#   * a database missing one of the modules it fills -- it never installs anything;
#   * a second fill on top of the first: remove the first one.
#
# Everything it creates is registered under the external-id module MARK_MODULE (Settings >
# Technical > External Identifiers, module "__hr_demo__"), including what the engine derives from it
# (attendance, judged days, absence runs, deductions, payslips), and the free-text fields it writes
# carry MARK. A file gap it had to fill on an existing employee (no hire date, no wage, no contract
# start, no payment method) is recorded with the value it replaced. HR_DEMO=remove cancels, deletes
# and restores all of it, then has the engine judge the cycle again from what is left.
import json
import logging
import os
import random
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from odoo import SUPERUSER_ID, fields
from odoo.exceptions import UserError

from odoo.addons.ar_hr.models.hr_employee import without_watch_only

_logger = logging.getLogger('retail.hr_demo')

MARK = '[HR-DEMO]'
MARK_MODULE = '__hr_demo__'
STATE_PARAM = 'retail.hr_demo.state'
REQUIRED_MODULES = ('ar_hr', 'ar_attendance', 'ar_leave', 'ar_payroll', 'ar_travel',
                    'ar_recruitment', 'retail_reports')
PRODUCTION_NAMES = ('retail_staging', 'retail', 'retail_production')
PRODUCTION_WORDS = ('prod', 'staging', 'live')
TZ = ZoneInfo('Africa/Cairo')
UTC = ZoneInfo('UTC')

# What the engine and the confirmations create on their own while the dataset is filled. Swept by
# creation time at the end, so removing the dataset removes them too.
DERIVED_MODELS = (
    'hr.attendance', 'retail.attendance.day', 'retail.absence.streak',
    'retail.absence.review', 'retail.violation', 'retail.salary.charge',
    'retail.advance.repayment', 'hr.payslip', 'hr.payslip.run', 'retail.sick.refund',
    'retail.leave.carryover', 'retail.final.settlement', 'hr.leave',
    'retail.deduction.waiver', 'retail.roster.change', 'mail.activity',
    'ar.daily.attendance', 'retail.attendance.rejudge', 'calendar.event',
    'resource.calendar.leaves', 'discuss.channel', 'mail.message',
)
# Removal order: what holds a reference first, so nothing is refused for being still in use.
REMOVAL_ORDER = (
    'hr.payslip', 'hr.payslip.run', 'retail.final.settlement', 'retail.sick.refund',
    'retail.holiday.cash.request', 'retail.deduction.waiver',
    'retail.advance.repayment', 'retail.travel.allowance.request',
    'retail.directive', 'retail.violation', 'retail.salary.charge',
    'retail.leave.carryover', 'retail.leave.adjustment', 'retail.absence.review',
    'retail.absence.streak', 'hr.leave', 'retail.attendance.permission',
    'retail.attendance.mission', 'retail.wage.change', 'retail.assigned.task',
    'retail.resignation', 'retail.employee.transfer', 'hr.applicant',
    'calendar.event', 'resource.calendar.leaves', 'retail.roster.change',
    'retail.attendance.rejudge', 'retail.attendance.day', 'ar.daily.attendance',
    'retail.attendance.punch', 'hr.attendance', 'retail.shift.roster',
    'retail.device.enrolment', 'retail.biometric.device', 'mail.activity',
    'ir.attachment', 'mail.message', 'discuss.channel',
)


def step(text):
    _logger.info("hr demo: %s", text)
    print("hr demo:", text, flush=True)


class Refused(Exception):
    pass


def check_database(env):
    """Every guard that does not depend on the mode. Raises Refused with the reason."""
    name = env.cr.dbname
    if name.lower() in PRODUCTION_NAMES or any(word in name.lower() for word in PRODUCTION_WORDS):
        raise Refused("%s looks like a production database; this runs on a local copy only." % name)
    if os.environ.get('HR_DEMO_CONFIRM') != name:
        raise Refused("set HR_DEMO_CONFIRM=%s to confirm this is the local database meant." % name)
    installed = set(env['ir.module.module'].sudo().search(
        [('name', 'in', REQUIRED_MODULES), ('state', '=', 'installed')]).mapped('name'))
    missing = sorted(set(REQUIRED_MODULES) - installed)
    if missing:
        raise Refused("not installed here: %s. This script never installs a module."
                      % ", ".join(missing))
    # House rule 1: closing a month is the user's act alone. A closed month freezes its days, and
    # a database that wants months closed before payslips are confirmed would need one closed.
    if env['retail.attendance.month.close'].sudo().search_count([('state', '=', 'closed')]):
        raise Refused("an attendance month is closed on this database; the dataset is only "
                      "built where no month is closed.")
    if env.company.root_id.sudo().retail_require_closed_month:
        raise Refused("payslips here need the attendance month closed first, and this script "
                      "never closes a month.")


class HrDemo:

    def __init__(self, env):
        admin = env.ref('base.user_admin')
        # As the administrator with the system's rights, as the module's own scheduled jobs act:
        # the records carry a real person's name, and every check that asks "is this HR" or "is
        # this the General Manager" is answered the way it is for him.
        self.env = env(user=admin.id, su=True, context=dict(
            env.context, tz='Africa/Cairo', mail_create_nolog=True, mail_notrack=True,
            tracking_disable=True, mail_auto_subscribe_no_notify=True))
        self.admin = admin
        self.company = self.env.company
        self.now = datetime.now(TZ)
        self.today = self.company._retail_today()
        anchor = os.environ.get('HR_DEMO_CYCLE')
        anchor = fields.Date.to_date(anchor) if anchor else self.today
        self.start, self.end = self.company._retail_financial_month(anchor)
        if self.start > self.today:
            raise Refused("the cycle %s - %s has not begun." % (self.start, self.end))
        self.rng = random.Random(20260921)
        self.leaver = None
        self.transfer_plan, self.extra_branches, self.last_day = {}, {}, {}
        self.occupied = set()
        self.marked = set()
        self.restore = {}
        self.failures = []
        self.done = []

    # ------------------------------------------------------------------ bookkeeping

    def mark(self, records):
        """Register records as the dataset's, so HR_DEMO=remove finds them."""
        values = []
        for record in records:
            key = (record._name, record.id)
            if key in self.marked:
                continue
            self.marked.add(key)
            values.append({'module': MARK_MODULE, 'model': record._name, 'res_id': record.id,
                           'name': '%s_%s' % (record._name.replace('.', '_'), record.id),
                           'noupdate': True})
        if values:
            self.env['ir.model.data'].sudo().create(values)
        return records

    def remember(self, record, names):
        """Keep what an existing record held before the dataset wrote over it (first write wins)."""
        key = '%s,%s' % (record._name, record.id)
        held = self.restore.setdefault(key, {})
        for name in names:
            if name in held:
                continue
            value = record[name]
            field = record._fields[name]
            if field.type == 'many2one':
                value = value.id or False
            elif field.type == 'date':
                value = fields.Date.to_string(value) if value else False
            held[name] = value

    def create(self, model, values):
        return self.mark(self.env[model].create(values))

    def section(self, name, method):
        """One part of the dataset in a savepoint: a part that cannot be made here is reported
        and skipped, and the others still go in."""
        step(name)
        try:
            with self.env.cr.savepoint():
                result = method()
            self.done.append((name, result or ''))
        except Exception as error:  # noqa: BLE001 -- reported at the end, the rest goes on
            self.env.invalidate_all()
            _logger.exception("hr demo: %s failed", name)
            self.failures.append((name, str(error).splitlines()[0] if str(error) else repr(error)))

    # ------------------------------------------------------------------ time

    def utc(self, day, hours, minutes=0):
        local = datetime.combine(day, time(0, 0), tzinfo=TZ) + timedelta(hours=hours,
                                                                         minutes=minutes)
        return local.astimezone(UTC).replace(tzinfo=None)

    def shift_window(self, shift, day):
        """(start, end) in UTC of a shift on its day; the end may fall on the next day."""
        length = (shift.hour_to - shift.hour_from) % 24 or 24
        start = self.utc(day, shift.hour_from)
        return start, start + timedelta(hours=length)

    def days(self, first=None, last=None):
        day, last = first or self.start, last or self.end
        while day <= last:
            yield day
            day += timedelta(days=1)

    # ------------------------------------------------------------------ the people

    def people(self):
        Department = self.env['hr.department']
        root = self.env.ref('ar_hr.branches_department')
        # The branches only: head office works one fixed shift judged without a roster, and the
        # branches already carry every case the reports print.
        self.branches = Department.search([('parent_id', '=', root.id)], order='name, id')
        Employee = self.env['hr.employee']
        domain = without_watch_only(self.env, [
            ('active', '=', True), ('retail_is_executive', '=', False),
            ('department_id', 'child_of', self.branches.ids)])
        employees = Employee.search(domain, order='id').filtered(
            lambda e: not (e.user_id and e.user_id._is_system()))
        if not employees:
            raise Refused("no active employee in any branch to build the dataset around.")
        managers = self.branches.manager_id
        self.employees = employees
        self.managers = employees & managers
        # The incidents are spread over the branches in turn, so every branch's sheet has some.
        by_branch = {}
        for employee in employees - managers:
            by_branch.setdefault(self.branch_of(employee).id, []).append(employee)
        queues = [people for _branch, people in sorted(by_branch.items())]
        self.workers = []
        while any(queues):
            for people in queues:
                if people:
                    self.workers.append(people.pop(0))
        if not self.workers:
            self.workers = list(employees)
        self._next_worker = 0
        filled = 0
        for index, employee in enumerate(employees):
            filled += self.fill_file(employee, index)
        self.occupied = self.days_on_file()
        return "%d employees in %d branches, %d file gaps filled" % (
            len(employees), len(self.branches), filled)

    def days_on_file(self):
        """(employee id, day) of the cycle that already hold something real -- a scan, leave, an
        errand, a permission. The dataset writes nothing on them: a real day is never doubled."""
        ids = self.employees.ids
        first, last = self.utc(self.start, 0), self.utc(self.end + timedelta(days=1), 0)
        days = set()
        for punch in self.env['retail.attendance.punch'].search(
                [('employee_id', 'in', ids), ('punch_time', '>=', first),
                 ('punch_time', '<', last)]):
            moment = punch.punch_time.replace(tzinfo=UTC).astimezone(TZ)
            days.add((punch.employee_id.id, moment.date()))
        spans = [(leave.employee_id.id, leave.request_date_from, leave.request_date_to)
                 for leave in self.env['hr.leave'].search(
                     [('employee_id', 'in', ids), ('state', 'not in', ('refuse', 'cancel')),
                      ('request_date_from', '<=', self.end),
                      ('request_date_to', '>=', self.start)])]
        spans += [(mission.employee_id.id, mission.date_from, mission.date_to)
                  for mission in self.env['retail.attendance.mission'].search(
                      [('employee_id', 'in', ids), ('date_from', '<=', self.end),
                       ('date_to', '>=', self.start)])]
        for employee_id, first_day, last_day in spans:
            for day in self.days(max(first_day, self.start), min(last_day, self.end)):
                days.add((employee_id, day))
        days |= {(permission.employee_id.id, permission.date) for permission in self.env[
            'retail.attendance.permission'].search(
            [('employee_id', 'in', ids), ('date', '>=', self.start), ('date', '<=', self.end)])}
        return days

    def branch_of(self, employee):
        root = self.env.ref('ar_hr.branches_department')
        node = employee.department_id
        while node.parent_id and node.parent_id != root:
            node = node.parent_id
        return node

    def fill_file(self, employee, index):
        """What a payslip, a leave year and the bank letter need, where the file has nothing:
        recorded with the value replaced, and put back on removal."""
        filled = 0
        if not employee.hire_date:
            self.remember(employee, ['hire_date'])
            employee.hire_date = date(2021 + index % 4, 1 + (index * 5) % 12, 1 + (index * 7) % 27)
            filled += 1
        version = employee.version_id
        values = {}
        if not version.contract_date_start:
            values['contract_date_start'] = employee.hire_date
        if not version.wage:
            values['wage'] = 9500.0 if employee in self.managers else \
                round(self.rng.randint(5000, 7200) / 50) * 50
        if not version.retail_payment_method:
            values['retail_payment_method'] = 'cash' if index % 3 == 2 else 'bank_transfer'
        method = values.get('retail_payment_method') or version.retail_payment_method
        if method == 'bank_transfer' and not version.retail_bank_account_number:
            values['retail_bank_account_number'] = '1002%010d' % (900000 + employee.id)
        if values:
            self.remember(version, list(values))
            version.write(values)
            filled += len(values)
        return filled

    def pick(self, exclude=()):
        """The next worker in turn, skipping those already given a part that excludes others."""
        for _turn in range(len(self.workers)):
            employee = self.workers[self._next_worker % len(self.workers)]
            self._next_worker += 1
            if employee not in exclude:
                return employee
        return self.workers[0]

    # ------------------------------------------------------------------ terminals and roster

    def terminals(self):
        Device = self.env['retail.biometric.device']
        Enrolment = self.env['retail.device.enrolment']
        self.devices = {}
        made = 0
        for branch in self.branches:
            device = Device.search([('department_id', '=', branch.id), ('active', '=', True)],
                                   limit=1)
            if not device:
                device = self.create('retail.biometric.device', {
                    'name': "جهاز بصمة %s" % branch.name, 'department_id': branch.id,
                    'serial_number': 'HRDEMO%04d' % branch.id, 'note': MARK})
                made += 1
            self.devices[branch.id] = device
        self.numbers = {}
        enrolled = 0
        for employee in self.employees:
            for branch in {self.branch_of(employee)} | self.extra_branches.get(employee.id, set()):
                device = self.devices[branch.id]
                enrolment = Enrolment.search([('device_id', '=', device.id),
                                              ('employee_id', '=', employee.id),
                                              ('active', '=', True)], limit=1)
                if not enrolment:
                    taken = set(Enrolment.with_context(active_test=False).search(
                        [('device_id', '=', device.id)]).mapped('device_user_id'))
                    number = 9001
                    while str(number) in taken:
                        number += 1
                    enrolment = self.create('retail.device.enrolment', {
                        'device_id': device.id, 'device_user_id': str(number),
                        'employee_id': employee.id, 'note': MARK})
                    enrolled += 1
                self.numbers[(employee.id, branch.id)] = enrolment.device_user_id
        return "%d terminals made, %d enrolments made" % (made, enrolled)

    def shifts(self):
        Shift = self.env['retail.shift.type']
        found = {code: Shift.search([('code', '=', code), ('active', '=', True)], limit=1)
                 for code in ('MORNING_A', 'MORNING_B', 'SPLIT_A', 'EVENING_A')}
        found = [shift for shift in found.values() if shift]
        if not found:
            found = list(Shift.search([('active', '=', True), ('shift_family', '!=', 'night')],
                                      limit=3))
        if not found:
            found = [self.create('retail.shift.type', {
                'name': "صباحي 8 - 5", 'code': 'HRDEMO_AM', 'shift_family': 'morning',
                'hour_from': 8.0, 'hour_to': 17.0, 'effective_date': date(2024, 1, 1),
                'note': MARK})]
        return found

    def roster(self):
        Roster = self.env['retail.shift.roster'].with_context(retail_defer_pairing=True)
        Policy = self.env['retail.branch.policy']
        shifts = self.shifts()
        manager_shift = next((s for s in shifts if s.code == 'MORNING_B'), shifts[0])
        existing = {(row.employee_id.id, row.date): row for row in Roster.search(
            [('employee_id', 'in', self.employees.ids), ('date', '>=', self.start),
             ('date', '<=', self.end)])}
        self.plan = {}
        rows = []
        for index, employee in enumerate(self.employees):
            policy = Policy._for_department(employee.department_id)
            rest = int(policy.rest_dayofweek) if policy and policy.rest_dayofweek else 4
            shift = manager_shift if employee in self.managers else shifts[index % len(shifts)]
            last = self.last_day.get(employee.id, self.end)
            for day in self.days(last=last):
                row = existing.get((employee.id, day))
                if row:
                    self.plan[(employee.id, day)] = None if row.is_rest else row.shift_type_id
                    continue
                is_rest = day.weekday() == rest
                self.plan[(employee.id, day)] = None if is_rest else shift
                rows.append({'employee_id': employee.id, 'date': day, 'is_rest': is_rest,
                             'shift_type_id': False if is_rest else shift.id,
                             'note': MARK})
        self.mark(Roster.create(rows))
        return "%d roster days" % len(rows)

    def working_days(self, employee):
        """The days of the cycle this person was rostered on a shift that has already ended."""
        now = self.now.astimezone(UTC).replace(tzinfo=None)
        result = []
        for day in self.days(last=min(self.end, self.today)):
            shift = self.plan.get((employee.id, day))
            if shift and self.shift_window(shift, day)[1] <= now \
                    and (employee.id, day) not in self.occupied:
                result.append(day)
        return result

    def take(self, employee, count, consecutive=False, kind=None):
        """`count` free working days of this person for one incident, marked busy with `kind`."""
        free = [day for day in self.working_days(employee) if (employee.id, day) not in self.busy]
        if len(free) < count:
            return []
        if consecutive:
            runs = [free[i:i + count] for i in range(len(free) - count + 1)
                    if all((free[i + k + 1] - free[i + k]).days <= 2 for k in range(count - 1))]
            if not runs:
                return []
            chosen = runs[len(runs) // 2]
        else:
            chosen = sorted(self.rng.sample(free, count))
        for day in chosen:
            self.busy[(employee.id, day)] = kind
        return chosen

    # ------------------------------------------------------------------ the month's events

    def plan_events(self):
        """Who has what happen on which day, decided before a single scan is written, so the scans
        agree with the leave, the errands and the permissions recorded beside them."""
        self.busy = {}
        self.events = {}
        roles = {role: self.pick(exclude={self.leaver}) for role in (
            'streak', 'absent', 'late', 'late2', 'forgot', 'overtime', 'overtime2', 'early',
            'permission', 'mission_full', 'mission_half', 'annual', 'sick_long', 'sick_short',
            'unpaid')}

        def event(role, count, kind, consecutive=False):
            employee = roles[role]
            for day in self.take(employee, count, consecutive=consecutive, kind=kind):
                self.events.setdefault(kind, []).append((employee, day))

        event('streak', 3, 'absent', consecutive=True)
        event('absent', 1, 'absent')
        # Past the monthly permission balance (240 minutes on the seeded policies), so the
        # lateness ladder reaches its warnings and a deduction rather than being absorbed.
        event('late', 6, 'late')
        event('late2', 3, 'late')
        event('forgot', 2, 'forgot')
        event('overtime', 4, 'overtime')
        event('overtime2', 3, 'overtime')
        event('early', 2, 'early')
        event('late', 1, 'permission_late')
        event('permission', 1, 'permission_early')
        event('permission', 1, 'permission_both')
        event('mission_full', 1, 'mission_full')
        event('mission_half', 1, 'mission_half')
        event('annual', 3, 'annual', consecutive=True)
        event('sick_long', 6, 'sick_long', consecutive=True)
        event('sick_short', 2, 'sick_short', consecutive=True)
        event('unpaid', 2, 'unpaid', consecutive=True)
        return ", ".join("%s %d" % (kind, len(rows)) for kind, rows in sorted(self.events.items()))

    def scans(self):
        Punch = self.env['retail.attendance.punch']
        no_scan = ('absent', 'mission_full', 'annual', 'sick_long', 'sick_short', 'unpaid')
        rows = []
        for employee in self.employees:
            for day in self.working_days(employee):
                kind = self.busy.get((employee.id, day))
                if kind in no_scan:
                    continue
                shift = self.plan[(employee.id, day)]
                start, end = self.shift_window(shift, day)
                arrive = start - timedelta(minutes=self.rng.randint(1, 12))
                leave = end + timedelta(minutes=self.rng.randint(0, 12))
                if kind in ('late', 'permission_late'):
                    arrive = start + timedelta(minutes=self.rng.randint(45, 75))
                elif kind == 'overtime':
                    leave = end + timedelta(minutes=self.rng.randint(130, 200))
                elif kind in ('early', 'permission_early'):
                    leave = end - timedelta(minutes=self.rng.randint(40, 55))
                elif kind == 'permission_both':
                    arrive = start + timedelta(minutes=30)
                    leave = end - timedelta(minutes=30)
                branch = self.branch_on(employee, day)
                device = self.devices[branch.id]
                number = self.numbers[(employee.id, branch.id)]
                rows.append({'device_id': device.id, 'device_user_id': number,
                             'punch_time': arrive})
                if kind not in ('forgot', 'mission_half'):
                    rows.append({'device_id': device.id, 'device_user_id': number,
                                 'punch_time': leave})
        self.mark(Punch.create(rows))
        # Every terminal has delivered: a day with no scan is then an absence, not a terminal still
        # to be heard from.
        for device in self.devices.values():
            if device in self.mark_set('retail.biometric.device') or not device.last_seen:
                device.last_seen = self.now.astimezone(UTC).replace(tzinfo=None)
        Punch._cron_build_attendances(employee_ids=self.employees.ids)
        return "%d scans" % len(rows)

    def mark_set(self, model):
        return self.env[model].browse([rid for name, rid in self.marked if name == model])

    def branch_on(self, employee, day):
        transfer = self.transfer_plan.get(employee.id)
        if transfer and day < transfer[1]:
            return transfer[0]
        return self.branch_of(employee)

    # ------------------------------------------------------------------ the requests

    def attachment(self, name):
        return self.create('ir.attachment', {
            'name': name, 'datas': 'JVBERi0xLjQKJSBIUi1ERU1PCg==', 'mimetype': 'application/pdf',
            'description': MARK, 'res_model': 'hr.leave'})

    def leave(self, employee, xmlid, first, last, **values):
        leave = self.create('hr.leave', {
            'employee_id': employee.id, 'holiday_status_id': self.env.ref(xmlid).id,
            'request_date_from': first, 'request_date_to': last,
            'private_name': MARK, **values})
        if leave.state not in ('validate', 'validate1'):
            leave.action_approve()
        if leave.state == 'validate1':
            leave.action_validate()
        return leave

    def leaves(self):
        made = []
        annual = self.events.get('annual', [])
        if annual:
            employee = annual[0][0]
            # The opening balance from the paper file, as HR enters it: enough for the leave.
            self.create('retail.leave.adjustment', {
                'employee_id': employee.id, 'balance_type': 'annual', 'method': 'set',
                'target': 15.0, 'date': self.start, 'reason': "%s رصيد افتتاحي من الملف الورقي"
                % MARK})
            days = [day for _employee, day in annual]
            made.append(self.leave(employee, 'ar_leave.leave_type_annual', days[0], days[-1]))
        sick = self.events.get('sick_long', [])
        if sick:
            employee = sick[0][0]
            days = [day for _employee, day in sick]
            # 86 days of sick leave earlier in the leave year: the days in the cycle then cross
            # from the 75% band into the 85% one (SICK_TIERS), as the report is meant to show.
            year_start = employee._retail_leave_year_of(self.start - timedelta(days=1))[0]
            first = max(filter(None, [year_start, self.start - timedelta(days=86)]))
            if first < self.start:
                made.append(self.leave(
                    employee, 'ar_leave.leave_type_sick', first, self.start - timedelta(days=1),
                    supported_attachment_ids=[(6, 0, self.attachment('شهادة مرضية.pdf').ids)]))
            made.append(self.leave(
                employee, 'ar_leave.leave_type_sick', days[0], days[-1],
                supported_attachment_ids=[(6, 0, self.attachment('شهادة مرضية.pdf').ids)]))
        short = self.events.get('sick_short', [])
        if short:
            days = [day for _employee, day in short]
            made.append(self.leave(
                short[0][0], 'ar_leave.leave_type_sick', days[0], days[-1],
                supported_attachment_ids=[(6, 0, self.attachment('شهادة مرضية.pdf').ids)]))
        unpaid = self.events.get('unpaid', [])
        if unpaid:
            days = [day for _employee, day in unpaid]
            made.append(self.leave(unpaid[0][0], 'ar_leave.leave_type_unpaid', days[0], days[-1],
                                   retail_unpaid_reason='personal'))
        return "%d leaves approved" % len(made)

    def permissions(self):
        reasons = {'late': "ظرف عائلي الصبح", 'early': "متابعة طبية", 'both': "مشوار حكومي"}
        made = 0
        for kind in ('late', 'early', 'both'):
            for employee, day in self.events.get('permission_' + kind, []):
                self.create('retail.attendance.permission', {
                    'employee_id': employee.id, 'date': day, 'kind': kind,
                    'minutes': 60 if kind != 'both' else 30,
                    'reason': "%s %s" % (MARK, reasons[kind])})
                made += 1
        return "%d permissions" % made

    def missions(self):
        made = 0
        for employee, day in self.events.get('mission_full', []):
            self.create('retail.attendance.mission', {
                'employee_id': employee.id, 'date_from': day, 'date_to': day,
                'mission_type': 'full', 'destination': "المخزن الرئيسي - العبور",
                'reason': "%s جرد واستلام بضاعة" % MARK})
            made += 1
        for employee, day in self.events.get('mission_half', []):
            self.create('retail.attendance.mission', {
                'employee_id': employee.id, 'date_from': day, 'date_to': day,
                'mission_type': 'half', 'half_period': 'second_half',
                'destination': "مكتب التأمينات", 'reason': "%s تسليم أوراق" % MARK})
            made += 1
        return "%d errands" % made

    def judge(self):
        Day = self.env['retail.attendance.day']
        last = min(self.end, self.today)
        Day._cron_build_days(employee_ids=self.employees.ids, date_from=self.start, date_to=last)
        Attendance = self.env['hr.attendance']
        Attendance._cron_calculate_overtime(
            employee_ids=self.employees.ids, date_from=self.utc(self.start, 0) - timedelta(days=1),
            date_to=self.utc(last + timedelta(days=1), 0))
        overtime = Attendance.search([('employee_id', 'in', self.employees.ids),
                                      ('retail_shift_day', '>=', self.start),
                                      ('retail_shift_day', '<=', last),
                                      ('retail_overtime_state', '=', 'draft'),
                                      ('retail_overtime_hours', '>', 0)])
        # The branch manager proposes, the operations manager approves; the last one stays with
        # him, so "still waiting" has something to show.
        waiting = overtime[-1:]
        approved = overtime - waiting
        # Put forward and approved by two different people, as the rule wants.
        approved.with_env(self.env(user=SUPERUSER_ID)).action_overtime_propose()
        note = ""
        if approved.with_env(self.env)._retail_decider_role_is_filled():
            approved.action_overtime_approve()
        else:
            # Nobody holds the Operations Manager role on this database, so the button refuses
            # everybody; the approval is written exactly as the button writes it.
            approved.write({'retail_overtime_state': 'approved',
                            'retail_overtime_decided_by': self.admin.id,
                            'retail_overtime_decided_on': fields.Datetime.now()})
            note = " (no Operations Manager here: approval written as the button writes it)"

        days = Day.search([('employee_id', 'in', self.employees.ids),
                           ('date', '>=', self.start), ('date', '<=', last)])
        return "%d days judged (%d absent, %d with a deduction), %d overtime records approved%s" % (
            len(days), len(days.filtered(lambda d: d.state == 'absent')),
            len(days.filtered(lambda d: d.deduction_days > 0)), len(approved), note)

    def waiver(self):
        Day = self.env['retail.attendance.day']
        late = [employee for employee, _day in self.events.get('late', [])]
        day = Day.search([('employee_id', 'in', [e.id for e in late]),
                          ('date', '>=', self.start), ('date', '<=', self.end),
                          ('deduction_days', '>', 0), ('state', '!=', 'absent')],
                         order='date', limit=1) or Day.search(
            [('employee_id', 'in', self.employees.ids), ('date', '>=', self.start),
             ('date', '<=', self.end), ('deduction_days', '>', 0)], order='date', limit=1)
        if not day:
            raise UserError("no judged day carries a deduction to waive")
        self.create('retail.deduction.waiver', {
            'day_id': day.id, 'reason': "%s الزحمة في الطريق الدائري، اتأكدنا من المرور" % MARK})
        return "%s on %s" % (day.employee_id.name, day.date)

    # ------------------------------------------------------------------ pay and discipline

    def discipline(self):
        made = 0
        for violation_type, text in (
                ('workplace', "ساب مكانه على الكاشير ربع ساعة من غير ما يبلّغ"),
                ('left_without_permission', "مشي قبل آخر الوردية من غير إذن"),
                ('hierarchy', "اتخطى مشرف الصالة وكلم المدير مباشرة"),
                ('uniform', "مش لابس الزي")):
            employee = self.pick(exclude={self.leaver})
            day = self.start + timedelta(days=3 + made * 4)
            violation = self.create('retail.violation', {
                'employee_id': employee.id, 'date': min(day, self.today),
                'violation_type': violation_type, 'description': "%s %s" % (MARK, text),
                'hr_days': 0.5 if violation_type == 'uniform' else 0.0})
            violation.action_submit()
            violation.action_approve()
            self.mark(violation.sudo().charge_id)
            made += 1
        charges = []
        for charge_type, reason_type, amount, text, extra in (
                ('deduction', 'cashier_shortage', 150.0, "عجز في درج الكاشير", {}),
                ('deduction', 'damaged_goods', 90.0, "كرتونة زيت اتكسرت في الاستلام", {}),
                ('advance', 'advance', 1200.0, "سلفة على المرتب", {'installment_count': 3})):
            employee = self.pick(exclude={self.leaver})
            charge = self.create('retail.salary.charge', {
                'employee_id': employee.id, 'charge_type': charge_type,
                'reason_type': reason_type, 'amount': amount,
                'date': min(self.start + timedelta(days=5), self.today),
                'reason': "%s %s" % (MARK, text), **extra})
            charge.action_confirm()
            for step_name in ('action_approve_hr', 'action_approve_gm',
                              'action_approve_operations'):
                if charge.state == 'to_approve':
                    try:
                        getattr(charge, step_name)()
                    except UserError:
                        pass
            if charge.state != 'approved':
                raise UserError("%s stayed %s" % (charge.display_name, charge.state))
            charges.append(charge)
        return "%d violations approved, %d deductions and advances approved" % (made, len(charges))

    def wages(self):
        raised = self.pick(exclude={self.leaver})
        waiting = self.pick(exclude={self.leaver, raised})
        made = []
        for employee, rise, approve in ((raised, 0.10, True), (waiting, 0.08, False)):
            version = employee.version_id
            self.remember(version, ['wage'])
            new_wage = round(version.wage * (1 + rise) / 50) * 50
            change = self.create('retail.wage.change', {
                'version_id': version.id, 'old_wage': version.wage, 'new_wage': new_wage})
            change._retail_gm_request(action='ar_payroll.action_retail_wage_change',
                                          key='gm_wage_changes')
            if approve:
                change.action_retail_gm_approve()
            made.append(change)
        return ", ".join("%s %s" % (c.employee_id.name, c.gm_state) for c in made)

    def holiday_cash(self):
        employee = self.pick(exclude={self.leaver})
        self.create('retail.leave.adjustment', {
            'employee_id': employee.id, 'balance_type': 'holiday', 'method': 'add', 'days': 2.0,
            'date': self.start, 'reason': "%s عيدين اشتغلهم قبل تشغيل السيستم" % MARK})
        request = self.create('retail.holiday.cash.request', {
            'employee_id': employee.id, 'year': self.today.year, 'days': 1.0,
            'reason': "%s صرف يوم من رصيد الأعياد" % MARK})
        request.action_submit()
        request.action_approve()
        return "%s, %s" % (employee.name, request.state)

    def travel(self):
        system = self.env(user=SUPERUSER_ID, su=True)
        made = 0
        for offset in (4, 11):
            employee = self.pick(exclude={self.leaver})
            home = self.branch_of(employee)
            other = (self.branches - home)[:1]
            if not other:
                break
            day = min(self.start + timedelta(days=offset), self.today)
            request = self.create('retail.travel.allowance.request', {
                'employee_id': employee.id, 'travel_type': 'branch',
                'from_department_id': home.id, 'to_department_id': other.id,
                'date_from': day, 'date_to': day,
                'purpose': "%s تغطية عجز في %s" % (MARK, other.name)})
            # Submitted by one and decided by another: nobody approves their own request.
            request.with_env(system).action_submit()
            request.action_approve()
            made += 1
        return "%d journeys approved" % made

    # ------------------------------------------------------------------ people moving

    def plan_moves(self):
        """The transfer and the resignation shape the roster, so they are decided first."""
        self.leaver = self.pick()
        if len(self.branches) > 1:
            mover = self.pick(exclude={self.leaver})
            home = self.branch_of(mover)
            to = (self.branches - home)[:1]
            when = min(self.start + timedelta(days=9), self.today)
            self.transfer_plan[mover.id] = (home, when, to)
            self.extra_branches[mover.id] = {home, to}
            self.mover = mover
        submitted = self.start + timedelta(days=1)
        last = submitted + timedelta(days=18)
        if last < self.today and last <= self.end:
            self.last_day[self.leaver.id] = last
        self.resignation_dates = (submitted, last)
        return "transfer %s, resignation %s" % (
            getattr(self, 'mover', self.env['hr.employee']).name or '-', self.leaver.name)

    def transfer(self):
        if not self.transfer_plan:
            return "one branch only: nothing to transfer between"
        Wizard = self.env['retail.employee.transfer.wizard']
        employee = self.mover
        home, when, to = self.transfer_plan[employee.id]
        self.remember(employee, ['department_id'])
        Wizard.create({'employee_id': employee.id, 'move': 'transfer', 'to_department_id': to.id,
                       'date': when, 'reason': "%s نقل لسد عجز في %s" % (MARK, to.name)}
                      ).action_confirm()
        covering = self.pick(exclude={self.leaver, employee})
        elsewhere = (self.branches - self.branch_of(covering))[-1:]
        first = min(self.start + timedelta(days=12), self.today)
        Wizard.create({'employee_id': covering.id, 'move': 'cover',
                       'to_department_id': elsewhere.id, 'date': first,
                       'date_end': first + timedelta(days=2),
                       'reason': "%s تغطية إجازات" % MARK}).action_confirm()
        self.mark(self.env['retail.employee.transfer'].search(
            [('employee_id', 'in', [employee.id, covering.id]),
             ('reason', 'like', MARK)]))
        return "%s moved to %s on %s; %s covers %s" % (employee.name, to.name, when,
                                                       covering.name, elsewhere.name)

    def resignations(self):
        submitted, last = self.resignation_dates
        employee = self.leaver
        self.remember(employee, ['active', 'departure_date', 'departure_reason_id',
                                 'departure_description'])
        self.remember(employee.version_id, ['contract_date_end'])
        cleared = self.create('retail.resignation', {
            'employee_id': employee.id, 'submitted_on': submitted, 'last_working_day': last,
            'reason': "%s لقى شغل أقرب لبيته" % MARK, 'custody_ids': [
                (0, 0, {'name': "زي العمل", 'returned': True}),
                (0, 0, {'name': "كارت الدخول", 'returned': True})]})
        cleared.action_submit()
        if employee.id in self.last_day:
            cleared.action_accept()
            cleared.action_clear()
        staying = self.pick(exclude={self.leaver})
        later = min(self.start + timedelta(days=15), self.today)
        notice = self.create('retail.resignation', {
            'employee_id': staying.id, 'submitted_on': later,
            'last_working_day': later + timedelta(days=20),
            'reason': "%s سفر للخارج" % MARK, 'custody_ids': [
                (0, 0, {'name': "عهدة مفاتيح المخزن", 'returned': False})]})
        notice.action_submit()
        return "%s %s, %s %s" % (employee.name, cleared.state, staying.name, notice.state)

    # ------------------------------------------------------------------ the office

    def tasks(self):
        # Given by the administrator: a task shows to its two people only, so the Tasks report lists
        # these for him and for whoever received them, not for HR.
        users = self.employees.user_id.filtered(lambda u: u.active and not u.share
                                                and not u._is_system()) or self.admin
        made = []
        for index, (name, due, done) in enumerate((
                ("جرد ثلاجات الألبان", 3, True), ("مراجعة تواريخ صلاحية المعلبات", 6, True),
                ("تسليم كشف الورديات الجديد", 10, False), ("تدريب الكاشير الجديد", 25, False))):
            user = users[index % len(users)]
            task = self.create('retail.assigned.task', {
                'name': name, 'user_id': user.id, 'description': MARK,
                'date_deadline': self.start + timedelta(days=due)})
            if done:
                task.action_done()
            made.append(task)
        directives = 0
        for index, (name, hours, done) in enumerate((
                ("رص عروض الأسبوع في المدخل", 48, True),
                ("إرسال صور الرفوف بعد الترتيب", 24 * 9, False))):
            branch = self.branches[index % len(self.branches)]
            directive = self.create('retail.directive', {
                'name': name, 'department_id': branch.id, 'description': MARK,
                'penalize': False,
                'deadline': self.now.astimezone(UTC).replace(tzinfo=None) + timedelta(hours=hours)})
            if done:
                directive.action_done()
            directives += 1
        return "%d tasks, %d directives" % (len(made), directives)

    def applicants(self):
        Stage = self.env['hr.recruitment.stage']
        stages = Stage.search([('hired_stage', '=', False)], order='sequence, id')
        jobs = self.env['hr.job'].search([], limit=3) or self.create('hr.job', [
            {'name': "كاشير"}, {'name': "منسق ممرات"}])
        refuse = self.env['hr.applicant.refuse.reason'].search([], limit=1)
        names = ("محمد سيد عبد العال", "مريم حسن الشافعي", "أحمد فتحي عطية", "نورهان عادل زكي",
                 "يوسف جمال البنا", "سارة منصور غنيم", "عمر خالد رشدي", "آية إبراهيم مرسي")
        made = 0
        for index, name in enumerate(names):
            branch = self.branches[index % len(self.branches)]
            applicant = self.create('hr.applicant', {
                'partner_name': name, 'department_id': branch.id,
                'job_id': jobs[index % len(jobs)].id if jobs else False,
                'stage_id': stages[index % len(stages)].id if stages else False,
                'applicant_notes': MARK})
            if index == len(names) - 1 and refuse:
                applicant.write({'refuse_reason_id': refuse.id, 'active': False})
            made += 1
        return "%d applications" % made

    # ------------------------------------------------------------------ the payroll

    def payroll(self):
        Payslip = self.env['hr.payslip']
        run = self.create('hr.payslip.run', {'date_start': self.start, 'date_end': self.end,
                                             'name': "%s %s" % (MARK, self.start)})
        employees = self.env['hr.employee'].with_context(active_test=False).browse(
            self.employees.ids)
        existing = Payslip.search([('employee_id', 'in', employees.ids),
                                   ('date_from', '=', self.start), ('state', '!=', 'cancel')])
        confirmed, refused = 0, []
        for employee in employees - existing.employee_id:
            reason = employee._retail_unpayable_reason()
            if reason:
                refused.append("%s: %s" % (employee.name, reason))
                continue
            payslip = self.create('hr.payslip', {
                'employee_id': employee.id, 'date_from': self.start, 'date_to': self.end,
                'payslip_run_id': run.id, 'company_id': employee.company_id.id})
            payslip.compute_sheet()
            try:
                with self.env.cr.savepoint():
                    payslip.action_payslip_done()
                confirmed += 1
            except UserError as error:
                payslip.invalidate_recordset()
                refused.append("%s: %s" % (employee.name, str(error).splitlines()[0]))
        if refused:
            self.failures.append(("payslips left in draft", "; ".join(refused)))
        return "%d payslips confirmed, %d left in draft" % (confirmed, len(refused))

    # ------------------------------------------------------------------ the whole run

    def fill(self):
        step("cycle %s - %s, activity up to %s" % (self.start, self.end,
                                                    min(self.end, self.today)))
        started = self.env.cr.now()
        self.section("people", self.people)
        if not hasattr(self, 'employees'):
            raise Refused("; ".join(text for _name, text in self.failures))
        self.section("transfer and resignation plan", self.plan_moves)
        self.section("transfer", self.transfer)
        self.section("terminals", self.terminals)
        self.section("roster", self.roster)
        self.section("events", self.plan_events)
        self.section("scans", self.scans)
        self.section("leave", self.leaves)
        self.section("permissions", self.permissions)
        self.section("errands", self.missions)
        self.section("judging the days", self.judge)
        self.section("waiver", self.waiver)
        self.section("violations and deductions", self.discipline)
        self.section("wage changes", self.wages)
        self.section("official holiday cash", self.holiday_cash)
        self.section("travel", self.travel)
        self.section("resignations", self.resignations)
        self.section("tasks and directives", self.tasks)
        self.section("applicants", self.applicants)
        self.section("payslips", self.payroll)
        for model in DERIVED_MODELS:
            if model in self.env:
                self.mark(self.env[model].with_context(active_test=False).search(
                    [('create_date', '>=', started)]))
        # Nothing the dataset made is ever mailed out.
        self.env['mail.mail'].search([('create_date', '>=', started)]).unlink()
        self.env['ir.config_parameter'].set_param(STATE_PARAM, json.dumps({
            'cycle': [str(self.start), str(self.end)], 'employees': self.employees.ids,
            'restore': self.restore, 'made_on': str(self.now)}))

    def report(self):
        step("done: %d records registered under %s" % (len(self.marked), MARK_MODULE))
        for name, result in self.done:
            print("  ok   %-30s %s" % (name, result))
        for name, error in self.failures:
            print("  FAIL %-30s %s" % (name, error))


# ---------------------------------------------------------------------- removal

def force_unlink(records):
    """Delete records the way HR would undo them: a confirmed payslip cancelled first, a decided
    record set back to draft when its model refuses to delete it decided."""
    if not records:
        return 0
    if records._name == 'hr.payslip':
        done = records.filtered(lambda p: p.state == 'done')
        if done:
            done.action_payslip_cancel()
    count = 0
    for record in records:
        if not record.exists():
            continue
        try:
            with record.env.cr.savepoint():
                record.with_context(leave_skip_state_check=True, retail_rebuild=True).unlink()
            count += 1
            continue
        except Exception:  # noqa: BLE001 -- tried again as draft below
            record.env.invalidate_all()
        state = record._fields.get('state')
        if state is not None and state.type == 'selection':
            first = state._description_selection(record.env)[0][0]
            with record.env.cr.savepoint():
                record.with_context(leave_skip_state_check=True,
                                    retail_reversing_payment=True).write({'state': first})
                record.with_context(leave_skip_state_check=True, retail_rebuild=True).unlink()
            count += 1
        else:
            raise UserError("%s could not be deleted" % record.display_name)
    return count


def remove(env):
    env = env(user=env.ref('base.user_admin').id, su=True, context=dict(
        env.context, tz='Africa/Cairo', mail_create_nolog=True, mail_notrack=True,
        tracking_disable=True, active_test=False))
    started = env.cr.now()
    Param = env['ir.config_parameter']
    state = json.loads(Param.get_param(STATE_PARAM) or '{}')
    Data = env['ir.model.data']
    marks = Data.search([('module', '=', MARK_MODULE)])
    by_model = {}
    for mark in marks:
        by_model.setdefault(mark.model, []).append(mark.res_id)
    order = list(REMOVAL_ORDER) + sorted(set(by_model) - set(REMOVAL_ORDER))
    failures = []
    # A confirmed payslip is cancelled before it is deleted, which OCA allows only with this
    # setting on; it is put back as it was afterwards.
    cancel_param = 'payroll.allow_cancel_payslips'
    could_cancel = Param.get_param(cancel_param)
    Param.set_param(cancel_param, 'True')
    for model in order:
        if model not in by_model or model not in env:
            continue
        records = env[model].browse(by_model[model]).exists()
        step("removing %d %s" % (len(records), model))
        try:
            force_unlink(records)
        except Exception as error:  # noqa: BLE001 -- the rest is still removed
            env.invalidate_all()
            failures.append("%s: %s" % (model, error))
    Param.set_param(cancel_param, could_cancel or False)
    step("restoring the files the dataset completed")
    for key, values in (state.get('restore') or {}).items():
        model, rid = key.split(',')
        record = env[model].browse(int(rid)).exists()
        if not record:
            continue
        if model == 'hr.employee' and 'department_id' in values:
            record.with_context(retail_department_correction=True).write(
                {'department_id': values.pop('department_id')})
        if values:
            record.write(values)
    if state.get('cycle'):
        start, end = (fields.Date.to_date(day) for day in state['cycle'])
        step("judging %s - %s again from what is left" % (start, end))
        employees = env['hr.employee'].browse(state.get('employees') or []).exists()
        # Deleting the leave, the errands and the scans had their days judged again on the way,
        # with nothing left to judge them by; the rebuild keeps a stored day, so those go first.
        env['retail.attendance.day'].search(
            [('create_date', '>=', started), ('employee_id', 'in', employees.ids)]).unlink()
        env['retail.attendance.day'].with_context(retail_rebuild=True)._cron_build_days(
            employee_ids=employees.ids, date_from=start, date_to=end)
    # The deletions above queued their days to be judged again; the rebuild has just done it.
    env['retail.attendance.rejudge'].search([('create_date', '>=', started)]).unlink()
    env['mail.mail'].search([('create_date', '>=', started)]).unlink()
    marks.exists().unlink()
    Param.set_param(STATE_PARAM, False)
    step("removed%s" % ("" if not failures else ", with failures:"))
    for failure in failures:
        print("  FAIL", failure)


# ---------------------------------------------------------------------- entry point

try:
    check_database(env)
    mode = os.environ.get('HR_DEMO', 'fill')
    if mode == 'remove':
        remove(env)
    elif mode == 'fill':
        if env['ir.config_parameter'].sudo().get_param(STATE_PARAM) or env[
                'ir.model.data'].sudo().search_count([('module', '=', MARK_MODULE)]):
            raise Refused("a dataset is already here; run with HR_DEMO=remove first.")
        demo = HrDemo(env)
        demo.fill()
        demo.report()
    else:
        raise Refused("HR_DEMO is fill or remove, not %r." % mode)
    env.cr.commit()
except Refused as refusal:
    env.cr.rollback()
    print("hr demo: REFUSED:", refusal, flush=True)
