"""Forecasts, not only alerts: who shows the signs of leaving, how many each
branch will need to hire next month, and what this month's overtime will cost by its end.

Worked out on the server from the figures already judged, in rules a person can check by hand --
no model trained anywhere, no outside service. Every forecast says why: a
score nobody can explain is a score nobody acts on.

THE SIGNS OF LEAVING, over the last 30 days against the 30 before
  absence days 2 points each, at most 6
  lateness rising 2 points, when it is at least 3 times and more than before
  late 5 times or more 1 point
  3 forgotten punches or more 1 point
  under 90 days in the job 1 point -- most of those who leave do it in their first three months
5 points or more is "high", 3 or 4 "watch". Executives are left out, as everywhere on the board.

HIRING NEXT MONTH, per branch
  the leavers of an average month over the last six, rounded up, plus what approved staffing
  requests still wait for.

OVERTIME BY THE END OF THE MONTH, per branch
  what the days so far cost (approved and still waiting), spread over the whole financial month,
  against the average of the three months before. Not shown in the month's first three days,
  when a straight line through two points says nothing.

HR and the general management only: names, absences and pay, none of it anybody else's
(rule 10).
"""
import math
from collections import defaultdict
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models

WINDOW = 30
RISK_HIGH, RISK_WATCH = 5, 3
NEW_IN_JOB_DAYS = 90
LEAVER_MONTHS = 6
OVERTIME_MONTHS = 3
MIN_ELAPSED_DAYS = 3
MAX_RISK_ROWS = 40


