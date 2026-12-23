"""The month in one report for the GM, the CEO and the CCO, sent by itself once the month is closed
: every branch against the month before -- absence, lateness, days deducted,
overtime and what it cost, the payroll, and who left.

WHEN
Closing is the General Manager's own act, branch by branch or for the whole company at once. The
report waits for the whole month: a close of the whole company, or a close of every branch. The
last close to land is the one that builds and sends it, once per month; reopening and closing a
branch again does not send a second. Closing the month's payroll batch sends it too, whichever
comes first.

WHAT IT READS
The judged attendance days the payslip reads, the overtime records by the shift's own day and the
branch it was worked at (as the overtime report counts them), the confirmed payslips, and the
leavers as the board's turnover counts them. Attendance and overtime count at the branch on the
record's own date, so a transfer moves nothing between the two months; a payslip and a leaver at
the employee's branch. Payroll for the month just closed is usually
not confirmed yet when the report goes out; it says so instead of showing a zero.

Like the morning brief: fixed sentences from figures, nothing leaves the server.
"""
import logging

from dateutil.relativedelta import relativedelta
from markupsafe import Markup

from odoo import api, fields, models

from .retail_daily_brief import plain_lines

_logger = logging.getLogger(__name__)

# The figures, in the order the page shows them, and whether a rise is good news.
METRICS = ('people', 'absent', 'late', 'deduction_days', 'overtime_hours', 'overtime_pay',
           'payroll', 'leavers')
RISE_IS_GOOD = {'people'}


