# Retail Chain - the demo site's data.
#
# A made-up company: invented people, invented figures, nobody real. Run in `odoo shell` on a
# fresh database holding the 14 modules, after the install:
#
#   odoo shell -d retail_demo < deploy/demo/seed_demo.py
#
# Refuses any database whose name does not start with retail_demo: house rule 5 keeps demo
# data off every real database, and this is demo data by definition.
#
# The figures are meant to read well and stay consistent across the board, the analytics and the
# reports: about 120 people in 9 branches and the head office; today 80 or so in, 10 of them
# late, a few on leave or on an errand, the evening shift still to come; the month so far mostly
# on time; last month's payroll confirmed; a handful of advances and shortages; jobs and
# applicants in every stage.
import base64
import logging
import os
import random
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

_logger = logging.getLogger('retail.demo')
assert env.cr.dbname.startswith('retail_demo'), \
    "seed_demo.py runs on a retail_demo* database only, never on a real one"

random.seed(20261013)
TZ = ZoneInfo('Africa/Cairo')
UTC = ZoneInfo('UTC')
NOW = datetime.now(TZ)
TODAY = NOW.date()

# ------------------------------------------------------------------ the company The engine's own
# runs below go through sudo, as their crons do: the administrator may not write a judged day by
# hand, which is the point of judging them.


def step(title):
    _logger.info("demo: %s", title)
    print("demo:", title, flush=True)


step("language and company")
env['res.lang']._activate_lang('ar_001')
env['ir.module.module'].search([('state', '=', 'installed')])._update_translations(['ar_001'])
admin = env.ref('base.user_admin')
admin.write({'lang': 'ar_001', 'tz': 'Africa/Cairo'})
env = env(user=admin.id, context=dict(env.context, lang='ar_001', tz='Africa/Cairo'))
company = env.company.sudo()
egp = env.ref('base.EGP').sudo()
egp.active = True
# The branch companies follow their root's currency, so all of them change in one write.
env['res.company'].sudo().search([]).write({'currency_id': egp.id})
company.write({'name': "نخيل ماركت"})
logo = os.environ.get('DEMO_LOGO')
if logo and os.path.exists(logo):
    with open(logo, 'rb') as handle:
        company.logo = base64.b64encode(handle.read())
company.root_id.write({'retail_require_closed_month': False,
                       'retail_tax_gross_up': False})

# ------------------------------------------------------------------ branches and shifts

step("branches, shifts, terminals")
Dept = env['hr.department'].sudo()
root = env.ref('ar_hr.branches_department')
BRANCHES = ["فرع 1 - المعادي", "فرع 2 - مدينة نصر", "فرع 3 - شبرا", "فرع 4 - زايد الجديدة",
            "فرع 5 - الكوربة", "فرع 6 - الجيزة", "فرع 7 - الدقي", "فرع 8 - دار السعادة",
            "فرع 9 - شيراتون"]
# The install seeds placeholder branches ("فرع المعادي", "مدير فرع 1", "موظف 1 - فرع 1"):
# the demo takes those branches over under its own names and retires their placeholder people.
existing = Dept.search([('parent_id', '=', root.id)], order='id')
branches = Dept.browse()
for index, name in enumerate(BRANCHES):
    if index < len(existing):
        existing[index].name = name
        branches |= existing[index]
    else:
        branches |= Dept.create({'name': name, 'parent_id': root.id})
env['hr.employee'].sudo().search([('enrolment_ids', '=', False),
                                  ('user_id', '=', False)]).write({'active': False})
head_office = env.ref('hr.dep_administration')

Shift = env['retail.shift.type'].sudo()


def shift(code, name, start, end):
    return Shift.search([('code', '=', code)], limit=1) or Shift.create({
        'name': name, 'code': code, 'hour_from': start, 'hour_to': end,
        'shift_family': 'morning' if start < 12 else 'evening',
        'effective_date': date(2024, 1, 1)})