class RetailForecast(models.TransientModel):
    _name = 'retail.forecast'
    _description = "Forecasts"

    page = fields.Html(compute='_compute_page', sanitize=False, string="Forecasts")

    @api.model
    def action_open(self):
        return {
            'type': 'ir.actions.act_window', 'name': self.env._("Forecasts"),
            'res_model': self._name, 'res_id': self.create({}).id,
            'views': [[self.env.ref('retail_insights.view_forecast_form').id, 'form']],
            'target': 'current',
        }

    def _compute_display_name(self):
        for record in self:
            record.display_name = self.env._("Forecasts")

    def _compute_page(self):
        today = self.env['retail.dashboard']._retail_today()
        context = self.env['retail.insight.anomaly'].sudo()._retail_context()
        values = {
            'risks': self._retail_risks(today, context),
            'staffing': self._retail_staffing(today, context),
            'overtime': self._retail_overtime(today, context),
            'money': self.env.company.currency_id.format,
        }
        page = self.env['ir.qweb']._render('retail_insights.forecast_page', values)
        for record in self:
            record.page = page

    # ------------------------------------------------------------------ the signs of leaving

    @api.model
    def _retail_risks(self, today, context):
        env = self.env
        Day = env['retail.attendance.day'].sudo()
        last = today - timedelta(days=1)
        recent = (last - timedelta(days=WINDOW - 1), last)
        before = (recent[0] - timedelta(days=WINDOW), recent[0] - timedelta(days=1))
        employees = env['hr.employee'].sudo().search([('retail_is_executive', '=', False)])

        def counts(window, condition):
            return {employee.id: count for employee, count in Day._read_group(
                [('date', '>=', window[0]), ('date', '<=', window[1]),
                 ('employee_id', 'in', employees.ids)] + condition,
                ['employee_id'], ['__count'])}

        absent = counts(recent, [('state', '=', 'absent')])
        late = counts(recent, [('late_arrival', '=', True)])
        late_before = counts(before, [('late_arrival', '=', True)])
        forgot = counts(recent, [('missing_punch', '=', True)])
        rows = []
        for employee in employees:
            score, reasons = 0, []
            if absent.get(employee.id):
                score += min(2 * absent[employee.id], 6)
                reasons.append(env._("%(count)s days absent", count=absent[employee.id]))
            now, then = late.get(employee.id, 0), late_before.get(employee.id, 0)
            if now >= 3 and now > then:
                score += 2
                reasons.append(env._("late %(now)s times, %(then)s the month before",
                                     now=now, then=then))
            elif now >= 5:
                reasons.append(env._("late %(now)s times", now=now))
            if now >= 5:
                score += 1
            if forgot.get(employee.id, 0) >= 3:
                score += 1
                reasons.append(env._("%(count)s forgotten punches", count=forgot[employee.id]))
            hired = employee.hire_date
            if hired and (today - hired).days < NEW_IN_JOB_DAYS:
                score += 1
                reasons.append(env._("%(days)s days in the job", days=(today - hired).days))
            if score < RISK_WATCH:
                continue
            branch = context['branch_of'].get(employee.department_id.id)
            rows.append({
                'id': employee.id, 'name': employee.name,
                'job': employee.job_id.name or employee.job_title or '',
                'branch': self.env['retail.dashboard']._branch_label(branch) if branch else '',
                'score': score, 'level': 'high' if score >= RISK_HIGH else 'watch',
                'reasons': ' · '.join(reasons),
            })
        rows.sort(key=lambda row: (-row['score'], row['name']))
        return rows[:MAX_RISK_ROWS]

    # ------------------------------------------------------------------ hiring next month

    @api.model
    def _retail_staffing(self, today, context):
        Dashboard = self.env['retail.dashboard'].sudo()
        branch_of = context['branch_of']
        people = Dashboard._turnover_people([])
        first = today - relativedelta(months=LEAVER_MONTHS)
        left = defaultdict(int)
        for person in Dashboard._turnover_leavers(people, first, today - timedelta(days=1)):
            branch = branch_of.get(person['department_id'] and person['department_id'][0])
            if branch:
                left[branch.id] += 1
        staff = defaultdict(int)
        for person in people:
            branch = branch_of.get(person['department_id'] and person['department_id'][0])
            if branch and Dashboard._turnover_on_staff(person, today):
                staff[branch.id] += 1
        waiting = defaultdict(int)
        if 'retail.staffing.request' in self.env:
            for request in self.env['retail.staffing.request'].sudo().search(
                    [('state', '=', 'approved')]):
                branch = branch_of.get(request.department_id.id)
                if branch:
                    waiting[branch.id] += max(request.quantity - request.hired_count, 0)
        rows = []
        for branch in context['branches']:
            if not staff[branch.id] and not left[branch.id] and not waiting[branch.id]:
                continue
            monthly = left[branch.id] / LEAVER_MONTHS
            rows.append({
                'branch': Dashboard._branch_label(branch), 'staff': staff[branch.id],
                'monthly_leavers': round(monthly, 1), 'waiting': waiting[branch.id],
                'hire': math.ceil(monthly) + waiting[branch.id],
            })
        return rows

    # ------------------------------------------------------------------ overtime by month end

    @api.model
    def _retail_overtime(self, today, context):
        """None for a reader who may not read overtime pay: the figures below are summed in
        sudo, so the field's own groups are checked here. Senior management reads the branch
        totals too, as in the monthly report, though not the records."""
        Attendance = self.env['hr.attendance']
        if not Attendance._has_field_access(Attendance._fields['retail_overtime_amount'],
                                            'read') \
                and not self.env.user.has_group('ar_hr.group_executive_viewer'):
            return None
        start, end = self.env.company._retail_financial_month(today)
        last = min(today - timedelta(days=1), end)
        elapsed = (last - start).days + 1
        result = {'start': start, 'end': end, 'elapsed': elapsed, 'rows': [],
                  'early': elapsed < MIN_ELAPSED_DAYS}
        if result['early']:
            return result
        total_days = (end - start).days + 1
        branch_of = context['branch_of']
        Attendance = self.env['hr.attendance'].sudo()

        def cost(date_from, date_to, states):
            figures = defaultdict(float)
            for department, amount in Attendance._read_group(
                    [('retail_shift_day', '>=', date_from),
                     ('retail_shift_day', '<=', date_to),
                     ('retail_overtime_state', 'in', states),
                     ('department_id', 'in', list(branch_of))],
                    ['department_id'], ['retail_overtime_amount:sum']):
                figures[branch_of[department.id].id] += amount or 0
            return figures

        so_far = cost(start, last, ('draft', 'proposed', 'approved'))
        past = defaultdict(float)
        for months in range(1, OVERTIME_MONTHS + 1):
            for branch_id, amount in cost(start - relativedelta(months=months),
                                          end - relativedelta(months=months),
                                          ('approved',)).items():
                past[branch_id] += amount / OVERTIME_MONTHS
        Dashboard = self.env['retail.dashboard']
        for branch in context['branches']:
            if not so_far[branch.id] and not past[branch.id]:
                continue
            forecast = so_far[branch.id] / elapsed * total_days
            result['rows'].append({
                'branch': Dashboard._branch_label(branch),
                'so_far': so_far[branch.id], 'forecast': round(forecast, 2),
                'usual': round(past[branch.id], 2),
                'above': past[branch.id] and forecast > past[branch.id] * 1.2,
            })
        result['total'] = {key: sum(row[key] for row in result['rows'])
                           for key in ('so_far', 'forecast', 'usual')}
        return result