class RetailMonthlyReport(models.Model):
    _name = 'retail.monthly.report'
    _description = "Monthly report"
    _order = 'date_from desc'
    _rec_name = 'date_from'

    date_from = fields.Date(required=True, readonly=True, index=True)
    date_to = fields.Date(required=True, readonly=True)
    body = fields.Html(readonly=True, sanitize=True)
    facts = fields.Json(readonly=True)
    page = fields.Html(compute='_compute_page', sanitize=False, string="Report")
    sent_at = fields.Datetime(readonly=True)
    recipient_ids = fields.Many2many('res.users', readonly=True, string="Sent To")

    _period_unique = models.Constraint('unique (date_from, date_to)',
                                       "There is one report per month.")

    def _compute_page(self):
        for report in self:
            report.page = report._retail_page() if report.facts else report.body

    # ------------------------------------------------------------------ when

    @api.model
    def _retail_month_is_closed(self, date_from, date_to):
        closes = self.env['retail.attendance.month.close'].sudo().search([
            ('date_from', '=', date_from), ('date_to', '=', date_to), ('state', '=', 'closed')])
        if not closes:
            return False
        if closes.filtered(lambda close: not close.department_id):
            return True
        branches = self.env['retail.insight.anomaly'].sudo()._retail_context()['branches']
        return set(branches.ids) <= set(closes.department_id.ids)

    @api.model
    def _retail_after_close(self, close):
        """Build and send the month's report if `close` was the last piece of it."""
        if close.state != 'closed' \
                or not self._retail_month_is_closed(close.date_from, close.date_to):
            return False
        return self._retail_send_month(close.date_from, close.date_to)

    @api.model
    def _retail_after_payroll_close(self, run):
        """The month's payroll batch closed: the month is over for management even when nobody
        closes the attendance. Whichever close comes first sends it."""
        if run.state != 'close' or not (run.date_start and run.date_end):
            return False
        return self._retail_send_month(run.date_start, run.date_end)

    @api.model
    def _retail_send_latest_closed_payroll(self):
        """The latest month whose payroll batch is closed, if its report never went out and the
        month ended in the last 45 days -- older months stay as they are. Called by hand on
        production for a batch closed before this hook existed: not on upgrade, because staging
        upgrades a copy of production whose users would be told for real."""
        run = self.env['hr.payslip.run'].sudo().search([
            ('state', '=', 'close'),
            ('date_end', '>=', fields.Date.context_today(self) - relativedelta(days=45)),
        ], order='date_end desc', limit=1)
        return self._retail_after_payroll_close(run) if run else False

    @api.model
    def _retail_send_month(self, date_from, date_to):
        """Build (or bring up to date) and send the month's report, once per month."""
        report = self.sudo().search([('date_from', '=', date_from),
                                     ('date_to', '=', date_to)], limit=1)
        if report.sent_at:
            return False
        if report:
            # Built at an earlier close with nobody to send it to: its figures are from then, and
            # the month has moved since.
            report._retail_refresh()
        else:
            report = self._retail_build(date_from, date_to)
        report._retail_send()
        return report

    @api.model
    def _retail_build(self, date_from, date_to):
        report = self.sudo().with_context(lang=self._retail_lang()).create({
            'date_from': date_from, 'date_to': date_to})
        report._retail_refresh()
        return report

    def _retail_refresh(self):
        report = self.with_context(lang=self._retail_lang())
        report.facts = report._retail_facts()
        report.body = Markup('<ul>%s</ul>') % Markup('').join(
            Markup('<li>%s</li>') % line for line in report._retail_lines())

    @api.model
    def _retail_lang(self):
        return self.env['retail.daily.brief']._retail_lang()

    # ------------------------------------------------------------------ the figures

    def _retail_facts(self):
        self.ensure_one()
        context = self.env['retail.insight.anomaly'].sudo()._retail_context()
        before = (self.date_from - relativedelta(months=1), self.date_to - relativedelta(months=1))
        now = self._retail_period(self.date_from, self.date_to, context)
        then = self._retail_period(*before, context)
        Dashboard = self.env['retail.dashboard']
        branches = []
        for branch in context['branches']:
            this, last = now['branches'].get(branch.id), then['branches'].get(branch.id)
            if not this and not last:
                continue
            branches.append({'branch': Dashboard._branch_label(branch),
                             'now': this or {}, 'before': last or {}})
        return {
            'previous': [str(day) for day in before],
            'payroll_ready': now['payroll_ready'],
            'payslips': now['payslips'],
            'chain': {'now': dict(self._retail_sum(now['branches']), people=now['people']),
                      'before': dict(self._retail_sum(then['branches']),
                                     people=then['people'])},
            'branches': branches,
        }

    @api.model
    def _retail_sum(self, per_branch):
        return {metric: round(sum(row.get(metric, 0) for row in per_branch.values()), 2)
                for metric in METRICS}

    @api.model
    def _retail_period(self, date_from, date_to, context):
        """{'branches': {branch id: {metric: value}}, 'payroll_ready': bool} for one month."""
        branch_of = context['branch_of']
        figures = {}

        def add(department_id, metric, value):
            branch = branch_of.get(department_id)
            if branch:
                row = figures.setdefault(branch.id, dict.fromkeys(METRICS, 0))
                row[metric] += value or 0

        Day = self.env['retail.attendance.day'].sudo()
        days = [('date', '>=', date_from), ('date', '<=', date_to),
                ('department_id', 'in', list(branch_of))] \
            + self.env['retail.dashboard']._staff_days()
        for department, people, deducted in Day._read_group(
                days, ['department_id'], ['employee_id:count_distinct', 'final_deduction_days:sum']):
            add(department.id, 'people', people)
            add(department.id, 'deduction_days', deducted)
        for department, count in Day._read_group(
                days + [('state', '=', 'absent')], ['department_id'], ['__count']):
            add(department.id, 'absent', count)
        for department, count in Day._read_group(
                days + [('late_arrival', '=', True)], ['department_id'], ['__count']):
            add(department.id, 'late', count)

        Attendance = self.env['hr.attendance'].sudo()
        for department, hours, pay in Attendance._read_group(
                [('retail_shift_day', '>=', date_from), ('retail_shift_day', '<=', date_to),
                 ('retail_overtime_state', '=', 'approved'),
                 ('department_id', 'in', list(branch_of))],
                ['department_id'],
                ['retail_overtime_hours:sum', 'retail_overtime_amount:sum']):
            add(department.id, 'overtime_hours', hours)
            add(department.id, 'overtime_pay', pay)

        # Somebody transferred in the month is staff in both branches' rows, once in the chain's.
        staff = len(Day._read_group(days, ['employee_id'], ['__count']))

        # The net only once every payslip of the month is confirmed: with one done and the rest
        # still open, it printed a fraction of the payroll as the month's.
        period = self.env['hr.payslip'].sudo().search([
            ('date_from', '>=', date_from), ('date_from', '<=', date_to),
            ('state', '!=', 'cancel')])
        slips = period.filtered(lambda slip: slip.state in ('done', 'paid'))
        for slip in slips:
            add(slip.employee_id.department_id.id, 'payroll',
                sum(line.total for line in slip.line_ids if line.code == 'NET'))

        Dashboard = self.env['retail.dashboard'].sudo()
        people = Dashboard._turnover_people([])
        for person in Dashboard._turnover_leavers(people, date_from, date_to):
            add(person['department_id'] and person['department_id'][0], 'leavers', 1)

        for row in figures.values():
            for metric in ('deduction_days', 'overtime_hours', 'overtime_pay', 'payroll'):
                row[metric] = round(row[metric], 2)
        return {'branches': figures, 'people': staff,
                'payroll_ready': bool(slips) and slips == period,
                'payslips': [len(slips), len(period)]}

    # ------------------------------------------------------------------ the words

    def _retail_lines(self):
        self.ensure_one()
        env, facts = self.env, self.facts
        now, before = facts['chain']['now'], facts['chain']['before']
        money = self.env.company.currency_id.format
        lines = [env._(
            "%(absent)s days of absence (%(absent_before)s the month before), %(late)s late "
            "arrivals (%(late_before)s), %(deducted)s days of pay deducted (%(deducted_before)s)",
            absent=now['absent'], absent_before=before['absent'], late=now['late'],
            late_before=before['late'], deducted='%g' % now['deduction_days'],
            deducted_before='%g' % before['deduction_days'])]
        lines.append(env._(
            "Overtime: %(hours)s hours costing %(pay)s (%(hours_before)s hours, %(pay_before)s)",
            hours='%g' % now['overtime_hours'], pay=money(now['overtime_pay']),
            hours_before='%g' % before['overtime_hours'], pay_before=money(before['overtime_pay'])))
        if facts['payroll_ready']:
            lines.append(env._("Net payroll %(now)s (%(before)s the month before)",
                               now=money(now['payroll']), before=money(before['payroll'])))
        elif facts.get('payslips', [0, 0])[1]:
            done, total = facts['payslips']
            lines.append(env._("Payroll not final yet: %(done)s of %(total)s payslips confirmed",
                               done=done, total=total))
        else:
            lines.append(env._("This month's payroll is not confirmed yet; the month before "
                               "paid %(before)s net", before=money(before['payroll'])))
        lines.append(env._("%(count)s people left (%(before)s the month before)",
                           count=now['leavers'], before=before['leavers']))
        rows = facts['branches']
        worst = max(rows, key=lambda row: row['now'].get('absent', 0), default=None)
        if worst and worst['now'].get('absent'):
            lines.append(env._("Most absence: %(branch)s, %(count)s days",
                               branch=worst['branch'], count=worst['now']['absent']))
        rise = max(rows, key=lambda row: row['now'].get('absent', 0) - row['before'].get(
            'absent', 0), default=None)
        if rise and rise['now'].get('absent', 0) > rise['before'].get('absent', 0) \
                and rise['before'].get('absent'):
            lines.append(env._("Absence rose most at %(branch)s: %(now)s days against %(before)s",
                               branch=rise['branch'], now=rise['now']['absent'],
                               before=rise['before']['absent']))
        overtime = max(rows, key=lambda row: row['now'].get('overtime_pay', 0) - row['before'].get(
            'overtime_pay', 0), default=None)
        if overtime and overtime['now'].get('overtime_pay', 0) \
                > overtime['before'].get('overtime_pay', 0):
            lines.append(env._("Overtime cost rose most at %(branch)s: %(now)s against %(before)s",
                               branch=overtime['branch'],
                               now=money(overtime['now']['overtime_pay']),
                               before=money(overtime['before'].get('overtime_pay', 0))))
        return lines

    def _retail_page(self):
        self.ensure_one()
        facts = self.facts
        rows = []
        for row in facts['branches']:
            rows.append(dict(row, cells=[self._retail_cell(metric, row['now'], row['before'])
                                         for metric in METRICS]))
        chain = [self._retail_cell(metric, facts['chain']['now'], facts['chain']['before'])
                 for metric in METRICS]
        return self.env['ir.qweb']._render('retail_insights.monthly_report_page', {
            'report': self, 'rows': rows, 'chain': chain, 'labels': self._retail_labels(),
            'payroll_ready': facts['payroll_ready'],
            'previous': [fields.Date.to_date(day) for day in facts['previous']],
        })

    def _retail_cell(self, metric, now, before):
        value, previous = now.get(metric, 0), before.get(metric, 0)
        change = round(value - previous, 2)
        good = change > 0 if metric in RISE_IS_GOOD else change < 0
        money = metric in ('overtime_pay', 'payroll')
        show = (lambda v: self.env.company.currency_id.format(v)) if money else (lambda v: '%g' % v)
        return {'metric': metric, 'value': show(value), 'before': show(previous),
                'change': change, 'tone': 'muted' if not change else 'success' if good else 'danger'}

    def _retail_labels(self):
        env = self.env
        return {
            'people': env._("Staff"), 'absent': env._("Absence days"),
            'late': env._("Late arrivals"), 'deduction_days': env._("Days deducted"),
            'overtime_hours': env._("Overtime hours"), 'overtime_pay': env._("Overtime pay"),
            'payroll': env._("Net payroll"), 'leavers': env._("Left"),
        }

    # ------------------------------------------------------------------ delivery

    def _retail_send(self):
        """Into the chat of everybody the morning brief goes to."""
        self.ensure_one()
        Board = self.env['retail.task.board'].sudo()
        users = self.env['retail.daily.brief']._retail_recipients()
        action = self.env.ref('retail_insights.action_monthly_report',
                              raise_if_not_found=False)
        told = self.env['res.users']
        for user in users:
            try:
                with self.env.cr.savepoint():
                    env = self.with_context(lang=user.lang or 'ar_001').env
                    heading = env._("The month at Retail Chain · %(start)s to %(end)s",
                                    start=fields.Date.to_string(self.date_from),
                                    end=fields.Date.to_string(self.date_to))
                    parts = [Markup('<p><b>%s</b></p>') % heading, self.body or '']
                    if action:
                        parts.append(Markup('<p><a href="/odoo/action-%s/%s">%s</a></p>') % (
                            action.id, self.id, env._("Open the report, branch by branch")))
                    Board._retail_chat(user, Markup('').join(parts), push={
                        'title': env._("Your monthly report 📊"),
                        'body': plain_lines(self.body),
                        'action': 'retail_insights.action_monthly_report',
                    })
                told |= user
            except Exception:  # noqa: BLE001 -- one manager's failure must not stop the others
                _logger.exception("retail: the monthly report failed for user %s", user.id)
        if told:
            self.sudo().write({'sent_at': fields.Datetime.now(),
                               'recipient_ids': [(6, 0, told.ids)]})
        return told


class RetailAttendanceMonthCloseReport(models.Model):
    _inherit = 'retail.attendance.month.close'

    def action_close(self):
        result = super().action_close()
        Report = self.env['retail.monthly.report']
        for close in self.filtered(lambda close: close.state == 'closed'):
            # The close is done whatever happens to the report: a failure here is logged and the
            # month stays closed.
            try:
                with self.env.cr.savepoint():
                    Report._retail_after_close(close)
            except Exception:  # noqa: BLE001
                _logger.exception("retail: the monthly report after %s failed",
                                  close.display_name)
        return result


class HrPayslipRunMonthlyReport(models.Model):
    _inherit = 'hr.payslip.run'

    def write(self, vals):
        closing = self.filtered(lambda run: run.state != 'close') \
            if vals.get('state') == 'close' else self.browse()
        result = super().write(vals)
        Report = self.env['retail.monthly.report']
        for run in closing:
            # The batch is closed whatever happens to the report, as for the attendance close.
            try:
                with self.env.cr.savepoint():
                    Report._retail_after_payroll_close(run)
            except Exception:  # noqa: BLE001
                _logger.exception("retail: the monthly report after %s failed",
                                  run.display_name)
        return result