morning = shift('DEMO_AM', "صباحي 8 - 4", 8.0, 16.0)
evening = shift('DEMO_PM', "مسائي 3 - 11", 15.0, 23.0)
office = shift('DEMO_OFFICE', "الإدارة 9 - 5", 9.0, 17.0)

Policy = env['retail.branch.policy'].sudo()
for branch in branches:
    Policy.search([('department_id', '=', branch.id)]).unlink()
    Policy.create({'department_id': branch.id, 'shift_policy': 'roster', 'rest_dayofweek': '4',
                   'grace_minutes': 15})
Policy.search([('department_id', '=', head_office.id)]).unlink()
Policy.create({'department_id': head_office.id, 'shift_policy': 'fixed',
               'fixed_shift_type_id': office.id, 'rest_dayofweek': '4', 'grace_minutes': 15})

Device = env['retail.biometric.device'].sudo()
devices = {}
for index, department in enumerate(branches | head_office):
    devices[department.id] = Device.search([('department_id', '=', department.id)], limit=1) \
        or Device.create({'name': "جهاز %s" % department.name, 'department_id': department.id,
                          'serial_number': 'DEMO%04d' % index})

# ------------------------------------------------------------------ people

step("employees")
FIRST = ["أحمد", "محمد", "محمود", "مصطفى", "عمر", "يوسف", "كريم", "حسام", "طارق", "إسلام",
         "سارة", "منى", "ياسمين", "نورهان", "دينا", "هبة", "مريم", "آية", "رحاب", "شيماء"]
SECOND = ["علي", "حسن", "إبراهيم", "سعيد", "عادل", "فتحي", "منصور", "جمال", "رمضان", "خالد",
          "عبد الله", "سيد", "فؤاد", "عصام", "شريف"]
LAST = ["عبد الرحمن", "الشريف", "النجار", "السيد", "عبد العزيز", "حمدي", "الدسوقي", "سليمان",
        "مرسي", "عطية", "زكي", "البنا", "رشدي", "صبري", "غنيم"]
JOBS = [("كاشير", 5200, 6400), ("منسق ممرات", 4800, 5600), ("أمين مخزن", 5600, 6800),
        ("مشرف صالة", 7000, 8500), ("جزار", 6200, 7500), ("خباز", 5800, 7000),
        ("مسؤول خضار وفاكهة", 5000, 6000)]
OFFICE_JOBS = [("محاسب", 8000, 11000), ("أخصائي موارد بشرية", 8500, 11000),
               ("مسؤول مشتريات", 9000, 12000), ("مسؤول تقنية معلومات", 9000, 12500)]
Job = env['hr.job'].sudo()
jobs = {name: Job.search([('name', '=', name)], limit=1) or Job.create({'name': name})
        for name, _low, _high in JOBS + OFFICE_JOBS}
permanent = env.ref('hr.contract_type_permanent')
Employee = env['hr.employee'].sudo()
Enrolment = env['retail.device.enrolment'].sudo()
people = []
used = set()
serial = 0
for department in branches | head_office:
    count = 12 if department in branches else 10
    roles = OFFICE_JOBS if department == head_office else JOBS
    for n in range(count):
        while True:
            name = "%s %s %s" % (random.choice(FIRST), random.choice(SECOND), random.choice(LAST))
            if name not in used:
                used.add(name)
                break
        serial += 1
        job, low, high = random.choice(roles)
        hired = TODAY - timedelta(days=random.randint(120, 1300))
        born = date(random.randint(1980, 2003), random.randint(1, 12), random.randint(1, 28))
        employee = Employee.search([('name', '=', name)], limit=1) or Employee.create({
            'name': name, 'department_id': department.id, 'job_id': jobs[job].id,
            'job_title': job, 'hire_date': hired,
            'private_phone': '010%08d' % (20000000 + serial),
            'identification_id': '%d%02d%02d%02d%07d' % (
                3 if born.year >= 2000 else 2, born.year % 100, born.month, born.day,
                1000000 + serial),
        })
        wage = round(random.randint(low, high) / 50) * 50
        employee.version_id.write({
            'wage': wage, 'contract_date_start': hired, 'contract_type_id': permanent.id,
            'retail_transport_allowance': random.choice([300, 350, 400, 500]),
            'retail_payment_method': 'bank_transfer' if random.random() < 0.7 else 'cash',
            'retail_bank_account_number': '1002%010d' % serial})
        Enrolment.create({'device_id': devices[department.id].id,
                          'device_user_id': str(100 + serial), 'employee_id': employee.id})
        people.append(employee)

# The people the modules make on their own (the owner, senior management) have no terminal:
# on the head office's, like everybody else there, so the board has nobody "unknown".
for employee in Employee.search([('enrolment_ids', '=', False)]):
    serial += 1
    if not employee.department_id:
        employee.department_id = head_office
    Enrolment.create({'device_id': devices[employee.department_id.id].id
                      if employee.department_id.id in devices else devices[head_office.id].id,
                      'device_user_id': str(100 + serial), 'employee_id': employee.id})

# ------------------------------------------------------------------ rosters and scans

step("rosters and scans for the month so far")
month_start, month_end = company._retail_financial_month(TODAY)
previous_start, previous_end = company._retail_financial_month(month_start - timedelta(days=1))
Roster = env['retail.shift.roster'].sudo()
Punch = env['retail.attendance.punch'].sudo()
REST = 4                                        # Friday
staff = [p for p in people if p.department_id != head_office]
office_people = [p for p in people if p.department_id == head_office]
evening_people = set(random.sample([p.id for p in staff], k=len(staff) * 30 // 100))
on_leave_today = random.sample(staff, 3)
on_errand_today = random.sample([p for p in staff if p not in on_leave_today], 2)
late_today = set(random.sample(
    [p.id for p in staff + office_people if p.id not in evening_people
     and p not in on_leave_today and p not in on_errand_today], 10))


def utc(day, hours, minutes=0):
    local = datetime.combine(day, time(0, 0), tzinfo=TZ) + timedelta(hours=hours, minutes=minutes)
    return local.astimezone(UTC).replace(tzinfo=None)


def scan(employee, moment):
    number = employee.enrolment_ids[:1].device_user_id
    Punch.create({'device_id': devices[employee.department_id.id].id,
                  'device_user_id': number, 'punch_time': moment})


rows = []
day = previous_start
while day <= TODAY + timedelta(days=13):
    for employee in staff:
        rest = day.weekday() == REST
        rows.append({'employee_id': employee.id, 'date': day, 'is_rest': rest,
                     'shift_type_id': False if rest else
                     (evening if employee.id in evening_people else morning).id})
    day += timedelta(days=1)
Roster.create(rows)

day = previous_start
while day < TODAY:
    if day.weekday() != REST:
        for employee in staff + office_people:
            start = 9.0 if employee in office_people else (
                15.0 if employee.id in evening_people else 8.0)
            roll = random.random()
            if roll < 0.005:
                continue                                   # a rare absence
            late = random.random() < 0.08
            arrive = start * 60 - random.randint(2, 14) + (random.randint(18, 50) if late else 0)
            scan(employee, utc(day, 0, arrive))
            if random.random() < 0.985:                    # a rare forgotten check-out
                stay = random.choice([0, 0, 0, 5, 10, 60, 90]) if roll > 0.9 else random.randint(0, 12)
                scan(employee, utc(day, 0, (start + 8) * 60 + stay))
    day += timedelta(days=1)

step("today")
now_utc = NOW.astimezone(UTC).replace(tzinfo=None)
for employee in staff + office_people:
    if TODAY.weekday() == REST:
        break
    if employee in on_leave_today or employee in on_errand_today:
        continue
    start = 9.0 if employee in office_people else (
        15.0 if employee.id in evening_people else 8.0)
    minutes = start * 60 + (random.randint(20, 45) if employee.id in late_today
                            else -random.randint(1, 15))
    if utc(TODAY, 0, minutes) <= now_utc:
        scan(employee, utc(TODAY, 0, minutes))
        out = utc(TODAY, 0, (start + 8) * 60 + random.randint(0, 10))
        if out <= now_utc:
            scan(employee, out)

Leave = env['hr.leave'].sudo().with_context(leave_skip_state_check=True, mail_create_nolog=True)
annual = env.ref('ar_leave.leave_type_annual')
for employee in on_leave_today:
    Leave.create({'employee_id': employee.id, 'holiday_status_id': annual.id,
                  'request_date_from': TODAY, 'request_date_to': TODAY + timedelta(days=1),
                  'state': 'validate'})
Mission = env['retail.attendance.mission'].sudo()
for employee in on_errand_today:
    try:
        Mission.create({'employee_id': employee.id, 'date_from': TODAY, 'date_to': TODAY,
                        'mission_type': 'full', 'destination': "المخزن الرئيسي",
                        'reason': "استلام بضاعة"})
    except Exception as error:  # noqa: BLE001 -- a demo goes on without one errand
        _logger.warning("demo: errand skipped: %s", error)

Device.search([('id', 'in', [d.id for d in devices.values()])]).write(
    {'last_seen': NOW.astimezone(UTC).replace(tzinfo=None)})

step("pairing and judging")
Punch.sudo()._cron_build_attendances()
env['retail.attendance.day'].sudo()._cron_build_days(date_from=previous_start, date_to=TODAY)
try:
    env['hr.attendance'].sudo()._cron_calculate_overtime(date_from=previous_start, date_to=TODAY)
except Exception as error:  # noqa: BLE001
    _logger.warning("demo: overtime skipped: %s", error)
env.cr.commit()

# ------------------------------------------------------------------ money

step("advances and deductions")
Charge = env['retail.salary.charge'].sudo()
for employee, kind, reason, amount in (
        [(e, 'advance', 'advance', random.choice([500, 800, 1000])) for e in random.sample(staff, 6)]
        + [(e, 'deduction', 'cashier_shortage', random.choice([50, 75, 120]))
           for e in random.sample(staff, 4)]
        + [(e, 'deduction', 'damaged_goods', random.choice([60, 90])) for e in random.sample(staff, 2)]):
    charge = Charge.create({'employee_id': employee.id, 'charge_type': kind,
                            'reason_type': reason, 'reason': "بيانات تجريبية",
                            'amount': amount, 'date': month_start + timedelta(days=3),
                            'approved_hr_by': admin.id, 'approved_gm_by': admin.id})
    charge.state = 'approved'

step("last month's payroll, confirmed")
Payslip = env['hr.payslip'].sudo()
for employee in people:
    payslip = Payslip.create({'employee_id': employee.id, 'date_from': previous_start,
                              'date_to': previous_end})
    payslip.compute_sheet()
    try:
        payslip.action_payslip_done()
    except Exception as error:  # noqa: BLE001 -- left in draft, the rest go on
        _logger.warning("demo: payslip %s left in draft: %s", employee.name, error)
env.cr.commit()

# ------------------------------------------------------------------ recruitment

step("jobs and applicants")
Applicant = env['hr.applicant'].sudo()
stages = env['hr.recruitment.stage'].sudo().search([], order='sequence')
for job_name in ("كاشير", "منسق ممرات", "جزار", "محاسب"):
    job = jobs[job_name]
    job.write({'no_of_recruitment': random.randint(2, 4), 'is_published': True,
               'description': "<p>انضم لفريق نخيل ماركت.</p>"})
    for n in range(random.randint(5, 8)):
        name = "%s %s %s" % (random.choice(FIRST), random.choice(SECOND), random.choice(LAST))
        Applicant.create({'partner_name': name, 'job_id': job.id,
                          'stage_id': random.choice(stages[:4]).id if stages else False})

try:
    env['retail.daily.brief'].sudo()._cron_retail_daily_brief(force=True)
except Exception as error:  # noqa: BLE001
    _logger.warning("demo: morning brief skipped: %s", error)
env.cr.commit()
step("done: %d employees, %d branches" % (len(people), len(branches)))
